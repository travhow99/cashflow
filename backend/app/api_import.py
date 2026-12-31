import datetime as dt
import json
from collections import OrderedDict
from typing import Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import importer as imp, models as m, rules, simplefin as sf
from .db import get_session
from .schemas import AccountChoice, ImportCommitIn, ImportIn

router = APIRouter(prefix="/api/import")
DB = Depends(get_session)
LABELS = {"new": "new", "unchanged": "already imported", "updated": "already imported",
          "matched": "matches your entry", "review": "possible duplicate"}


def _parse(s: Session, data: ImportIn):
    profile = None
    try:
        if data.mapping:
            parsed = imp.parse(data.content, imp.Mapping(**data.mapping.model_dump()))
        else:
            parsed = imp.parse(data.content)
            if parsed.format == "csv" and parsed.signature:
                profile = s.scalar(select(m.ImportProfile).where(m.ImportProfile.signature == parsed.signature)
                                   .order_by(m.ImportProfile.last_used_at.desc()))
                if profile:
                    parsed = imp.parse(data.content, imp.Mapping(**json.loads(profile.mapping_json)))
    except imp.ImportError_ as e:
        raise HTTPException(400, str(e))
    return parsed, profile


def _run(s: Session, parsed: imp.Parsed, account_id: int, rows=None, prepare=None) -> sf.Stats:
    good = [r for r in (parsed.rows if rows is None else rows) if not r.error]
    stats = sf.Stats()
    if good:
        window = (min(r.date for r in good), max(r.date for r in good))
        sf.sync_account(s, account_id, imp.to_remote(good), window, rules.load(s), stats,
                        source=parsed.format, remove_vanished=False, prepare=prepare)
    return stats


def _file_accounts(parsed: imp.Parsed) -> "OrderedDict[str, list]":
    groups: "OrderedDict[str, list]" = OrderedDict()
    for r in parsed.rows:
        if r.account and not r.error:
            groups.setdefault(r.account, []).append(r)
    return groups


def _multi(parsed: imp.Parsed) -> bool:
    return parsed.format == "csv" and len(_file_accounts(parsed)) >= 2


def _account_plan(s: Session, parsed: imp.Parsed, choices: Optional[Dict[str, AccountChoice]]) -> List[dict]:
    existing = {a.name.strip().lower(): a for a in s.scalars(select(m.Account))}
    groups = _file_accounts(parsed)
    # one card exported under two names ("Visa Card - Ending in 1111" / "Visa Rewards - Ending in 1111"):
    # suggest merging the later name into the earliest, unless their dates overlap
    first_by_digits: Dict[str, str] = {}
    auto_merge: Dict[str, str] = {}
    for name in sorted(groups, key=lambda nm: min(r.date for r in groups[nm])):
        d = imp.ending_digits(name)
        if not d:
            continue
        if d in first_by_digits:
            base = first_by_digits[d]
            if max(r.date for r in groups[base]) <= min(r.date for r in groups[name]):
                auto_merge[name] = base
        else:
            first_by_digits[d] = name
    plan = []
    for name, rows in groups.items():
        ch = (choices or {}).get(name)
        match = existing.get(name.strip().lower())
        merge = ch.merge_into if ch and ch.merge_into is not None else auto_merge.get(name)
        if merge and (merge not in groups or merge == name):
            merge = None
        acct_id = ch.account_id if ch and ch.account_id else (match.id if match and not (ch and ch.merge_into) else None)
        plan.append({"name": name, "rows": len(rows), "skip": bool(ch and ch.skip),
                     "account_id": acct_id, "merge_into": merge or None,
                     "type": (ch.type if ch and ch.type else imp.guess_account_type(
                         name, [r.amount_cents for r in rows], [r.category for r in rows], [r.payee for r in rows])),
                     "date_range": [min(r.date for r in rows), max(r.date for r in rows)],
                     "net_cents": sum(r.amount_cents for r in rows)})
    # a merge target that is itself merged elsewhere: follow the chain once
    by = {p["name"]: p for p in plan}
    for p in plan:
        if p["merge_into"] and by[p["merge_into"]]["merge_into"]:
            p["merge_into"] = by[p["merge_into"]]["merge_into"]
        if p["merge_into"]:
            p["type"] = by[p["merge_into"]]["type"]
    return plan


