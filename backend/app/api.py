from pydantic import BaseModel
import csv
import datetime as dt
import io
import json
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
import re

from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session, selectinload

from . import auth, ledger, models as m, privacy, rules
from .db import get_session
from .schemas import (
    AccountIn, AccountOut, CategoryIn, CategoryOut, TagOut, TransactionIn,
    TransactionOut, TransactionPage, TransferIn,
)

router = APIRouter(prefix="/api")
DB = Depends(get_session)
VIEWER = Depends(auth.current_viewer)


# ---------------- accounts
def _account_out(acct: m.Account, bal: dict) -> AccountOut:
    out = AccountOut.model_validate(acct)
    out.balance_cents = bal.get("balance_cents", acct.opening_balance_cents)
    out.posted_balance_cents = bal.get("posted_balance_cents", acct.opening_balance_cents)
    return out


@router.get("/accounts", response_model=List[AccountOut])
def list_accounts(include_archived: bool = False, s: Session = DB, viewer: str = VIEWER):
    q = select(m.Account).order_by(m.Account.name)
    if not include_archived:
        q = q.where(m.Account.is_archived.is_(False))
    bals = ledger.account_balances(s)
    outs = [_account_out(a, bals.get(a.id, {})) for a in s.scalars(q)]
    privacy.mask_accounts(s, viewer, outs)
    return outs


@router.post("/accounts", response_model=AccountOut, status_code=201)
def create_account(data: AccountIn, s: Session = DB, viewer: str = VIEWER):
    if data.owner and data.owner != viewer and viewer != "p1":  # the Mac's owner sets everyone's accounts up
        raise HTTPException(403, "You can only create accounts for yourself or shared ones.")
    acct = m.Account(**data.model_dump())
    s.add(acct)
    s.commit()
    return _account_out(acct, {})


@router.put("/accounts/{account_id}", response_model=AccountOut)
def update_account(account_id: int, data: AccountIn, s: Session = DB, viewer: str = VIEWER):
    acct = s.get(m.Account, account_id) or _404("account")
    privacy.ensure_can_edit(s, viewer, acct.id)
    if data.owner != acct.owner and not (viewer == "p1" or data.owner in (None, viewer) and acct.owner in (None, viewer)):
        raise HTTPException(403, "Only the Mac's owner can change who an account belongs to.")
    for k, v in data.model_dump().items():
        setattr(acct, k, v)
    s.commit()
    return _account_out(acct, ledger.account_balances(s).get(acct.id, {}))


@router.delete("/accounts/{account_id}", status_code=204)
def delete_account(account_id: int, s: Session = DB, viewer: str = VIEWER):
    acct = s.get(m.Account, account_id) or _404("account")
    privacy.ensure_can_edit(s, viewer, acct.id)
    if s.scalar(select(func.count()).where(m.Transaction.account_id == account_id)):
        raise HTTPException(409, "account has transactions; archive it instead")
    for model in (m.IncomeSchedule, m.Bill, m.Bucket):
        if s.scalar(select(func.count()).where(model.account_id == account_id)):
            raise HTTPException(409, "account is used by a schedule, bill or bucket")
    s.delete(acct)
    s.commit()


# ---------------- categories & tags
@router.get("/categories", response_model=List[CategoryOut])
def list_categories(s: Session = DB):
    return list(s.scalars(select(m.Category).order_by(m.Category.group, m.Category.name)))


@router.post("/categories", response_model=CategoryOut, status_code=201)
def create_category(data: CategoryIn, s: Session = DB):
    if s.scalar(select(m.Category).where(m.Category.name == data.name)):
        raise HTTPException(409, "category exists")
    cat = m.Category(**data.model_dump())
    s.add(cat)
    s.commit()
    return cat


@router.put("/categories/{category_id}", response_model=CategoryOut)
def update_category(category_id: int, data: CategoryIn, s: Session = DB):
    cat = s.get(m.Category, category_id) or _404("category")
    for k, v in data.model_dump().items():
        setattr(cat, k, v)
    s.commit()
    return cat


