"""Recurring-bill detection: finds regular money-out payees not yet set up as Bills."""
import datetime as dt
import re
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Set, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from . import models as m
from .schedule import Rule, occurrences

LOOKBACK_DAYS = 800  # ~26 months: lets yearly bills reach 3 payments; stale filter drops cancelled ones
MIN_COUNT = 3
FIXED_CV = 0.05      # amounts with coefficient of variation below this are "fixed"
STALE_FACTOR = 1.5   # overdue by more than this many intervals -> likely cancelled
# frequency, (min, max) median-interval range, nominal days
FREQS: List[Tuple[str, int, int, int]] = [
    ("weekly", 6, 8, 7),
    ("biweekly", 12, 16, 14),
    ("monthly", 28, 33, 30),
    ("quarterly", 85, 97, 91),
    ("yearly", 355, 375, 365),
]

_NOISE = [
    re.compile(r"\*\s*\w*\d\w*"),         # card suffix / processor ids: *1234, *AB12CD
    re.compile(r"#\s*\w+"),                # store numbers: #123
    re.compile(r"\b\d{3}-\d{3,4}(-\d{4})?\b"),  # phone fragments
    re.compile(r"\b[a-z]*\d[\w-]*\b"),     # any token containing a digit (ids, store numbers)
]


def normalize_payee(raw: str) -> str:
    s = (raw or "").lower()
    for rx in _NOISE:
        s = rx.sub(" ", s)
    s = re.sub(r"[^a-z0-9.&' ]+", " ", s)
    words = [w.strip(".'") or w for w in s.split()]
    words = [w for w in words if w and w not in (".", "'")]
    return " ".join(words[:4])


@dataclass
class Suggestion:
    key: str
    name: str
    account_id: int
    frequency: str
    day1: Optional[int]
    anchor_date: dt.date
    amount_cents: int
    kind: str
    match_payee: str
    category_id: Optional[int]
    occurrences: int
    last_date: dt.date
    next_date: Optional[dt.date]
    confidence: float
    stale: bool
    samples: List[dict] = field(default_factory=list)


def _classify(median: float) -> Optional[Tuple[str, int, int, int]]:
    for f in FREQS:
        if f[1] <= median <= f[2]:
            return f
    return None


def _match_payee(key: str, payees: Sequence[str]) -> Optional[str]:
    """Longest leading-word prefix of key that is a substring of every raw payee."""
    words = key.split()
    for n in range(len(words), 0, -1):
        cand = " ".join(words[:n])
        if len(cand) >= 3 and all(cand in p.lower() for p in payees):
            return cand
    return None


def analyze(key: str, account_id: int, rows: List[Tuple[dt.date, int, str, Optional[int]]],
            today: dt.date) -> Optional[Suggestion]:
    """rows: (date, positive cents, raw payee, category_id) for one group."""
    rows = sorted(rows)
    if len(rows) < MIN_COUNT:
        return None
    dates = [r[0] for r in rows]
    gaps = [(b - a).days for a, b in zip(dates, dates[1:])]
    med = statistics.median(gaps)
    f = _classify(med)
    if not f:
        return None
    freq, lo, hi, nominal = f
    ok = sum(1 for g in gaps if lo <= g <= hi)
    if ok < max(len(gaps) - 1, -(-2 * len(gaps) // 3)):  # all but one, and at least 2/3
        return None
    payees = [r[2] for r in rows]
    mp = _match_payee(key, payees)
    if not mp:
        return None
    amounts = [r[1] for r in rows]
    mean = statistics.mean(amounts)
    cv = statistics.pstdev(amounts) / mean if mean else 1.0
    kind = "fixed" if cv < FIXED_CV else "variable"
    recent = amounts[-3:]
    amount = amounts[-1] if kind == "fixed" else round(sum(recent) / len(recent))
    last = dates[-1]
    day1 = None
    if freq in ("monthly", "quarterly", "yearly"):
        day1 = int(statistics.median(d.day for d in dates))
    rule = Rule(freq, last, day1, adjust="before")
    nxt = occurrences(rule, last + dt.timedelta(days=1), last + dt.timedelta(days=nominal * 3))
    next_date = nxt[0] if nxt else None
    stale = (today - last).days > STALE_FACTOR * nominal
    cats = Counter(r[3] for r in rows if r[3] is not None)
    regularity = ok / len(gaps)
    conf = (min(1.0, len(rows) / 6) * 0.35 + regularity * 0.4 + max(0.0, 1 - cv * 2) * 0.25)
    return Suggestion(
        key=key, name=" ".join(w[:1].upper() + w[1:] for w in key.split()), account_id=account_id, frequency=freq, day1=day1,
        anchor_date=last, amount_cents=int(amount), kind=kind, match_payee=mp,
        category_id=cats.most_common(1)[0][0] if cats else None, occurrences=len(rows),
        last_date=last, next_date=next_date, confidence=round(conf, 2), stale=stale,
        samples=[{"date": r[0], "amount_cents": r[1], "payee": r[2]} for r in rows[-6:]][::-1],
    )


def _covered(sug: Suggestion, payees: List[str], bills: List[m.Bill]) -> bool:
    for b in bills:
        mp = (b.match_payee or "").strip().lower()
        if mp and any(mp in p.lower() for p in payees):
            return True
        if normalize_payee(b.name) == sug.key or b.name.strip().lower() == sug.name.lower():
            return True
    return False


def detect(s: Session, today: Optional[dt.date] = None, include_stale: bool = False) -> List[Suggestion]:
    today = today or dt.date.today()
    since = today - dt.timedelta(days=LOOKBACK_DAYS)
    txns = s.scalars(select(m.Transaction).options(selectinload(m.Transaction.splits)).where(
        m.Transaction.superseded_by_id.is_(None), m.Transaction.status == "posted",
        m.Transaction.type != "transfer", m.Transaction.amount_cents < 0,
        m.Transaction.date >= since, m.Transaction.date <= today))
    groups: Dict[str, list] = defaultdict(list)
    for t in txns:
        key = normalize_payee(t.payee)
        if not key:
            continue
        cat = max(t.splits, key=lambda x: abs(x.amount_cents)).category_id if t.splits else None
        groups[key].append((t.date, -t.amount_cents, t.payee, cat, t.account_id))
    bills = list(s.scalars(select(m.Bill)))
    dismissed: Set[Tuple[str, int]] = {(d.key, d.account_id) for d in s.scalars(select(m.BillDismissal))}
    # discretionary spending (groceries, gas, dining...) is covered by the daily allowance in the
    # forecast; suggesting it as a bill would count it twice
    discretionary = set(s.scalars(select(m.Category.id).where(m.Category.is_discretionary.is_(True))))
    out = []
    for key, rows in groups.items():
        account_id = Counter(r[4] for r in rows).most_common(1)[0][0]
        if (key, account_id) in dismissed:
            continue
        mine = [r[:4] for r in rows if r[4] == account_id]
        sug = analyze(key, account_id, mine, today)
        if not sug or (sug.stale and not include_stale):
            continue
        if sug.category_id in discretionary:
            continue
        if _covered(sug, [r[2] for r in mine], bills):
            continue
        out.append(sug)
    out.sort(key=lambda x: (-x.confidence, x.name))
    return out
