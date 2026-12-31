"""Pure cash-flow forecast. No DB access: give it balances + dated events, get a projection.

Definitions (all cents, spendable = accounts with role "spendable"):
  after_bills   = lowest projected spendable total before the 2nd payday, minus buffers.
                  This is what's left for groceries/gas/fun after every known bill.
  safe_to_spend = same, but also reserving `daily_allowance` for each day (normal
                  discretionary spending). Extra money you can spend today without trouble.
Within a day, income lands before outflows.
"""
import datetime as dt
from dataclasses import asdict, dataclass, field
from typing import Dict, List, Optional


@dataclass
class AccountState:
    id: int
    name: str
    role: str
    balance_cents: int
    buffer_cents: int = 0
    bucket_cents: int = 0  # earmarked; not available to cover shortfalls


@dataclass
class Event:
    date: dt.date
    account_id: int
    amount_cents: int  # signed
    label: str
    kind: str  # income|bill|card|scheduled
    estimated: bool = False
    ref: Optional[str] = None  # e.g. "bill:3"


@dataclass
class Alert:
    kind: str       # shortfall|tight|account_low|runway|setup
    severity: str   # danger|warn|info
    message: str
    date: Optional[dt.date] = None
    amount_cents: Optional[int] = None
    suggest_from_account_id: Optional[int] = None


@dataclass
class Day:
    date: dt.date
    total_cents: int            # spendable total, end of day
    accounts: Dict[int, int]    # every account, end of day
    events: List[Event] = field(default_factory=list)


@dataclass
class Period:
    start: dt.date
    end: dt.date            # payday that closes the period (exclusive)
    income_cents: int
    bills_cents: int        # outflows (positive number)
    low_cents: int          # lowest spendable total in period, minus buffers
    events: List[Event]


@dataclass
class Forecast:
    today: dt.date
    paydays: List[dt.date]
    horizon_end: dt.date
    spendable_now_cents: int
    buffer_cents: int
    after_bills_cents: int
    safe_to_spend_cents: int
    daily_allowance_cents: int
    days: List[Day]
    periods: List[Period]
    alerts: List[Alert]
    reserved_cents: int = 0   # goal / bucket money set aside inside spendable accounts: counted as not free

    def to_dict(self) -> dict:
        return asdict(self)


# ---------------------------------------------------------------- formatting helpers
def money(c: int) -> str:
    return f"{'-' if c < 0 else ''}${abs(c) / 100:,.2f}"


def when(d: dt.date, today: dt.date) -> str:
    delta = (d - today).days
    if delta == 0:
        return "today"
    if delta == 1:
        return "tomorrow"
    if 0 < delta < 7:
        return f"{d:%A} ({d:%b} {d.day})"
    return f"{d:%b} {d.day}"


def _names(events: List[Event], limit: int = 3) -> str:
    names: List[str] = []
    for e in events:
        if e.label not in names:
            names.append(e.label)
    if len(names) <= limit:
        return ", ".join(names[:-1]) + (" and " if len(names) > 1 else "") + names[-1]
    return ", ".join(names[:limit]) + f" (+{len(names) - limit} more)"


# ---------------------------------------------------------------- engine
def run(today: dt.date, accounts: List[AccountState], events: List[Event],
        daily_allowance_cents: int = 0, horizon_end: Optional[dt.date] = None) -> Forecast:
    """Project day by day from today through the 2nd payday (or horizon_end / 30 days)."""
    events = sorted((e for e in events if e.date >= today), key=lambda e: (e.date, -e.amount_cents))
    by_id = {a.id: a for a in accounts}
    spendable = {a.id for a in accounts if a.role == "spendable"}
    events = [e for e in events if e.account_id in by_id]
    paydays = sorted({e.date for e in events if e.kind == "income" and e.account_id in spendable})

    upcoming = [p for p in paydays if p > today]  # a payday today already counts as "now"
    if horizon_end is None:
        horizon_end = upcoming[1] if len(upcoming) >= 2 else (
            upcoming[0] + dt.timedelta(days=14) if upcoming else today + dt.timedelta(days=30))
    window_end = upcoming[1] if len(upcoming) >= 2 else horizon_end  # exclusive bound for "low point"
    if window_end <= today:
        window_end = today + dt.timedelta(days=1)

    bal = {a.id: a.balance_cents for a in accounts}
    buffer = sum(by_id[i].buffer_cents for i in spendable)
    reserved = sum(by_id[i].bucket_cents for i in spendable)   # earmarked for goals: never free to spend
    hold = buffer + reserved
    days: List[Day] = []
    d = today
    i = 0
    while d <= horizon_end:
        todays = []
        while i < len(events) and events[i].date == d:
            e = events[i]
            bal[e.account_id] += e.amount_cents
            todays.append(e)
            i += 1
        days.append(Day(d, sum(bal[x] for x in spendable), dict(bal), todays))
        d += dt.timedelta(days=1)

    in_window = [x for x in days if x.date < window_end]
    spendable_now = sum(by_id[x].balance_cents for x in spendable)
    after_bills = min(x.total_cents for x in in_window) - hold
    safe = min(x.total_cents - daily_allowance_cents * ((x.date - today).days + 1)
               for x in in_window) - hold

    # periods: today -> payday1 -> payday2
    bounds = [today] + upcoming[:2]
    periods = []
    for a, b in zip(bounds, bounds[1:]):
        seg = [x for x in days if a <= x.date < b]  # a payday belongs to the period it opens
        evs = [e for x in seg for e in x.events]
        periods.append(Period(
            a, b,
            sum(e.amount_cents for e in evs if e.amount_cents > 0 and e.account_id in spendable),
            -sum(e.amount_cents for e in evs if e.amount_cents < 0 and e.account_id in spendable),
            (min(x.total_cents for x in seg) if seg else spendable_now) - hold, evs))

    alerts = _alerts(today, accounts, days, window_end, paydays, hold, daily_allowance_cents,
                     after_bills, safe, periods, spendable, reserved)
    return Forecast(today, paydays, horizon_end, spendable_now, buffer, after_bills, safe,
                    daily_allowance_cents, days, periods, alerts, reserved)


