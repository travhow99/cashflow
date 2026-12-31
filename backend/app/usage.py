"""Estimating each person's share of the Claude 5-hour / weekly limit.

The plan only reports account-wide utilization, never per person. So the app logs every call it makes (who, notional cost,
and the meter reading at the start) and learns how many meter points a dollar of its own calls moves the meter:

    points per dollar = (meter now - meter at the window's first call) / (cost of the app's calls in between)

Other use of the account (your Terminal) only ever adds to the numerator, so this can over-estimate; the median over several
recent windows, and requiring a real movement of the meter (>= 5 points, so 1% rounding is a small error), keep that in check.
Until it has a trustworthy estimate the caller falls back to the exact ceiling rule.
"""
import statistics
from typing import Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models as m

COLS = {"five_hour": ("u5", "r5"), "seven_day": ("u7", "r7")}
MIN_COST, MIN_MOVE, WINDOWS = 0.25, 0.05, 6


def log(s: Session, viewer: str, source: str, cost: Optional[float], rate: Optional[dict], cached: Dict[str, dict]) -> None:
    """Record a finished call. `rate` is the CLI's rate_limit_info (None -> fall back to the cached readings)."""
    def read(key):
        w = ((rate or {}).get("unifiedWindows") or {}).get(key)
        if w and w.get("utilization") is not None:
            return w["utilization"], w.get("resetsAt")
        c = cached.get(key) or {}
        return c.get("utilization"), c.get("resets_at")
    (u5, r5), (u7, r7) = read("five_hour"), read("seven_day")
    s.add(m.AiUsage(viewer=viewer, source=source, cost_usd=float(cost or 0), u5=u5, r5=r5, u7=u7, r7=r7))
    s.commit()


def _rows(s: Session, key: str, resets_at: int) -> List[m.AiUsage]:
    u, r = COLS[key]
    return list(s.scalars(select(m.AiUsage).where(getattr(m.AiUsage, r) == resets_at).order_by(m.AiUsage.id)))


def points_per_dollar(s: Session, key: str) -> Optional[float]:
    """Median over recent windows that have enough data, or None."""
    u, r = COLS[key]
    resets = [x for x in s.scalars(select(getattr(m.AiUsage, r)).where(getattr(m.AiUsage, r).isnot(None))
                                   .distinct().order_by(getattr(m.AiUsage, r).desc()).limit(WINDOWS))]
    ks = []
    for rs in resets:
        rows = [x for x in _rows(s, key, rs) if getattr(x, u) is not None]
        if len(rows) < 2:
            continue
        move = getattr(rows[-1], u) - getattr(rows[0], u)
        basis = sum(x.cost_usd for x in rows[:-1])   # calls before the last reading are what moved it
        if basis >= MIN_COST and move >= MIN_MOVE:
            ks.append(move / basis)
    return statistics.median(ks) if ks else None


def partner_used_points(s: Session, key: str, resets_at: int) -> Optional[float]:
    """Estimated meter points (0-100) used by everyone except the first person in this window; None if not calibrated yet."""
    k = points_per_dollar(s, key)
    if k is None:
        return None
    cost = sum(x.cost_usd for x in _rows(s, key, resets_at) if x.viewer != "p1")
    return cost * k * 100
