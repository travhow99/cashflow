"""Gathers ledger + schedules from the DB and feeds the pure forecast engine."""
import datetime as dt
from typing import Dict, List, Optional, Tuple

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import forecast as fc, ledger, models as m, privacy
from .schedule import Rule, STEP_DAYS, adjust, clamp_day, occurrences

GEN_DAYS = 120  # generate this far ahead; the engine trims to the payday after next
ALLOWANCE_LOOKBACK = 90
LIVE = (m.Transaction.superseded_by_id.is_(None), m.Transaction.status.in_(("posted", "pending")))


def _history(s: Session, account_id: int, pattern: Optional[str], sign: int,
             since: Optional[dt.date] = None) -> List[m.Transaction]:
    """Newest-first ledger rows matching a schedule (payee substring, same direction)."""
    if not pattern:
        return []
    q = select(m.Transaction).where(
        *LIVE, m.Transaction.account_id == account_id, m.Transaction.type != "transfer",
        m.Transaction.payee.ilike(f"%{pattern.strip()}%"),
        (m.Transaction.amount_cents > 0) if sign > 0 else (m.Transaction.amount_cents < 0))
    if since:
        q = q.where(m.Transaction.date >= since)
    return list(s.scalars(q.order_by(m.Transaction.date.desc())))


def estimate_amount(item, history: List[m.Transaction]) -> Tuple[int, bool]:
    """(positive cents, is_estimate). Uses the last 3 posted matches when configured."""
    mode = getattr(item, "estimate", None) or getattr(item, "kind", "fixed")
    recent = [abs(t.amount_cents) for t in history if t.status == "posted"][:3]
    if mode == "fixed" or not recent:
        return item.amount_cents, mode != "fixed"
    if mode == "conservative":
        return min(recent), True
    return round(sum(recent) / len(recent)), True  # average / variable


