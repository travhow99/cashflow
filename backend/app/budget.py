"""Planned vs. actual by category over any date range.

Budgets are monthly amounts. For other ranges they're prorated by calendar month:
each month the range touches contributes (days covered / days in that month).
So a full month = 1x, a quarter = 3x, a 14-day pay period in a 31-day month = 14/31.
"""
import calendar
import datetime as dt
from typing import Dict, List, Optional, Tuple

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import models as m
from .schedule import Rule, occurrences

PRESETS = ("pay_period", "month", "quarter", "ytd", "year", "custom")
LIVE = (m.Transaction.superseded_by_id.is_(None), m.Transaction.status.in_(("posted", "pending")),
        m.Transaction.type != "transfer")


def _month_add(d: dt.date, n: int) -> dt.date:
    y, mo = divmod(d.year * 12 + d.month - 1 + n, 12)
    return dt.date(y, mo + 1, 1)


def month_factor(start: dt.date, end: dt.date) -> float:
    f, cur = 0.0, start.replace(day=1)
    while cur <= end:
        dim = calendar.monthrange(cur.year, cur.month)[1]
        lo, hi = max(start, cur), min(end, cur.replace(day=dim))
        f += ((hi - lo).days + 1) / dim
        cur = _month_add(cur, 1)
    return f


def _extend_back(rule: Rule, years: int = 3) -> Rule:
    """Same rhythm, earlier anchor: lets past pay periods exist even if the schedule's
    'known date' is recent."""
    step = {"weekly": 7, "biweekly": 14}.get(rule.frequency) or (
        rule.interval_days if rule.frequency == "custom_days" else None)
    if rule.frequency == "once":
        return rule
    if step:
        k = (365 * years) // step
        rule.anchor_date = rule.anchor_date - dt.timedelta(days=step * k)
    else:  # month-based: 36 months back keeps monthly/quarterly/yearly alignment
        a = rule.anchor_date
        rule.anchor_date = dt.date(a.year - years, a.month, min(a.day, 28))
    return rule


PER_MONTH = {"weekly": 52 / 12, "biweekly": 26 / 12, "semimonthly": 2, "monthly": 1, "quarterly": 1 / 3,
             "yearly": 1 / 12, "once": 0}


def primary_income(s: Session) -> Optional[m.IncomeSchedule]:
    """Pay periods follow one schedule (with two earners, merging paydays makes 3-day 'periods'):
    the one bringing in the most per month."""
    best, score = None, -1.0
    for inc in s.scalars(select(m.IncomeSchedule).where(m.IncomeSchedule.active.is_(True))):
        per = PER_MONTH.get(inc.frequency) or (30.44 / inc.interval_days if inc.interval_days else 0)
        if inc.amount_cents * per > score:
            best, score = inc, inc.amount_cents * per
    return best


def paydays_around(s: Session, today: dt.date, span: int = 400) -> List[dt.date]:
    days = set()
    inc = primary_income(s)
    for inc in ([inc] if inc else []):
        rule = Rule.of(inc)
        if rule.frequency in ("monthly", "quarterly", "yearly") and not rule.day1:
            rule.day1 = rule.anchor_date.day  # keep the real day when moving the anchor
        days.update(occurrences(_extend_back(rule), today - dt.timedelta(days=span), today + dt.timedelta(days=span)))
    return sorted(days)