@router.delete("/categories/{category_id}", status_code=204)
def delete_category(category_id: int, s: Session = DB):
    cat = s.get(m.Category, category_id) or _404("category")
    # splits fall back to uncategorized
    for sp in s.scalars(select(m.Split).where(m.Split.category_id == category_id)):
        sp.category_id = None
    s.delete(cat)
    s.commit()


@router.get("/tags", response_model=List[TagOut])
def list_tags(s: Session = DB):
    return list(s.scalars(select(m.Tag).order_by(m.Tag.name)))


# ---------------- transactions
def fts_query(q: str) -> str:
    """User text -> safe FTS5 query: every word must match as a prefix ("tra jo" finds TRADER JOE'S)."""
    return " ".join(f'"{w}"*' for w in re.findall(r"\w+", q.lower()))


def _txn_query(
    account_id: Optional[int], category_id: Optional[int], uncategorized: bool,
    q: Optional[str], start: Optional[dt.date], end: Optional[dt.date],
    min_amount: Optional[int], max_amount: Optional[int], type: Optional[str],
    status: Optional[str], tag: Optional[str],
):
    stmt = select(m.Transaction).where(m.Transaction.superseded_by_id.is_(None))
    if account_id:
        stmt = stmt.where(m.Transaction.account_id == account_id)
    if category_id:
        stmt = stmt.where(m.Transaction.splits.any(m.Split.category_id == category_id))
    if uncategorized:
        stmt = stmt.where(m.Transaction.type != "transfer",
                          m.Transaction.splits.any(m.Split.category_id.is_(None)))
    if q:
        fts = fts_query(q)
        if fts:
            stmt = stmt.where(m.Transaction.id.in_(
                text("SELECT rowid FROM transactions_fts WHERE transactions_fts MATCH :fts").bindparams(fts=fts)))
        else:
            like = f"%{q.strip()}%"
            stmt = stmt.where(or_(m.Transaction.payee.ilike(like), m.Transaction.memo.ilike(like)))
    if start:
        stmt = stmt.where(m.Transaction.date >= start)
    if end:
        stmt = stmt.where(m.Transaction.date <= end)
    # amount filters compare absolute value (cents)
    if min_amount is not None:
        stmt = stmt.where(func.abs(m.Transaction.amount_cents) >= min_amount)
    if max_amount is not None:
        stmt = stmt.where(func.abs(m.Transaction.amount_cents) <= max_amount)
    if type:
        stmt = stmt.where(m.Transaction.type == type)
    if status:
        stmt = stmt.where(m.Transaction.status == status)
    if tag:
        stmt = stmt.where(m.Transaction.tags.any(m.Tag.name == tag.lower()))
    return stmt


def _filters(
    account_id: Optional[int] = None, category_id: Optional[int] = None,
    uncategorized: bool = False, q: Optional[str] = None,
    start: Optional[dt.date] = None, end: Optional[dt.date] = None,
    min_amount: Optional[int] = Query(None, description="abs cents"),
    max_amount: Optional[int] = Query(None, description="abs cents"),
    type: Optional[str] = None, status: Optional[str] = None, tag: Optional[str] = None,
):
    return _txn_query(account_id, category_id, uncategorized, q, start, end,
                      min_amount, max_amount, type, status, tag)


def _no_probing(s: Session, viewer: str, stmt, q: Optional[str], tag: Optional[str]):
    """Text/tag searches would reveal hidden payees by what matches, so they skip other people's accounts."""
    hid = privacy.hidden(s, viewer)
    if hid and (q or tag):
        stmt = stmt.where(m.Transaction.account_id.notin_(hid))
    return stmt


_LOAD = (selectinload(m.Transaction.splits), selectinload(m.Transaction.tags))