ROLE = {"checking": "spendable", "cash": "spendable", "savings": "reserve"}


def _create_accounts(s: Session, plan: List[dict]) -> None:
    by = {p["name"]: p for p in plan}
    for p in plan:
        if p["skip"] or p["account_id"] or p["merge_into"]:
            continue
        a = m.Account(name=p["name"], type=p["type"], role=ROLE.get(p["type"], "none"), opening_balance_cents=0)
        s.add(a)
        s.flush()
        p["account_id"], p["created"] = a.id, True
    for p in plan:
        if p["merge_into"] and not p["skip"]:
            target = by[p["merge_into"]]
            if target["skip"]:
                p["skip"] = True
            else:
                p["account_id"] = target["account_id"]


class _Categorizer:
    """Applies the file's category names to brand-new rows, creating categories it hasn't seen."""

    def __init__(self, s: Session, enabled: bool, parsed: Optional[imp.Parsed] = None):
        self.s, self.enabled, self.created = s, enabled, []
        self.by_name = {c.name.strip().lower(): c for c in s.scalars(select(m.Category))}
        self.net: Dict[str, int] = {}  # mostly money in -> income category
        for r in (parsed.rows if parsed else []):
            if r.category and not r.error:
                self.net[r.category] = self.net.get(r.category, 0) + (1 if r.amount_cents > 0 else -1)

    def find(self, raw: str, amount: int) -> Optional[m.Category]:
        group, name = imp.split_category(raw)
        for k in (raw.strip().lower(), name.lower()):
            if k in self.by_name:
                return self.by_name[k]
        if name.lower() in ("uncategorized", "uncategorised", "none", "other", "unknown", ""):
            return None
        c = m.Category(name=name[:80], group=group, kind="income" if self.net.get(raw, amount) > 0 else "expense")
        self.s.add(c)
        self.s.flush()
        self.by_name[name.lower()] = c
        self.created.append(name)
        return c

    def __call__(self, t: m.Transaction, tx: dict) -> None:
        raw = tx.get("category")
        if not self.enabled or not raw:
            return
        if imp.is_transfer_category(raw):
            t.type = "transfer"   # money between your own accounts: not spending or income
            return
        c = self.find(raw, t.amount_cents)
        if c:
            t.splits[0].category_id = c.id
            if c.kind == "expense" and t.amount_cents > 0:
                t.type = "refund"


