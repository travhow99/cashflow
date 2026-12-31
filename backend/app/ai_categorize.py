"""AI category suggestions for uncategorized transactions.

One prompt per batch: the category list, up to 60 examples of how you've categorized payees
before, and the distinct uncategorized payees (redacted). Suggestions land in a review queue;
nothing is changed until you accept one (optionally creating a rule so it never needs AI again).
"""
from collections import OrderedDict
from typing import Dict, List, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from . import ai, models as m, rules
from .detect import normalize_payee

MAX_PAYEES = 80
SCHEMA = {
    "type": "object",
    "properties": {"items": {"type": "array", "items": {
        "type": "object",
        "properties": {"i": {"type": "integer"}, "category": {"type": ["string", "null"]},
                       "confidence": {"type": "number"}, "reason": {"type": "string"}},
        "required": ["i", "category", "confidence", "reason"]}}},
    "required": ["items"],
}


def _queue_ids(s: Session) -> set:
    return set(s.scalars(select(m.AiSuggestion.transaction_id).where(m.AiSuggestion.status == "pending")))


def candidates(s: Session) -> List[m.Transaction]:
    queued = _queue_ids(s)
    return [t for t in rules.uncategorized(s) if rules.needs_category(t) and t.id not in queued
            and t.status in ("posted", "pending")]


def _examples(s: Session, limit: int = 60) -> List[tuple]:
    rows = s.execute(select(m.Transaction.payee, m.Category.name, func.count())
                     .join(m.Split, m.Split.transaction_id == m.Transaction.id)
                     .join(m.Category, m.Category.id == m.Split.category_id)
                     .where(m.Transaction.superseded_by_id.is_(None), m.Transaction.type != "transfer")
                     .group_by(m.Transaction.payee, m.Category.name)
                     .order_by(func.count().desc()).limit(limit * 3)).all()
    seen, out = set(), []
    for payee, cat, _ in rows:
        k = normalize_payee(payee)
        if k and k not in seen:
            seen.add(k)
            out.append((payee, cat))
        if len(out) >= limit:
            break
    return out


def build_prompt(cats: List[m.Category], examples: List[tuple], groups: List[dict], redact: bool) -> str:
    r = ai.redact if redact else (lambda x: x)
    lines = ["You categorize personal bank transactions for a household budget app.",
             "Pick the single best category for each payee below, using ONLY a category name from the list,",
             "exactly as written. Use null if you genuinely can't tell (e.g. a person's name, a vague transfer, ATM).",
             "Negative amounts are money out, positive are money in; income categories only fit money in.",
             "confidence is 0-1. reason: a few words. Return every i.", "", "Categories:"]
    for c in cats:
        lines.append(f"- {c.name} ({c.kind}{', ' + c.group if c.group else ''})")
    if examples:
        lines += ["", "How this household categorized payees before (follow these habits):"]
        lines += [f"- {r(p)} -> {c}" for p, c in examples]
    lines += ["", "Payees to categorize (i | payee | typical amount | count):"]
    for i, g in enumerate(groups):
        lines.append(f"{i} | {r(g['payee'])} | {g['amount_cents'] / 100:+.2f} | {g['count']}")
    return "\n".join(lines)


def suggest(s: Session, limit: int = MAX_PAYEES, viewer: str = "p1") -> Dict[str, int]:
    txns = candidates(s)
    if not txns:
        return {"payees": 0, "suggested": 0, "unsure": 0}
    groups: "OrderedDict[str, dict]" = OrderedDict()
    for t in sorted(txns, key=lambda t: t.date, reverse=True):
        k = (normalize_payee(t.payee) or t.payee.lower()) + ("+" if t.amount_cents > 0 else "-")
        g = groups.setdefault(k, {"payee": t.payee, "amount_cents": t.amount_cents, "count": 0, "txns": []})
        g["count"] += 1
        g["txns"].append(t)
    gl = list(groups.values())[:limit]
    cats = list(s.scalars(select(m.Category).order_by(m.Category.name)))
    by_name = {c.name.lower(): c for c in cats}
    cfg = ai.get_settings(s)
    out = ai.complete(s, build_prompt(cats, _examples(s), gl, cfg["redact"]), SCHEMA, viewer=viewer, source="categorize")
    made = unsure = 0
    for it in (out or {}).get("items", []):
        i = it.get("i")
        if not isinstance(i, int) or not 0 <= i < len(gl):
            continue
        c = by_name.get(str(it.get("category") or "").strip().lower())
        if not c or (c.kind == "income" and gl[i]["amount_cents"] < 0):  # expense cats may take refunds
            unsure += 1
            continue
        conf = max(0.0, min(1.0, float(it.get("confidence") or 0)))
        for t in gl[i]["txns"]:
            s.add(m.AiSuggestion(transaction_id=t.id, category_id=c.id, confidence=conf,
                                 reason=str(it.get("reason") or "")[:300]))
            made += 1
    s.commit()
    return {"payees": len(gl), "suggested": made, "unsure": unsure, "remaining": max(0, len(groups) - len(gl))}


def queue(s: Session, hidden: frozenset = frozenset()) -> List[dict]:
    rows = s.scalars(select(m.AiSuggestion).where(m.AiSuggestion.status == "pending")
                     .order_by(m.AiSuggestion.confidence.desc(), m.AiSuggestion.id))
    out = []
    for sg in rows:
        t = s.get(m.Transaction, sg.transaction_id)
        if not t or not rules.needs_category(t):   # categorized by hand meanwhile
            sg.status = "rejected"
            continue
        if t.account_id in hidden:  # waits in the other person's queue; payees stay private
            continue
        out.append({"id": sg.id, "transaction_id": t.id, "date": t.date, "payee": t.payee,
                    "amount_cents": t.amount_cents, "account_id": t.account_id, "category_id": sg.category_id,
                    "confidence": sg.confidence, "reason": sg.reason})
    s.commit()
    return out


def resolve(s: Session, ids: List[int], action: str, category_id: Optional[int] = None,
            make_rule: bool = False) -> int:
    """accept (use the AI's category), correct (use category_id), reject. Returns transactions changed."""
    n = 0
    made_rules = set()
    for sg in s.scalars(select(m.AiSuggestion).where(m.AiSuggestion.id.in_(ids), m.AiSuggestion.status == "pending")):
        t = s.scalar(select(m.Transaction).where(m.Transaction.id == sg.transaction_id)
                     .options(selectinload(m.Transaction.splits)))
        if action == "reject" or not t or not rules.needs_category(t):
            sg.status = "rejected"
            continue
        cat = category_id if action == "correct" else sg.category_id
        t.splits[0].category_id = cat
        sg.status = "corrected" if action == "correct" else "accepted"
        n += 1
        key = normalize_payee(t.payee)
        if make_rule and key and (key, cat) not in made_rules:
            made_rules.add((key, cat))
            exists = s.scalar(select(m.Rule).where(m.Rule.pattern == key, m.Rule.category_id == cat))
            if not exists:
                s.add(m.Rule(pattern=key, match_type="contains", category_id=cat, priority=200,
                             direction="in" if t.amount_cents > 0 else "out"))
    s.commit()
    return n