def resolve_range(s: Session, preset: str, today: dt.date, offset: int = 0,
                  start: Optional[dt.date] = None, end: Optional[dt.date] = None) -> Tuple[dt.date, dt.date, str]:
    if preset == "custom":
        if not (start and end) or end < start:
            raise ValueError("custom range needs start <= end")
        return start, end, f"{start:%b %-d, %Y} – {end:%b %-d, %Y}"
    if preset == "pay_period":
        pd = paydays_around(s, today)
        past = [d for d in pd if d <= today]
        if past and len(pd) > len(past):
            i = len(past) - 1 + offset
            if 0 <= i < len(pd) - 1:
                a, b = pd[i], pd[i + 1] - dt.timedelta(days=1)
                return a, b, f"{primary_income(s).name}: {a:%b %-d} – {b:%b %-d}"
        preset = "month"  # no pay schedule (or out of range): fall back to month
    if preset == "month":
        a = _month_add(today.replace(day=1), offset)
        b = _month_add(a, 1) - dt.timedelta(days=1)
        return a, b, f"{a:%B %Y}"
    if preset == "quarter":
        q0 = dt.date(today.year, 3 * ((today.month - 1) // 3) + 1, 1)
        a = _month_add(q0, 3 * offset)
        b = _month_add(a, 3) - dt.timedelta(days=1)
        return a, b, f"Q{(a.month - 1) // 3 + 1} {a.year}"
    if preset == "ytd":
        y = today.year + offset
        a = dt.date(y, 1, 1)
        b = today if offset == 0 else dt.date(y, 12, 31)
        return a, b, f"{y} year to date" if offset == 0 else f"{y}"
    if preset == "year":
        y = today.year + offset
        return dt.date(y, 1, 1), dt.date(y, 12, 31), f"{y}"
    raise ValueError(f"unknown preset {preset}")


def _actuals(s: Session, start: dt.date, end: dt.date) -> Dict[Optional[int], int]:
    """Signed sum of split amounts per category (None = uncategorized)."""
    rows = s.execute(select(m.Split.category_id, func.sum(m.Split.amount_cents)).join(m.Transaction)
                     .where(*LIVE, m.Transaction.date >= start, m.Transaction.date <= end)
                     .group_by(m.Split.category_id)).all()
    return {c: int(v or 0) for c, v in rows}


def _uncategorized(s: Session, start: dt.date, end: dt.date) -> Tuple[int, int]:
    q = lambda cond: int(s.scalar(select(func.coalesce(func.sum(m.Split.amount_cents), 0)).join(m.Transaction).where(
        *LIVE, m.Split.category_id.is_(None), cond, m.Transaction.date >= start, m.Transaction.date <= end)) or 0)
    return -q(m.Split.amount_cents < 0), q(m.Split.amount_cents > 0)


def carry_in(s: Session, rollover_from: Optional[dt.date], first: dt.date, monthly: int, today: dt.date,
             cache: Dict[Tuple[int, int], Dict[Optional[int], int]], category_id: int) -> int:
    """Rollover carried into the month starting `first`: sum of (budget - spending) over each full month from
    max(rollover_from's month, January of that year) to the month before `first`. Never reaches into a
    previous year, never counts the current (unfinished) month or later."""
    if not rollover_from:
        return 0
    k = max(rollover_from.replace(day=1), dt.date(first.year, 1, 1))
    stop = min(first, today.replace(day=1))   # exclusive: months before both `first` and the current month
    total = 0
    while k < stop:
        key = (k.year, k.month)
        if key not in cache:
            cache[key] = _actuals(s, k, _month_add(k, 1) - dt.timedelta(days=1))
        total += monthly + cache[key].get(category_id, 0)   # expense actuals are negative
        k = _month_add(k, 1)
    return total


def report(s: Session, start: dt.date, end: dt.date, today: Optional[dt.date] = None, label: str = "") -> dict:
    today = today or dt.date.today()
    factor = month_factor(start, end)
    actual = _actuals(s, start, end)
    # 3 full calendar months before the month the range starts in: a baseline for setting budgets
    base_end = start.replace(day=1) - dt.timedelta(days=1)
    base_start = _month_add(start.replace(day=1), -3)
    baseline = _actuals(s, base_start, base_end)
    brows = list(s.scalars(select(m.Budget)))
    budgets = {b.category_id: b.monthly_cents for b in brows}
    rollovers = {b.category_id: b for b in brows if b.rollover and b.monthly_cents}
    first = start.replace(day=1)
    applied = start.day == 1   # carry-in only folds into ranges that begin on the 1st of a month
    month_cache: Dict[Tuple[int, int], Dict[Optional[int], int]] = {}
    total_days = (end - start).days + 1
    elapsed = (min(today, end) - start).days + 1 if today >= start else 0
    pace = max(0.0, min(1.0, elapsed / total_days))

    rows = []
    for c in s.scalars(select(m.Category).order_by(m.Category.group, m.Category.name)):
        sign = -1 if c.kind == "expense" else 1   # expenses: spending shows positive
        act = sign * actual.get(c.id, 0)
        monthly = budgets.get(c.id)
        planned = round(monthly * factor) if monthly else None
        avg = round(sign * baseline.get(c.id, 0) / 3)
        if not (act or planned or avg):
            continue
        row = {"category_id": c.id, "name": c.name, "group": c.group, "kind": c.kind,
               "is_discretionary": c.is_discretionary, "monthly_cents": monthly,
               "planned_cents": planned, "actual_cents": act,
               "remaining_cents": (planned - act) if planned is not None else None,
               "avg_monthly_cents": avg}
        if c.kind == "expense":
            rb = rollovers.get(c.id)
            on = bool(rb and planned is not None)
            carry = carry_in(s, rb.rollover_from, first, rb.monthly_cents, today, month_cache, c.id) if on else 0
            use = on and applied
            row.update({"rollover": on, "rollover_from": rb.rollover_from if on else None, "carry_in_cents": carry,
                        "rollover_applied": use,
                        "available_cents": (planned + carry) if use else planned})
            if use:
                row["remaining_cents"] = planned + carry - act
        rows.append(row)
    unc_out, unc_in = _uncategorized(s, start, end)
    exp = [r for r in rows if r["kind"] == "expense"]
    inc = [r for r in rows if r["kind"] == "income"]
    spent = sum(r["actual_cents"] for r in exp) + unc_out
    received = sum(r["actual_cents"] for r in inc) + unc_in
    return {
        "start": start, "end": end, "label": label, "month_factor": round(factor, 4), "pace": round(pace, 4),
        "rows": rows,
        "uncategorized": {"out_cents": unc_out, "in_cents": unc_in},
        "totals": {"income_cents": received, "spent_cents": spent, "net_cents": received - spent,
                   "planned_spend_cents": sum(r["planned_cents"] or 0 for r in exp),
                   "planned_income_cents": sum(r["planned_cents"] or 0 for r in inc),
                   "carry_in_cents": sum(r["carry_in_cents"] for r in exp if r.get("rollover_applied"))},
    }


def trends(s: Session, months: int = 12, today: Optional[dt.date] = None, interval: str = "month") -> dict:
    """Spending (expenses, refunds netted) and income per category per month or quarter.
    The current period is included and marked partial."""
    today = today or dt.date.today()
    step = 3 if interval == "quarter" else 1
    cur = today.replace(day=1)
    if step == 3:
        cur = dt.date(today.year, 3 * ((today.month - 1) // 3) + 1, 1)
    n = max(1, months // step)
    periods = []
    for i in range(n - 1, -1, -1):
        a = _month_add(cur, -i * step)
        b = _month_add(a, step) - dt.timedelta(days=1)
        periods.append((a, b))
    cats = {c.id: c for c in s.scalars(select(m.Category))}
    series: Dict[object, List[int]] = {}
    for i, (a, b) in enumerate(periods):
        for cid, v in _actuals(s, a, b).items():
            if cid is not None:
                series.setdefault(cid, [0] * len(periods))[i] = v
        out, inn = _uncategorized(s, a, b)   # money in and out kept apart, not netted
        if out:
            series.setdefault("unc_out", [0] * len(periods))[i] = -out
        if inn:
            series.setdefault("unc_in", [0] * len(periods))[i] = inn
    # averages start where your history starts, so months before your first import don't drag them down
    active = [i for i in range(len(periods)) if any(v[i] for v in series.values())]
    first = active[0] if active else 0
    last_full = len(periods) - 2 if periods and periods[-1][1] >= today else len(periods) - 1
    rows = []
    for cid, vals in series.items():
        c = cats.get(cid) if isinstance(cid, int) else None
        kind = c.kind if c else ("income" if cid == "unc_in" else "expense")
        sign = 1 if kind == "income" else -1
        vals = [sign * v for v in vals]
        if not any(vals):
            continue
        full = vals[first:last_full + 1]
        rows.append({"category_id": cid if isinstance(cid, int) else None, "key": str(cid),
                     "name": c.name if c else "Uncategorized", "group": c.group if c else None,
                     "kind": kind, "values": vals, "total_cents": sum(vals),
                     "avg_cents": round(sum(full) / len(full)) if full else 0})
    rows.sort(key=lambda r: -r["total_cents"])
    exp = [r for r in rows if r["kind"] == "expense"]
    inc = [r for r in rows if r["kind"] == "income"]
    total = [sum(r["values"][i] for r in exp) for i in range(len(periods))]
    income = [sum(r["values"][i] for r in inc) for i in range(len(periods))]
    fmt = (lambda a: f"Q{(a.month - 1) // 3 + 1} {a.year}") if step == 3 else (lambda a: f"{a:%b %Y}")
    return {"interval": interval, "first_index": first, "last_full_index": last_full, "periods": [{"start": a, "end": b, "label": fmt(a), "partial": b >= today} for a, b in periods],
            "spending_total": total, "income_total": income, "categories": rows}
