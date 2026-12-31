"""Savings goals and sinking funds.

A goal is money set aside inside an account (an emergency fund, a 529, next year's car insurance). Each month, on its day,
the monthly amount is added to the goal's balance. That balance is *earmarked*: the forecast treats it as not free, so it
never counts toward "safe to spend" (inside a spendable account) and is never offered to cover a shortfall (inside a
reserve account). Nothing moves in the bank; this app only keeps the books.

If a spendable account can't spare the full amount (safe-to-spend would go negative) only what fits is set aside; the
rest is shown as "behind" and is NOT made up automatically.
"""
import datetime as dt
import math
from typing import List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models as m

MAX_CATCH_UP_MONTHS = 24


def _mk(d: dt.date) -> str:
    return f"{d:%Y-%m}"


def _month_start(key: str) -> dt.date:
    return dt.date(int(key[:4]), int(key[5:7]), 1)


def _next_month(d: dt.date) -> dt.date:
    return (d.replace(day=1) + dt.timedelta(days=32)).replace(day=1)


def due_months(g: m.Goal, today: dt.date) -> List[dt.date]:
    """First-of-month dates whose set-aside has come due and not been handled yet."""
    if g.is_archived or g.monthly_cents <= 0:
        return []
    cur = today.replace(day=1)
    nxt = _month_start(g.last_contrib_month).replace(day=1) if g.last_contrib_month else None
    start = _next_month(nxt) if nxt else (g.created_at.date().replace(day=1) if g.created_at else cur)
    out = []
    while start <= cur and len(out) < MAX_CATCH_UP_MONTHS:
        if start < cur or today.day >= min(g.contribute_day, 28):
            out.append(start)
        start = _next_month(start)
    return out


def accrue(s: Session, today: Optional[dt.date] = None) -> int:
    """Add every monthly set-aside that has come due. Idempotent. Returns how many were handled."""
    from . import service  # lazy: service builds the forecast and calls back into here
    today = today or dt.date.today()
    goals = list(s.scalars(select(m.Goal).where(m.Goal.is_archived.is_(False)).order_by(m.Goal.id)))
    n = 0
    for g in goals:
        for first in due_months(g, today):
            want = g.monthly_cents
            if g.target_cents is not None:
                want = min(want, max(0, g.target_cents - g.balance_cents))   # fully funded: nothing more to add
            put = want
            if want > 0 and s.get(m.Account, g.account_id).role == "spendable":
                room = service.build_forecast(s, today, viewer="p1", accrue=False).safe_to_spend_cents
                put = max(0, min(want, room))                              # only what fits
            day = first.replace(day=min(g.contribute_day, 28))
            if put > 0:
                g.balance_cents += put
                s.add(m.GoalEntry(goal_id=g.id, date=day, amount_cents=put, kind="monthly"))
            if put < want:
                g.behind_cents += want - put
                s.add(m.GoalEntry(goal_id=g.id, date=day, amount_cents=0, kind="short",
                                  note=f"Only ${put / 100:,.2f} of ${want / 100:,.2f} fit this month"))
            g.last_contrib_month = _mk(first)
            s.commit()   # the next goal's "what fits" must see this one
            n += 1
    return n


def view(g: m.Goal, viewer: str, today: Optional[dt.date] = None) -> dict:
    """What `viewer` may see. A private goal shows the other person only its existence and monthly amount."""
    today = today or dt.date.today()
    mine = g.shared or g.owner == viewer
    if not mine:
        return {"id": g.id, "name": "Private goal", "private": True, "mine": False, "shared": False,
                "monthly_cents": g.monthly_cents, "account_id": None, "balance_cents": None, "target_cents": None,
                "due_date": None, "behind_cents": None, "contribute_day": None}
    out = {"id": g.id, "name": g.name, "private": False, "mine": True, "shared": g.shared, "owner": g.owner,
           "account_id": g.account_id, "monthly_cents": g.monthly_cents, "contribute_day": g.contribute_day,
           "target_cents": g.target_cents, "due_date": g.due_date, "balance_cents": g.balance_cents,
           "behind_cents": g.behind_cents, "is_archived": g.is_archived}
    if g.target_cents:
        out["progress_pct"] = min(100, round(g.balance_cents / g.target_cents * 100))
        out["funded"] = g.balance_cents >= g.target_cents
        if g.due_date and not out["funded"]:
            months = max(1, (g.due_date.year - today.year) * 12 + g.due_date.month - today.month)
            need = math.ceil((g.target_cents - g.balance_cents) / months)
            out.update(months_left=months, needed_monthly_cents=need, on_track=g.monthly_cents >= need)
        elif g.monthly_cents and not out["funded"]:
            out["months_to_go"] = math.ceil((g.target_cents - g.balance_cents) / g.monthly_cents)
    return out
