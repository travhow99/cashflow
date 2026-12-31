"""Net worth over time.

Value of an account on day d = opening(d) + posted/pending transactions through d, where
opening(d) is the opening balance recorded by the latest snapshot on/before d (the earliest
snapshot's before tracking began; the live value for today). A daily job records snapshots, so
value changes that have no transactions (investment growth, a balance you update by hand,
bank-balance reconciliation) land on the day they happened, while back-dated imports still
show up in history. Before its first known transaction an account holds its opening balance
(standard ledger assumption); it only counts as 0 before an opening date you set on the account.
Liabilities are credit cards and loans (their balances are negative in this app).
"""
import datetime as dt
from bisect import bisect_right
from collections import defaultdict
from typing import Dict, List, Optional

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import ledger, models as m

LIABILITY_TYPES = ("credit", "loan")
LIVE = (m.Transaction.superseded_by_id.is_(None), m.Transaction.status.in_(("posted", "pending")))


def record_snapshots(s: Session, today: Optional[dt.date] = None) -> int:
    """Upsert today's balance for every open account (keeps manual snapshots)."""
    today = today or dt.date.today()
    bals = ledger.account_balances(s)
    n = 0
    for a in s.scalars(select(m.Account).where(m.Account.is_archived.is_(False))):
        bal = bals.get(a.id, {}).get("balance_cents", a.opening_balance_cents)
        snap = s.scalar(select(m.BalanceSnapshot).where(m.BalanceSnapshot.account_id == a.id,
                                                        m.BalanceSnapshot.date == today))
        if snap and snap.source == "manual":
            continue
        if snap:
            snap.balance_cents, snap.opening_cents = bal, a.opening_balance_cents
        else:
            s.add(m.BalanceSnapshot(account_id=a.id, date=today, balance_cents=bal,
                                    opening_cents=a.opening_balance_cents, source="auto"))
        n += 1
    s.commit()
    return n


def set_balance(s: Session, account_id: int, balance_cents: int, on: Optional[dt.date] = None) -> None:
    """'This account was worth X on <date>' (default today). Pins it with a manual snapshot;
    for today it also moves the live opening balance so the ledger agrees."""
    today = dt.date.today()
    on = min(on or today, today)
    acct = s.get(m.Account, account_id)
    through = s.scalar(select(func.coalesce(func.sum(m.Transaction.amount_cents), 0)).where(
        *LIVE, m.Transaction.account_id == account_id, m.Transaction.date <= on)) or 0
    opening = balance_cents - through
    if on == today:
        everything = s.scalar(select(func.coalesce(func.sum(m.Transaction.amount_cents), 0)).where(
            *LIVE, m.Transaction.account_id == account_id)) or 0
        acct.opening_balance_cents = balance_cents - everything
        opening = acct.opening_balance_cents
    snap = s.scalar(select(m.BalanceSnapshot).where(m.BalanceSnapshot.account_id == account_id,
                                                    m.BalanceSnapshot.date == on))
    if snap:
        snap.balance_cents, snap.opening_cents, snap.source = balance_cents, opening, "manual"
    else:
        s.add(m.BalanceSnapshot(account_id=account_id, date=on, balance_cents=balance_cents,
                                opening_cents=opening, source="manual"))
    s.commit()


def _dates(start: dt.date, end: dt.date, interval: str) -> List[dt.date]:
    out, d = [], start
    step = {"day": 1, "week": 7}.get(interval)
    while d <= end:
        out.append(d)
        if step:
            d += dt.timedelta(days=step)
        else:  # first of each following month
            y, mo = divmod(d.year * 12 + d.month, 12)
            d = dt.date(y, mo + 1, 1)
    if out[-1] != end:
        out.append(end)
    return out


def history(s: Session, start: dt.date, end: dt.date, interval: str = "week",
            include_archived: bool = True) -> dict:
    q = select(m.Account)
    if not include_archived:
        q = q.where(m.Account.is_archived.is_(False))
    accounts = list(s.scalars(q))
    ids = [a.id for a in accounts]
    # per-account sorted (date, amount) transactions and snapshots
    tx: Dict[int, List[tuple]] = defaultdict(list)
    for aid, d, amt in s.execute(select(m.Transaction.account_id, m.Transaction.date, m.Transaction.amount_cents)
                                 .where(*LIVE, m.Transaction.account_id.in_(ids))
                                 .order_by(m.Transaction.date)):
        tx[aid].append((d, amt))
    snaps: Dict[int, List[tuple]] = defaultdict(list)
    for sn in s.scalars(select(m.BalanceSnapshot).where(m.BalanceSnapshot.account_id.in_(ids))
                        .order_by(m.BalanceSnapshot.date)):
        snaps[sn.account_id].append((sn.date, sn.opening_cents))

    # prefix sums for fast "sum of txns through d"
    prefix: Dict[int, tuple] = {}
    for aid in ids:
        dates, sums, run = [], [], 0
        for d, amt in tx[aid]:
            run += amt
            dates.append(d)
            sums.append(run)
        prefix[aid] = (dates, sums)

    def through(aid: int, d: dt.date) -> int:
        dates, sums = prefix[aid]
        i = bisect_right(dates, d)
        return sums[i - 1] if i else 0

    def starts(a: m.Account) -> dt.date:
        cands = [x for x in (a.opening_date, tx[a.id][0][0] if tx[a.id] else None,
                             snaps[a.id][0][0] if snaps[a.id] else None) if x]
        return min(cands) if cands else (a.created_at.date() if a.created_at else dt.date.today())

    first = {a.id: starts(a) for a in accounts}

    today = dt.date.today()

    def value(a: m.Account, d: dt.date) -> int:
        if a.opening_date and d < a.opening_date:
            return 0
        sn = snaps[a.id]
        if d >= today or not sn:
            opening = a.opening_balance_cents
        else:
            i = bisect_right([x[0] for x in sn], d)
            opening = sn[i - 1][1] if i else sn[0][1]
        return opening + through(a.id, d)

    points = []
    for d in _dates(start, end, interval):
        assets = liabilities = 0
        by = {}
        for a in accounts:
            v = value(a, d)
            by[a.id] = v
            if a.type in LIABILITY_TYPES:
                liabilities += -v  # owed, as a positive number
            else:
                assets += v
        points.append({"date": d, "assets_cents": assets, "liabilities_cents": liabilities,
                       "net_cents": assets - liabilities, "accounts": by})
    return {
        "start": start, "end": end, "interval": interval, "points": points,
        "accounts": [{"id": a.id, "name": a.name, "type": a.type, "is_archived": a.is_archived,
                      "liability": a.type in LIABILITY_TYPES} for a in accounts],
    }