@router.get("/transactions", response_model=TransactionPage)
def list_transactions(
    stmt=Depends(_filters), limit: int = Query(100, le=1000), offset: int = 0, s: Session = DB, viewer: str = VIEWER,
    q: Optional[str] = None, tag: Optional[str] = None,
):
    stmt = _no_probing(s, viewer, stmt, q, tag)
    total = s.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = s.scalars(
        stmt.options(*_LOAD).order_by(m.Transaction.date.desc(), m.Transaction.id.desc())
        .limit(limit).offset(offset)
    ).all()
    items = privacy.redact_txns(s, viewer, [TransactionOut.model_validate(r) for r in rows])
    return {"items": items, "total": total}


def _validate_refs(s: Session, data: TransactionIn):
    if not s.get(m.Account, data.account_id):
        raise HTTPException(422, "unknown account")
    cats = [data.category_id] + [x.category_id for x in (data.splits or [])]
    if not all(ledger.find_category(s, c) for c in cats):
        raise HTTPException(422, "unknown category")


@router.post("/transactions", response_model=TransactionOut, status_code=201)
def create_transaction(data: TransactionIn, s: Session = DB, viewer: str = VIEWER):
    privacy.ensure_can_edit(s, viewer, data.account_id)
    _validate_refs(s, data)
    txn = ledger.apply_transaction(s, m.Transaction(), data)
    s.add(txn)
    if data.category_id is None and not data.splits and data.type is None:
        rules.categorize(s, [txn])
    s.commit()
    return txn


@router.get("/transactions/{txn_id}", response_model=TransactionOut)
def get_transaction(txn_id: int, s: Session = DB, viewer: str = VIEWER):
    t = s.get(m.Transaction, txn_id) or _404("transaction")
    return privacy.redact_txns(s, viewer, [TransactionOut.model_validate(t)])[0]


@router.put("/transactions/{txn_id}", response_model=TransactionOut)
def update_transaction(txn_id: int, data: TransactionIn, s: Session = DB, viewer: str = VIEWER):
    txn = s.get(m.Transaction, txn_id) or _404("transaction")
    privacy.ensure_can_edit(s, viewer, txn.account_id)
    privacy.ensure_can_edit(s, viewer, data.account_id)
    if txn.type == "transfer":
        raise HTTPException(409, "edit transfers by deleting and recreating")
    _validate_refs(s, data)
    ledger.apply_transaction(s, txn, data)
    s.commit()
    return txn


@router.delete("/transactions/{txn_id}", status_code=204)
def delete_transaction(txn_id: int, s: Session = DB, viewer: str = VIEWER):
    txn = s.get(m.Transaction, txn_id) or _404("transaction")
    privacy.ensure_can_edit(s, viewer, txn.account_id)
    if txn.transfer_group_id:  # delete both legs
        for leg in s.scalars(select(m.Transaction).where(
                m.Transaction.transfer_group_id == txn.transfer_group_id)):
            s.delete(leg)
    else:
        s.delete(txn)
    s.commit()


class MarkTransferIn(BaseModel):
    transaction_ids: List[int]
    transfer: bool = True


@router.post("/transactions/mark-transfer")
def mark_transfer(data: MarkTransferIn, s: Session = DB, viewer: str = VIEWER):
    """Flag imported rows as transfers (excluded from spending/income), or undo it."""
    changed, skipped = [], []
    hid = privacy.hidden(s, viewer)
    for tid in data.transaction_ids:
        t = s.get(m.Transaction, tid)
        if t is not None and t.account_id in hid:
            skipped.append(tid)
            continue
        if t is None or (not data.transfer and t.transfer_group_id):
            skipped.append(tid)
            continue
        if data.transfer:
            t.type = "transfer"
            for sp in t.splits:
                sp.category_id = None
        elif t.type == "transfer":
            t.type = "income" if t.amount_cents > 0 else "expense"
        changed.append(tid)
    s.commit()
    return {"changed": changed, "skipped": skipped}