def _reserve_sources(accounts: List[AccountState]) -> List[tuple]:
    """(available_cents, account) for reserve accounts, most available first."""
    out = []
    for a in accounts:
        if a.role == "reserve":
            avail = a.balance_cents - a.bucket_cents - a.buffer_cents
            if avail > 0:
                out.append((avail, a))
    return sorted(out, key=lambda t: -t[0])


def _suggest(amount: int, accounts: List[AccountState]) -> (str, Optional[int]):
    srcs = _reserve_sources(accounts)
    if not srcs:
        return " No reserve account has unallocated money to cover it.", None
    avail, acct = srcs[0]
    if avail >= amount:
        return f" Suggest transferring {money(amount)} from {acct.name}.", acct.id
    return (f" {acct.name} only has {money(avail)} unallocated — transfer that and find "
            f"{money(amount - avail)} elsewhere.", acct.id)


def _next_payday(after: dt.date, paydays: List[dt.date]) -> Optional[dt.date]:
    return next((p for p in paydays if p > after), None)


def _alerts(today, accounts, days, window_end, paydays, buffer, allowance, after_bills, safe,
            periods, spendable, reserved=0) -> List[Alert]:
    alerts: List[Alert] = []
    by_id = {a.id: a for a in accounts}
    if not paydays:
        alerts.append(Alert("setup", "info", "Add a pay schedule so the forecast knows when money arrives."))

    # 1) shortfalls in the spendable total: one alert per dip below buffer
    horizon = [x for x in days if x.date < window_end] or days[:1]
    run_start = None
    for idx, x in enumerate(horizon + [None]):
        below = x is not None and x.total_cents < buffer
        if below and run_start is None:
            run_start = idx
        elif not below and run_start is not None:
            seg = horizon[run_start:idx]
            start = seg[0]
            short = buffer - min(s.total_cents for s in seg)
            outs = [e for e in start.events if e.amount_cents < 0 and e.account_id in spendable]
            payday = _next_payday(start.date, paydays)
            what = f"for {_names(outs)} " if outs else ""
            before = f" before your payday {when(payday, today)}" if payday else ""
            tip, src = _suggest(short, accounts)
            if start.date == today and not outs:
                msg = f"Shortfall: your spendable accounts are {money(short)} below your buffer{' and goal set-asides' if reserved else ''} right now."
            else:
                msg = f"Shortfall: You'll be {money(short)} short {what}{when(start.date, today)}{before}."
            alerts.append(Alert("shortfall", "danger", msg + tip, start.date, short, src))
            run_start = None

    # 2) bills are covered, but normal spending would cause a shortfall
    if after_bills >= 0 > safe:
        alerts.append(Alert(
            "tight", "warn",
            f"Tight: bills are covered, but your usual spending of {money(allowance)}/day would leave "
            f"you {money(-safe)} short before {when(window_end, today)}. Aim for about "
            f"{money(max(0, after_bills) // max(1, (window_end - today).days))}/day.",
            None, -safe))

    # 3) one spendable account dips below its buffer even though the total is fine
    if not any(a.kind == "shortfall" for a in alerts):
        for aid in spendable:
            acct = by_id[aid]
            low = min((x for x in days if x.date < window_end), key=lambda x: x.accounts[aid], default=None)
            if low and low.accounts[aid] < acct.buffer_cents:
                need = acct.buffer_cents - low.accounts[aid]
                others = sorted(((low.accounts[o] - by_id[o].buffer_cents, by_id[o]) for o in spendable if o != aid),
                                key=lambda t: -t[0])
                tip = f" Move {money(need)} from {others[0][1].name}." if others and others[0][0] >= need else ""
                alerts.append(Alert("account_low", "warn",
                                    f"{acct.name} drops to {money(low.accounts[aid])} {when(low.date, today)}.{tip}",
                                    low.date, need, others[0][1].id if tip else None))

    # 4) runway check for the current pay period
    p = periods[0] if periods else None
    if p and not any(a.kind == "shortfall" and a.date and a.date < p.end for a in alerts):
        bills = [e for e in p.events if e.amount_cents < 0 and e.account_id in spendable]
        lead = f"After paying {_names(bills)}, you" if bills else "No bills before payday — you"
        sev = "info" if p.low_cents >= 0 else "danger"
        alerts.append(Alert("runway", sev,
                            f"Runway: {lead}'ll have {money(p.low_cents)} left until payday {when(p.end, today)}.",
                            p.end, p.low_cents))
    return alerts
