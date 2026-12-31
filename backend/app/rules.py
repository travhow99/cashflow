"""Deterministic categorization rules. Rules never override a category you chose."""
import re
from typing import Iterable, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from . import models as m


class Compiled:
    def __init__(self, rule):
        self.rule = rule
        pat = rule.pattern.strip()
        if rule.match_type == "regex":
            self._re = re.compile(pat, re.I)
        else:
            self._needle = pat.lower()

    def matches(self, t: m.Transaction) -> bool:
        r = self.rule
        payee = (t.payee or "").strip()
        if r.match_type == "regex":
            if not self._re.search(payee):
                return False
        elif r.match_type == "exact":
            if payee.lower() != self._needle:
                return False
        elif self._needle not in payee.lower():
            return False
        if r.account_id and t.account_id != r.account_id:
            return False
        if r.direction == "in" and t.amount_cents <= 0 or r.direction == "out" and t.amount_cents >= 0:
            return False
        amt = abs(t.amount_cents)
        if r.min_cents is not None and amt < r.min_cents:
            return False
        if r.max_cents is not None and amt > r.max_cents:
            return False
        return True


def validate_pattern(match_type: str, pattern: str) -> Optional[str]:
    if match_type == "regex":
        try:
            re.compile(pattern)
        except re.error as e:
            return f"invalid regex: {e}"
    return None


def needs_category(t: m.Transaction) -> bool:
    return t.type != "transfer" and len(t.splits) == 1 and t.splits[0].category_id is None


def load(s: Session) -> List[Compiled]:
    rules = s.scalars(select(m.Rule).where(m.Rule.active.is_(True)).order_by(m.Rule.priority, m.Rule.id))
    return [Compiled(r) for r in rules]


def first_match(compiled: List[Compiled], t: m.Transaction) -> Optional[m.Rule]:
    return next((c.rule for c in compiled if c.matches(t)), None)


def split_amounts(total: int, percents: List[int]) -> List[int]:
    """Integer-cent shares of total (sign preserved); the rounding remainder goes to the largest share."""
    mag = abs(total)
    parts = [mag * p // 100 for p in percents]
    parts[percents.index(max(percents))] += mag - sum(parts)
    return [-x if total < 0 else x for x in parts]


def _auto_split(t: m.Transaction, rows: List[dict]) -> None:
    amts = split_amounts(t.amount_cents, [r["percent"] for r in rows])
    memo = t.splits[0].memo if t.splits else None
    for sp in list(t.splits):
        t.splits.remove(sp)
    for r, a in zip(rows, amts):
        t.splits.append(m.Split(category_id=r["category_id"], amount_cents=a, memo=memo))


def apply_rule(s: Session, rule: m.Rule, t: m.Transaction) -> None:
    if rule.set_type:
        t.type = rule.set_type
    if rule.split_json and t.type != "transfer":
        _auto_split(t, rule.splits)
    elif rule.category_id and t.type != "transfer":
        t.splits[0].category_id = rule.category_id
    if t.type == "transfer":
        for sp in t.splits:
            sp.category_id = None
    if rule.rename_payee:
        t.payee = rule.rename_payee
    if rule.add_tag:
        name = rule.add_tag.strip().lower()
        tag = s.scalar(select(m.Tag).where(m.Tag.name == name)) or m.Tag(name=name)
        if tag not in t.tags:
            t.tags.append(tag)
    rule.hits = (rule.hits or 0) + 1


def categorize(s: Session, txns: Iterable[m.Transaction], compiled: Optional[List[Compiled]] = None) -> int:
    """Apply the first matching rule to each uncategorized transaction. Returns count changed."""
    compiled = load(s) if compiled is None else compiled
    n = 0
    for t in txns:
        if not needs_category(t):
            continue
        rule = first_match(compiled, t)
        if rule:
            apply_rule(s, rule, t)
            n += 1
    return n


def uncategorized(s: Session) -> List[m.Transaction]:
    q = (select(m.Transaction)
         .where(m.Transaction.superseded_by_id.is_(None), m.Transaction.type != "transfer",
                m.Transaction.splits.any(m.Split.category_id.is_(None)))
         .options(selectinload(m.Transaction.splits), selectinload(m.Transaction.tags)))
    return list(s.scalars(q))
