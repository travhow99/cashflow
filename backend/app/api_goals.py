import datetime as dt
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import auth, goals, models as m, privacy
from .db import get_session

router = APIRouter(prefix="/api/goals")
DB = Depends(get_session)
VIEWER = Depends(auth.current_viewer)


class GoalIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    account_id: int
    monthly_cents: int = Field(0, ge=0)
    contribute_day: int = Field(1, ge=1, le=28)
    target_cents: Optional[int] = Field(None, gt=0)
    due_date: Optional[dt.date] = None
    shared: bool = True
    initial_balance_cents: int = Field(0, ge=0)   # money already set aside when you create it


class GoalUpdate(GoalIn):
    is_archived: bool = False


class MoneyIn(BaseModel):
    amount_cents: int = Field(gt=0)
    note: Optional[str] = Field(None, max_length=200)


def _get(s: Session, gid: int, viewer: str, write: bool = True) -> m.Goal:
    g = s.get(m.Goal, gid)
    if not g or (not g.shared and g.owner != viewer):   # a private goal doesn't exist for the other person
        raise HTTPException(404, "Goal not found")
    return g


def _check_account(s: Session, viewer: str, account_id: int) -> None:
    if not s.get(m.Account, account_id):
        raise HTTPException(422, "unknown account")
    privacy.ensure_can_edit(s, viewer, account_id)


@router.get("")
def list_goals(s: Session = DB, viewer: str = VIEWER):
    goals.accrue(s)
    rows = list(s.scalars(select(m.Goal).where(m.Goal.is_archived.is_(False)).order_by(m.Goal.id)))
    roles = {a.id: a.role for a in s.scalars(select(m.Account))}
    return {"goals": [goals.view(g, viewer) for g in rows],
            # household totals: they explain safe-to-spend, so they include other people's private goals
            "total_balance_cents": sum(g.balance_cents for g in rows),
            "reserved_in_spendable_cents": sum(g.balance_cents for g in rows if roles.get(g.account_id) == "spendable"),
            "monthly_total_cents": sum(g.monthly_cents for g in rows)}


@router.post("", status_code=201)
def create_goal(data: GoalIn, s: Session = DB, viewer: str = VIEWER):
    _check_account(s, viewer, data.account_id)
    today = dt.date.today()
    g = m.Goal(**data.model_dump(exclude={"initial_balance_cents"}), owner=viewer, balance_cents=data.initial_balance_cents,
               last_contrib_month=(today.replace(day=1) - dt.timedelta(days=1)).strftime("%Y-%m"))   # this month's set-aside is due
    s.add(g)
    s.flush()
    if data.initial_balance_cents:
        s.add(m.GoalEntry(goal_id=g.id, date=today, amount_cents=data.initial_balance_cents, kind="deposit", note="Starting balance"))
    s.commit()
    goals.accrue(s)
    s.refresh(g)
    return goals.view(g, viewer)


@router.put("/{gid}")
def update_goal(gid: int, data: GoalUpdate, s: Session = DB, viewer: str = VIEWER):
    g = _get(s, gid, viewer)
    if data.account_id != g.account_id:
        _check_account(s, viewer, data.account_id)
    if data.shared != g.shared and g.owner != viewer:
        raise HTTPException(403, "Only the person who made this goal can change who sees it.")
    for k, v in data.model_dump(exclude={"initial_balance_cents"}).items():
        setattr(g, k, v)
    s.commit()
    return goals.view(g, viewer)


@router.delete("/{gid}", status_code=204)
def delete_goal(gid: int, s: Session = DB, viewer: str = VIEWER):
    g = _get(s, gid, viewer)
    for e in s.scalars(select(m.GoalEntry).where(m.GoalEntry.goal_id == gid)):
        s.delete(e)
    s.flush()
    s.delete(g)   # its balance simply stops being earmarked and counts as free again
    s.commit()


@router.post("/{gid}/deposit")
def deposit(gid: int, data: MoneyIn, s: Session = DB, viewer: str = VIEWER):
    g = _get(s, gid, viewer)
    g.balance_cents += data.amount_cents
    g.behind_cents = max(0, g.behind_cents - data.amount_cents)   # extra money makes up missed months first
    s.add(m.GoalEntry(goal_id=gid, date=dt.date.today(), amount_cents=data.amount_cents, kind="deposit", note=data.note))
    s.commit()
    return goals.view(g, viewer)


@router.post("/{gid}/withdraw")
def withdraw(gid: int, data: MoneyIn, s: Session = DB, viewer: str = VIEWER):
    g = _get(s, gid, viewer)
    if data.amount_cents > g.balance_cents:
        raise HTTPException(422, f"Only ${g.balance_cents / 100:,.2f} is set aside in this goal.")
    g.balance_cents -= data.amount_cents
    s.add(m.GoalEntry(goal_id=gid, date=dt.date.today(), amount_cents=-data.amount_cents, kind="withdrawal", note=data.note))
    s.commit()
    return goals.view(g, viewer)


@router.get("/{gid}/entries")
def entries(gid: int, s: Session = DB, viewer: str = VIEWER):
    _get(s, gid, viewer)
    rows = s.scalars(select(m.GoalEntry).where(m.GoalEntry.goal_id == gid).order_by(m.GoalEntry.id.desc()).limit(200))
    return [{"date": e.date, "amount_cents": e.amount_cents, "kind": e.kind, "note": e.note} for e in rows]
