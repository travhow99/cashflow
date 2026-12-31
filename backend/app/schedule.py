"""Date-rule engine: expands a recurrence into concrete (business-day adjusted) dates."""
import calendar
import datetime as dt
from dataclasses import dataclass
from functools import lru_cache
from typing import List, Optional

import holidays

ONE = dt.timedelta(days=1)
STEP_DAYS = {"weekly": 7, "biweekly": 14}
STEP_MONTHS = {"monthly": 1, "quarterly": 3, "yearly": 12}


@dataclass
class Rule:
    frequency: str
    anchor_date: dt.date
    day1: Optional[int] = None
    day2: Optional[int] = None
    interval_days: Optional[int] = None
    adjust: str = "before"  # before|after|none
    end_date: Optional[dt.date] = None

    @classmethod
    def of(cls, obj) -> "Rule":
        return cls(obj.frequency, obj.anchor_date, obj.day1, obj.day2, obj.interval_days,
                   obj.adjust or "before", obj.end_date)


@lru_cache(maxsize=None)
def _us_holidays(year: int):
    return holidays.US(years=year)  # federal holidays ≈ Federal Reserve bank holidays


def is_business_day(d: dt.date) -> bool:
    return d.weekday() < 5 and d not in _us_holidays(d.year)


def adjust(d: dt.date, how: str) -> dt.date:
    if how == "none":
        return d
    step = -ONE if how == "before" else ONE
    while not is_business_day(d):
        d += step
    return d


def clamp_day(year: int, month: int, day: int) -> dt.date:
    return dt.date(year, month, min(day, calendar.monthrange(year, month)[1]))


def _add_months(year: int, month: int, n: int):
    idx = year * 12 + (month - 1) + n
    return idx // 12, idx % 12 + 1


def _nominal(rule: Rule, start: dt.date, end: dt.date) -> List[dt.date]:
    f, a = rule.frequency, rule.anchor_date
    if f == "once":
        return [a]
    if f in STEP_DAYS or f == "custom_days":
        step = STEP_DAYS.get(f) or rule.interval_days
        if not step or step < 1:
            raise ValueError("custom_days needs interval_days >= 1")
        k = (start - a).days // step  # floor; may be negative
        d = a + dt.timedelta(days=step * k)
        out = []
        while d <= end:
            if d >= start:
                out.append(d)
            d += dt.timedelta(days=step)
        return out
    if f == "semimonthly":
        days = sorted({rule.day1 or 1, rule.day2 or 15})
        months = 1
    elif f in STEP_MONTHS:
        days = [rule.day1 or a.day]
        months = STEP_MONTHS[f]
    else:
        raise ValueError(f"unknown frequency {f}")
    out = []
    y, m = start.year, start.month
    while dt.date(y, m, 1) <= end:
        if ((y * 12 + m) - (a.year * 12 + a.month)) % months == 0:
            out.extend(clamp_day(y, m, d) for d in days)
        y, m = _add_months(y, m, 1)
    return [d for d in out if start <= d <= end]


def occurrences(rule: Rule, start: dt.date, end: dt.date) -> List[dt.date]:
    """Adjusted dates in [start, end], never before the anchor nor after end_date."""
    pad = dt.timedelta(days=7)  # catch dates that roll across the window edge
    lo = max(start - pad, rule.anchor_date) if rule.frequency != "once" else rule.anchor_date
    out = []
    for nd in _nominal(rule, lo, end + pad):
        if nd < rule.anchor_date or (rule.end_date and nd > rule.end_date):
            continue
        d = adjust(nd, rule.adjust)
        if start <= d <= end and d not in out:
            out.append(d)
    return sorted(out)