@router.post("/preview")
def preview(data: ImportIn, s: Session = DB):
    parsed, profile = _parse(s, data)
    multi = _multi(parsed)
    plan, outcomes, acct = [], {}, None
    cat = _Categorizer(s, data.use_categories, parsed)
    if multi:
        plan = _account_plan(s, parsed, data.accounts)
        _create_accounts(s, plan)  # dry run: rolled back below
        groups = _file_accounts(parsed)
        for p in plan:
            if not p["skip"]:
                outcomes.update(_run(s, parsed, p["account_id"], groups[p["name"]], cat).outcomes)
        s.rollback()
        created_ids = {p["account_id"] for p in plan if p.pop("created", False)}
        for p in plan:
            if p["account_id"] in created_ids:
                p["account_id"] = None
    else:
        account_id = data.account_id or (profile.account_id if profile else None)
        acct = s.get(m.Account, account_id) if account_id else None
        if acct:
            outcomes = _run(s, parsed, acct.id, prepare=cat).outcomes
            s.rollback()  # dry run
    rows = [{"line": r.line, "date": r.date, "amount_cents": r.amount_cents, "payee": r.payee, "memo": r.memo,
             "account": r.account, "category": r.category,
             "error": r.error, "outcome": LABELS.get(outcomes.get(r.ext_id, ""), None)} for r in parsed.rows]
    good = [r for r in parsed.rows if not r.error]
    positive = sum(1 for r in good if r.amount_cents > 0)
    counts = {}
    for r in rows:
        k = "error" if r["error"] else (r["outcome"] or "unchecked")
        counts[k] = counts.get(k, 0) + 1
    file_cats = sorted({r.category for r in good if r.category})
    known = {c.name.strip().lower() for c in s.scalars(select(m.Category))}
    return {
        "format": parsed.format, "columns": parsed.columns, "sample": parsed.sample,
        "mapping": imp.mapping_dict(parsed.mapping), "profile": {"id": profile.id, "name": profile.name} if profile else None,
        "account_id": acct.id if acct else None, "multi_account": multi, "accounts": plan,
        "categories": {"in_file": len(file_cats),
                       "new": [c for c in file_cats if imp.split_category(c)[1].lower() not in known
                               and c.lower() not in known and not imp.is_transfer_category(c)
                               and c.lower() not in ("uncategorized", "uncategorised", "none", "other", "unknown")][:50],
                       "transfers": sum(1 for r in good if imp.is_transfer_category(r.category))},
        "flip_suggested": bool(acct and acct.type == "credit" and good and positive > len(good) / 2
                               and not (parsed.mapping and parsed.mapping.flip_sign)),
        "date_range": [min(r.date for r in good), max(r.date for r in good)] if good else None,
        "balance_cents": parsed.balance_cents, "balance_date": parsed.balance_date, "account_hint": parsed.account_hint,
        "counts": counts, "rows": rows,
    }


@router.post("/commit")
def commit(data: ImportCommitIn, s: Session = DB):
    parsed, profile = _parse(s, data)
    if not any(not r.error for r in parsed.rows):
        raise HTTPException(400, "No importable rows. Check the column mapping.")
    cat = _Categorizer(s, data.use_categories, parsed)
    total = sf.Stats()
    created = []
    if _multi(parsed):
        plan = _account_plan(s, parsed, data.accounts)
        _create_accounts(s, plan)
        created = [p["name"] for p in plan if p.get("created")]
        groups = _file_accounts(parsed)
        for p in plan:
            if p["skip"]:
                continue
            st = _run(s, parsed, p["account_id"], groups[p["name"]], cat)
            for k in ("added", "matched", "updated", "flagged"):
                setattr(total, k, getattr(total, k) + getattr(st, k))
            total.outcomes.update(st.outcomes)
        acct = None
    else:
        acct = s.get(m.Account, data.account_id) if data.account_id else None
        if not acct:
            raise HTTPException(422, "unknown account")
        total = _run(s, parsed, acct.id, prepare=cat)
    if parsed.format == "csv" and (data.save_profile or profile):
        if not profile:
            profile = m.ImportProfile(name=data.save_profile, signature=parsed.signature)
            s.add(profile)
        elif data.save_profile:
            profile.name = data.save_profile
        profile.mapping_json = json.dumps(imp.mapping_dict(parsed.mapping))
        profile.account_id = acct.id if acct else None
        profile.last_used_at = dt.datetime.now()
    if acct and data.set_balance and parsed.balance_cents is not None:
        s.flush()
        sf.reconcile_opening_balance(s, acct.id, parsed.balance_cents)
    s.commit()
    return {"added": total.added, "matched": total.matched, "updated": total.updated,
            "flagged": total.flagged, "skipped_errors": sum(1 for r in parsed.rows if r.error),
            "unchanged": sum(1 for v in total.outcomes.values() if v == "unchanged"),
            "accounts_created": created, "categories_created": cat.created}


@router.get("/profiles")
def profiles(s: Session = DB):
    return [{"id": p.id, "name": p.name, "account_id": p.account_id, "last_used_at": p.last_used_at,
             "columns": p.signature.split("|")}
            for p in s.scalars(select(m.ImportProfile).order_by(m.ImportProfile.name))]


@router.delete("/profiles/{pid}", status_code=204)
def delete_profile(pid: int, s: Session = DB):
    p = s.get(m.ImportProfile, pid)
    if not p:
        raise HTTPException(404, "not found")
    s.delete(p)
    s.commit()