def _match_window(rule: Rule) -> int:
    step = STEP_DAYS.get(rule.frequency) or rule.interval_days or 30
    return max(1, min(7, step // 2))


def _unpaid(occ: List[dt.date], history: List[m.Transaction], today: dt.date, window: int) -> List[dt.date]:
    """Drop occurrences that already happened (a matching txn within `window` days before)."""
    pool = sorted(history, key=lambda t: t.date)
    used = set()
    out = []
    for d in occ:
        hit = next((t for t in pool if t.id not in used
                    and d - dt.timedelta(days=window) <= t.date <= max(today, d)), None)
        if hit and d <= today + dt.timedelta(days=window):
            used.add(hit.id)
        else:
            out.append(d)
    return out


def schedule_events(s: Session, today: dt.date, end: dt.date) -> List[fc.Event]:
    events: List[fc.Event] = []
    for kind, model, sign in (("income", m.IncomeSchedule, 1), ("bill", m.Bill, -1)):
        for item in s.scalars(select(model).where(model.active.is_(True))):
            rule = Rule.of(item)
            hist = _history(s, item.account_id, item.match_payee, sign)
            amount, est = estimate_amount(item, hist)
            for d in _unpaid(occurrences(rule, today, end), hist, today, _match_window(rule)):
                events.append(fc.Event(d, item.account_id, sign * amount, item.name, kind, est,
                                       f"{kind}:{item.id}"))
    # one-off scheduled ledger entries; overdue ones are assumed to still happen today
    for t in s.scalars(select(m.Transaction).where(
            m.Transaction.status == "scheduled", m.Transaction.superseded_by_id.is_(None),
            m.Transaction.date <= end)):
        events.append(fc.Event(max(t.date, today), t.account_id, t.amount_cents,
                               t.payee or "Scheduled", "scheduled", False, f"txn:{t.id}"))
    return events


def _balance_on(s: Session, acct: m.Account, day: dt.date) -> int:
    total = s.scalar(select(func.coalesce(func.sum(m.Transaction.amount_cents), 0)).where(
        *LIVE, m.Transaction.account_id == acct.id, m.Transaction.date <= day))
    return acct.opening_balance_cents + (total or 0)


def card_events(s: Session, today: dt.date, end: dt.date, balances: Dict[int, dict]) -> List[fc.Event]:
    """Statement-balance payments: due1 = last statement minus payments since; due2 = the rest."""
    events = []
    cards = s.scalars(select(m.Account).where(
        m.Account.type == "credit", m.Account.is_archived.is_(False),
        m.Account.payment_due_day.isnot(None), m.Account.statement_close_day.isnot(None),
        m.Account.pay_from_account_id.isnot(None)))
    for card in cards:
        owed_now = -balances.get(card.id, {}).get("balance_cents", card.opening_balance_cents)
        if owed_now <= 0:
            continue
        dues = []
        y, mth = today.year, today.month
        for k in range(-1, 4):
            yy, mm = divmod(y * 12 + mth - 1 + k, 12)
            due = adjust(clamp_day(yy, mm + 1, card.payment_due_day), "before")
            if today <= due <= end:
                dues.append(due)
        if not dues:
            continue
        due1 = dues[0]
        close1 = _close_before(due1, card.statement_close_day)
        if close1 > today:  # statement not cut yet: everything owed lands on due1
            amounts = [owed_now]
        else:
            stmt = -_balance_on(s, card, close1)
            paid = s.scalar(select(func.coalesce(func.sum(m.Transaction.amount_cents), 0)).where(
                *LIVE, m.Transaction.account_id == card.id, m.Transaction.amount_cents > 0,
                m.Transaction.date > close1)) or 0
            first = max(0, min(stmt - paid, owed_now))
            amounts = [first, owed_now - first]
        for due, amt in zip(dues, amounts):
            if amt > 0:
                events.append(fc.Event(due, card.pay_from_account_id, -amt, f"{card.name} payment",
                                       "card", due != due1, f"card:{card.id}"))
    return events


def _close_before(due: dt.date, close_day: int) -> dt.date:
    """Most recent statement close strictly before the due date."""
    for back in range(0, 3):
        yy, mm = divmod(due.year * 12 + due.month - 1 - back, 12)
        c = clamp_day(yy, mm + 1, close_day)
        if c < due:
            return c
    raise ValueError("no close date")


def daily_allowance(s: Session, today: dt.date) -> int:
    since = today - dt.timedelta(days=ALLOWANCE_LOOKBACK)
    first = s.scalar(select(func.min(m.Transaction.date)).where(*LIVE))
    if not first:
        return 0
    spent = s.scalar(
        select(func.coalesce(func.sum(m.Split.amount_cents), 0))
        .join(m.Transaction).join(m.Category)
        .where(*LIVE, m.Category.is_discretionary.is_(True), m.Transaction.type != "transfer",
               m.Transaction.date >= since, m.Transaction.date < today)) or 0
    days = max(14, min(ALLOWANCE_LOOKBACK, (today - max(first, since)).days))
    return max(0, round(-spent / days))


def build_forecast(s: Session, today: Optional[dt.date] = None,
                   allowance_override: Optional[int] = None, viewer: str = "p1", accrue: bool = True) -> fc.Forecast:
    today = today or dt.date.today()
    end = today + dt.timedelta(days=GEN_DAYS)
    bals = ledger.account_balances(s)
    if accrue:  # monthly goal set-asides that came due since last looked at (lazy import: goals uses this module)
        from . import goals
        goals.accrue(s, today)
    buckets: Dict[int, int] = {}
    for b in s.scalars(select(m.Bucket)):
        buckets[b.account_id] = buckets.get(b.account_id, 0) + b.allocated_cents
    for g in s.scalars(select(m.Goal).where(m.Goal.is_archived.is_(False))):   # goal money is earmarked, never free
        buckets[g.account_id] = buckets.get(g.account_id, 0) + g.balance_cents
    accounts = [
        fc.AccountState(a.id, a.name, a.role, bals.get(a.id, {}).get("balance_cents", a.opening_balance_cents),
                        a.min_buffer_cents, buckets.get(a.id, 0))
        for a in s.scalars(select(m.Account).where(m.Account.is_archived.is_(False)))
    ]
    events = schedule_events(s, today, end) + card_events(s, today, end, bals)
    hid = privacy.hidden(s, viewer)
    if hid:  # the other person's accounts: totals stay, names/payees don't
        names, owner = privacy.people(s), {a.id: a for a in s.scalars(select(m.Account)) if a.id in hid}
        for a in accounts:
            if a.id in hid:
                a.name = privacy.mask_name(owner[a.id].type, owner[a.id].owner, names)
        for e in events:
            if e.account_id in hid:
                e.label = {"income": "Private income", "bill": "Private bill", "card": f"{owner[e.account_id].owner and names[owner[e.account_id].owner]}'s card payment"}.get(e.kind, "Private")
    allowance = daily_allowance(s, today) if allowance_override is None else allowance_override
    return fc.run(today, accounts, events, allowance)