@router.post("/transfers", response_model=List[TransactionOut], status_code=201)
def create_transfer(data: TransferIn, s: Session = DB, viewer: str = VIEWER):
    for aid in (data.from_account_id, data.to_account_id):
        if not s.get(m.Account, aid):
            raise HTTPException(422, "unknown account")
        privacy.ensure_can_edit(s, viewer, aid)
    legs = ledger.create_transfer(s, data)
    s.commit()
    return legs


# ---------------- export
@router.get("/export/transactions")
def export_transactions(stmt=Depends(_filters), format: str = "csv", s: Session = DB, viewer: str = VIEWER,
                        q: Optional[str] = None, tag: Optional[str] = None):
    stmt = _no_probing(s, viewer, stmt, q, tag)
    hid = privacy.hidden(s, viewer)
    rows = s.scalars(stmt.options(*_LOAD).order_by(m.Transaction.date, m.Transaction.id)).all()
    names = privacy.people(s)
    accts = {a.id: (privacy.mask_name(a.type, a.owner, names) if a.id in hid else a.name) for a in s.scalars(select(m.Account))}
    cats = {c.id: c.name for c in s.scalars(select(m.Category))}
    flat = []
    for t in rows:
        for sp in t.splits:
            flat.append({
                "id": t.id, "date": t.date.isoformat(), "account": accts.get(t.account_id),
                "payee": privacy.PRIVATE if t.account_id in hid else t.payee, "type": t.type, "status": t.status,
                "category": cats.get(sp.category_id) if sp.category_id else "",
                "amount": sp.amount_cents / 100, "txn_amount": t.amount_cents / 100,
                "memo": "" if t.account_id in hid else (sp.memo or t.memo or ""),
                "tags": "" if t.account_id in hid else ",".join(x.name for x in t.tags),
            })
    stamp = dt.date.today().isoformat()
    if format == "json":
        return Response(json.dumps(flat, indent=2), media_type="application/json",
                        headers={"Content-Disposition": f"attachment; filename=transactions-{stamp}.json"})
    buf = io.StringIO()
    fields = ["id", "date", "account", "payee", "type", "status", "category",
              "amount", "txn_amount", "memo", "tags"]
    w = csv.DictWriter(buf, fieldnames=fields)
    w.writeheader()
    w.writerows(flat)
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=transactions-{stamp}.csv"})


def _404(what: str):
    raise HTTPException(404, f"{what} not found")


@router.get("/payees/recent")
def recent_payees(limit: int = 200, s: Session = Depends(get_session), viewer: str = VIEWER):
    """Payees used in the last year, most recent first, with the category/account last used:
    powers quick-add autocomplete."""
    since = dt.date.today() - dt.timedelta(days=365)
    hid = privacy.hidden(s, viewer)
    rows = s.execute(select(m.Transaction.payee, m.Transaction.account_id, m.Transaction.amount_cents,
                            m.Split.category_id, m.Transaction.date)
                     .join(m.Split, m.Split.transaction_id == m.Transaction.id)
                     .where(m.Transaction.superseded_by_id.is_(None), m.Transaction.type != "transfer",
                            m.Transaction.date >= since, m.Transaction.payee != "",
                            m.Transaction.account_id.notin_(hid or {-1}))
                     .order_by(m.Transaction.date.desc(), m.Transaction.id.desc()).limit(5000)).all()
    out, seen = [], {}
    for payee, acct, amt, cat, d in rows:
        k = payee.strip().lower()
        if k in seen:
            seen[k]["count"] += 1
            if seen[k]["category_id"] is None and cat:
                seen[k]["category_id"] = cat
            continue
        seen[k] = {"payee": payee.strip(), "account_id": acct, "amount_cents": amt, "category_id": cat, "count": 1}
        out.append(seen[k])
        if len(out) >= limit:
            break
    return out
