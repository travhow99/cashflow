import json
from typing import List

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from . import auth, models as m, privacy, rules
from .db import get_session
from .schemas import RuleIn, RuleOut, RulePreview, TransactionOut

router = APIRouter(prefix="/api/rules")
DB = Depends(get_session)


def _validate(s: Session, data: RuleIn):
    err = rules.validate_pattern(data.match_type, data.pattern)
    if err:
        raise HTTPException(422, err)
    if data.category_id and not s.get(m.Category, data.category_id):
        raise HTTPException(422, "unknown category")
    for sp in data.splits or []:
        if not s.get(m.Category, sp.category_id):
            raise HTTPException(422, "unknown category")
    if data.account_id and not s.get(m.Account, data.account_id):
        raise HTTPException(422, "unknown account")


def _cols(data: RuleIn) -> dict:
    d = data.model_dump(exclude={"splits"})
    d["split_json"] = json.dumps(d_s) if (d_s := [x.model_dump() for x in data.splits or []]) else None
    return d


@router.get("", response_model=List[RuleOut])
def list_rules(s: Session = DB):
    return list(s.scalars(select(m.Rule).order_by(m.Rule.priority, m.Rule.id)))


@router.post("", response_model=RuleOut, status_code=201)
def create_rule(data: RuleIn, apply: bool = False, s: Session = DB):
    _validate(s, data)
    rule = m.Rule(**_cols(data))
    s.add(rule)
    s.flush()
    if apply:
        rules.categorize(s, rules.uncategorized(s))
    s.commit()
    return rule


@router.put("/{rule_id}", response_model=RuleOut)
def update_rule(rule_id: int, data: RuleIn, s: Session = DB):
    rule = s.get(m.Rule, rule_id) or _404()
    _validate(s, data)
    for k, v in _cols(data).items():
        setattr(rule, k, v)
    s.commit()
    return rule


@router.delete("/{rule_id}", status_code=204)
def delete_rule(rule_id: int, s: Session = DB):
    s.delete(s.get(m.Rule, rule_id) or _404())
    s.commit()


@router.post("/preview", response_model=RulePreview)
def preview(data: RuleIn, s: Session = DB, viewer: str = Depends(auth.current_viewer)):
    """What would this (unsaved) rule match among existing transactions?"""
    _validate(s, data)
    c = rules.Compiled(m.Rule(**_cols(data)))
    allq = select(m.Transaction).where(m.Transaction.superseded_by_id.is_(None)).options(
        selectinload(m.Transaction.splits), selectinload(m.Transaction.tags)).order_by(m.Transaction.date.desc())
    hits = [t for t in s.scalars(allq) if c.matches(t)]
    existing = rules.load(s)
    change = [t for t in hits if rules.needs_category(t) and rules.first_match(existing, t) is None]
    sample = privacy.redact_txns(s, viewer, [TransactionOut.model_validate(t) for t in hits[:15]])
    return {"matching": len(hits), "would_change": len(change), "sample": sample}


@router.post("/apply")
def apply_all(s: Session = DB):
    """Run all active rules over every uncategorized transaction."""
    n = rules.categorize(s, rules.uncategorized(s))
    s.commit()
    return {"changed": n}


@router.post("/{rule_id}/run")
def run_rule(rule_id: int, s: Session = DB):
    """Apply one rule to every matching transaction, even already-categorized ones (skips paired transfers)."""
    rule = s.get(m.Rule, rule_id) or _404()
    c = rules.Compiled(rule)
    n = 0
    for t in s.scalars(select(m.Transaction).where(m.Transaction.superseded_by_id.is_(None),
                                                   m.Transaction.transfer_group_id.is_(None))):
        if c.matches(t):
            rules.apply_rule(s, rule, t)
            n += 1
    s.commit()
    return {"changed": n}


def _404():
    raise HTTPException(404, "rule not found")
