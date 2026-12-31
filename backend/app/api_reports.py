import datetime as dt
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import auth, budget, models as m, networth, privacy
from .db import get_session

router = APIRouter(prefix="/api")
DB = Depends(get_session)
VIEWER = Depends(auth.current_viewer)


@router.get("/budget")
def get_budget(preset: str = "month", offset: int = 0, start: Optional[dt.date] = None,
               end: Optional[dt.date] = None, today: Optional[dt.date] = None, s: Session = DB):
    today = today or dt.date.today()
    try:
        a, b, label = budget.resolve_range(s, preset, today, offset, start, end)
    except ValueError as e:
        raise HTTPException(422, str(e))
    return budget.report(s, a, b, today, label)


@router.get("/trends")
def get_trends(months: int = 12, interval: str = "month", today: Optional[dt.date] = None, s: Session = DB):
    if interval not in ("month", "quarter"):
        raise HTTPException(422, "interval must be month or quarter")
    return budget.trends(s, max(1, min(months, 60)), today, interval)


class BudgetIn(BaseModel):
    monthly_cents: Optional[int] = Field(None, ge=0)  # null / 0 removes the budget
    rollover: Optional[bool] = None            # None = leave unchanged
    rollover_from: Optional[date] = None       # first-of-month the carry starts; default: this month when switched on


def _apply_rollover(s: Session, b: m.Budget, category_id: int, data: BudgetIn):
    cat = s.get(m.Category, category_id)
    this_month = dt.date.today().replace(day=1)
    if data.rollover is True and cat.kind != "expense":
        raise HTTPException(422, "rollover only applies to expense categories")
    if data.rollover is False:
        b.rollover, b.rollover_from = False, None
        return
    if data.rollover_from is not None:
        rf = data.rollover_from.replace(day=1)
        if rf > this_month:
            raise HTTPException(422, "rollover_from can't be in the future")
        if data.rollover is None and not b.rollover:
            return   # nothing to backdate while rollover is off
        b.rollover, b.rollover_from = True, rf
    elif data.rollover is True and not (b.rollover and b.rollover_from):
        b.rollover, b.rollover_from = True, this_month


@router.put("/budgets/{category_id}", status_code=204)
def set_budget(category_id: int, data: BudgetIn, s: Session = DB):
    if not s.get(m.Category, category_id):
        raise HTTPException(404, "category not found")
    b = s.scalar(select(m.Budget).where(m.Budget.category_id == category_id))
    if not data.monthly_cents:
        if b:
            s.delete(b)
    else:
        if b:
            b.monthly_cents = data.monthly_cents
        else:
            b = m.Budget(category_id=category_id, monthly_cents=data.monthly_cents)
            s.add(b)
        _apply_rollover(s, b, category_id, data)
    s.commit()


@router.post("/budgets/fill")
def fill_budgets(today: Optional[dt.date] = None, s: Session = DB):
    """Give every expense category without a budget its 3-month average, rounded up to $5."""
    today = today or dt.date.today()
    a, b, _ = budget.resolve_range(s, "month", today)
    rep = budget.report(s, a, b, today)
    have = {x.category_id for x in s.scalars(select(m.Budget))}
    n = 0
    for r in rep["rows"]:
        if r["kind"] == "expense" and r["category_id"] not in have and r["avg_monthly_cents"] > 0:
            s.add(m.Budget(category_id=r["category_id"], monthly_cents=-(-r["avg_monthly_cents"] // 500) * 500))
            n += 1
    s.commit()
    return {"created": n}


@router.get("/networth")
def get_networth(days: int = 365, interval: str = "", end: Optional[dt.date] = None, s: Session = DB, viewer: str = VIEWER):
    end = end or dt.date.today()
    start = end - dt.timedelta(days=max(7, min(days, 3650)))
    interval = interval or ("day" if days <= 120 else "week" if days <= 800 else "month")
    if interval not in ("day", "week", "month"):
        raise HTTPException(422, "interval must be day, week or month")
    out = networth.history(s, start, end, interval)
    hid = privacy.hidden(s, viewer)
    if hid:  # balances stay (they feed the household totals); the other person's account names don't
        owners = {a.id: a for a in s.scalars(select(m.Account)) if a.id in hid}
        names = privacy.people(s)
        for a in out["accounts"]:
            if a["id"] in hid:
                a["name"] = privacy.mask_name(owners[a["id"]].type, owners[a["id"]].owner, names)
    return out


class BalanceIn(BaseModel):
    balance_cents: int
    date: Optional[dt.date] = None


@router.post("/accounts/{account_id}/balance", status_code=204)
def update_balance(account_id: int, data: BalanceIn, s: Session = DB, viewer: str = VIEWER):
    if not s.get(m.Account, account_id):
        raise HTTPException(404, "account not found")
    privacy.ensure_can_edit(s, viewer, account_id)
    networth.set_balance(s, account_id, data.balance_cents, data.date)
