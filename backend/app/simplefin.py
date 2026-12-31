"""SimpleFIN Bridge client + sync.  Protocol: https://www.simplefin.org/protocol.html

setup token (base64 claim URL) --POST--> access URL (https://user:pass@host/path)
GET {access}/accounts?start-date=&end-date=&pending=1  -> {errors: [...], accounts: [...]}
"""
import base64
import datetime as dt
import logging
import math
from decimal import Decimal
from fractions import Fraction
from difflib import SequenceMatcher
from typing import Callable, Dict, List, Optional, Tuple
from urllib.parse import urlsplit, urlunsplit

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session, object_session, selectinload

from . import models as m, rules, secrets

log = logging.getLogger(__name__)
CHUNK_DAYS = 45          # bridge warns above 45 days per request
OVERLAP_DAYS = 10        # re-read this much on each sync to catch late posts / pending changes
PENDING_MATCH_DAYS = 7   # pending -> posted with a new id: date window
MANUAL_MATCH_DAYS = 4    # bank row adopting your manually-entered row
TIMEOUT = 60

# tests swap this for an httpx.MockTransport
transport_factory: Callable[[], Optional[httpx.BaseTransport]] = lambda: None


class SimplefinError(Exception):
    pass


def _client() -> httpx.Client:
    return httpx.Client(timeout=TIMEOUT, transport=transport_factory(), follow_redirects=False)


# ---------------------------------------------------------------- protocol
def claim(setup_token: str) -> str:
    """Exchange a one-time setup token for a long-lived access URL."""
    try:
        claim_url = base64.b64decode(setup_token.strip(), validate=True).decode()
    except Exception as e:
        raise SimplefinError("That doesn't look like a SimpleFIN setup token.") from e
    if not claim_url.startswith("https://"):
        raise SimplefinError("Setup token must point to an https URL.")
    with _client() as c:
        r = c.post(claim_url, headers={"Content-Length": "0"})
    if r.status_code == 403:
        raise SimplefinError("This setup token was already used or revoked. Create a new one in SimpleFIN Bridge.")
    if r.status_code != 200:
        raise SimplefinError(f"Claiming the token failed (HTTP {r.status_code}).")
    access = r.text.strip()
    if not access.startswith("https://") or "@" not in access:
        raise SimplefinError("SimpleFIN returned an unexpected access URL.")
    return access


def _split_auth(access_url: str) -> Tuple[str, Tuple[str, str]]:
    u = urlsplit(access_url)
    base = urlunsplit((u.scheme, u.hostname + (f":{u.port}" if u.port else ""), u.path.rstrip("/"), "", ""))
    return base, (u.username or "", u.password or "")


def fetch(access_url: str, start: Optional[dt.date] = None, end: Optional[dt.date] = None,
          balances_only: bool = False) -> dict:
    base, auth = _split_auth(access_url)
    params: Dict[str, str] = {"pending": "1"}
    if balances_only:
        params["balances-only"] = "1"
    if start:
        params["start-date"] = str(_ts(start))
    if end:
        params["end-date"] = str(_ts(end + dt.timedelta(days=1)))
    with _client() as c:
        r = c.get(f"{base}/accounts", params=params, auth=auth)
    if r.status_code == 403:
        raise SimplefinError("SimpleFIN denied access. The connection may have been revoked; reconnect with a new setup token.")
    if r.status_code == 402:
        raise SimplefinError("SimpleFIN says payment is required for this account.")
    if r.status_code != 200:
        raise SimplefinError(f"SimpleFIN request failed (HTTP {r.status_code}).")
    return r.json()


def _ts(d: dt.date) -> int:
    return int(dt.datetime(d.year, d.month, d.day).timestamp())


def _cents(s) -> int:
    return int((Decimal(str(s)) * 100).quantize(Decimal("1")))


def _date(ts) -> Optional[dt.date]:
    return dt.date.fromtimestamp(int(ts)) if ts else None


# ---------------------------------------------------------------- remote account registry
def upsert_remote_accounts(s: Session, conn: m.SimplefinConnection, data: dict) -> List[m.SimplefinAccount]:
    existing = {a.remote_id: a for a in s.scalars(
        select(m.SimplefinAccount).where(m.SimplefinAccount.connection_id == conn.id))}
    out = []
    for a in data.get("accounts", []):
        ra = existing.get(a["id"]) or m.SimplefinAccount(connection_id=conn.id, remote_id=a["id"])
        ra.name = a.get("name") or a["id"]
        ra.org_name = (a.get("org") or {}).get("name") or (a.get("org") or {}).get("domain")
        ra.currency = a.get("currency")
        ra.balance_cents = _cents(a["balance"]) if a.get("balance") is not None else None
        ra.available_cents = _cents(a["available-balance"]) if a.get("available-balance") is not None else None
        ra.balance_date = dt.datetime.fromtimestamp(a["balance-date"]) if a.get("balance-date") else None
        s.add(ra)
        out.append(ra)
    s.flush()
    return out


def guess_type(name: str) -> str:
    n = name.lower()
    for words, t in ((("credit", "card", "visa", "mastercard", "amex", "discover"), "credit"),
                     (("saving", "money market", "mmkt"), "savings"),
                     (("loan", "mortgage", "auto"), "loan"),
                     (("brokerage", "invest", "401k", "ira", "hsa"), "investment")):
        if any(w in n for w in words):
            return t
    return "checking"


# ---------------------------------------------------------------- matching helpers
def _similar(a: str, b: str) -> float:
    a, b = (a or "").lower(), (b or "").lower()
    if not a or not b:
        return 0.0
    if a in b or b in a:
        return 1.0
    return SequenceMatcher(None, a, b).ratio()


def _payee(tx: dict) -> str:
    return (tx.get("description") or tx.get("payee") or "").strip()[:200]


class Stats:
    def __init__(self):
        self.added = self.updated = self.matched = self.removed = self.flagged = 0
        self.outcomes: Dict[str, str] = {}  # external id -> new|updated|unchanged|matched|review


SPLIT_ADJUSTED_TAG = "split-adjusted"


def _rescale_splits(t: m.Transaction, new_total: int) -> None:
    """Scale split amounts proportionally to new_total (largest-remainder, sums exactly),
    keep category/memo, and tag the transaction so the user can review it."""
    old = [sp.amount_cents for sp in t.splits]
    old_total = sum(old)
    if old_total == 0:
        new = [new_total] + [0] * (len(old) - 1)
    else:
        exact = [Fraction(a * new_total, old_total) for a in old]
        new = [math.floor(x) for x in exact]
        short = new_total - sum(new)
        order = sorted(range(len(new)), key=lambda i: (new[i] - exact[i], i))  # largest fractional part first
        for i in order[:short]:
            new[i] += 1
    for sp, amt in zip(t.splits, new):
        sp.amount_cents = amt
    if not any(tag.name == SPLIT_ADJUSTED_TAG for tag in t.tags):
        s = object_session(t)
        tag = s.scalar(select(m.Tag).where(m.Tag.name == SPLIT_ADJUSTED_TAG)) if s else None
        if tag is None:
            tag = m.Tag(name=SPLIT_ADJUSTED_TAG)
            if s:
                s.add(tag)
        t.tags.append(tag)


def _apply_remote(t: m.Transaction, tx: dict, posted_date: dt.date, pending: bool) -> bool:
    """Copy bank fields onto a row we own. Keeps your category / payee edits. Returns changed?"""
    amt = _cents(tx["amount"])
    status = "pending" if pending else "posted"
    changed = (t.amount_cents, t.date, t.status) != (amt, posted_date, status)
    if t.amount_cents != amt and len(t.splits) == 1:
        t.splits[0].amount_cents = amt
    elif t.amount_cents != amt and len(t.splits) > 1:
        _rescale_splits(t, amt)
    elif t.amount_cents != amt:  # no splits at all: one uncategorized split
        t.splits = [m.Split(category_id=None, amount_cents=amt)]
    t.amount_cents, t.date, t.status = amt, posted_date, status
    if t.type not in ("transfer", "refund"):
        t.type = "income" if amt > 0 else "expense"
    return changed


def sync_account(s: Session, acct_id: int, remote_txns: List[dict],
                 window: Tuple[dt.date, dt.date], compiled, stats: Stats,
                 source: str = "simplefin", remove_vanished: bool = True,
                 prepare=None) -> None:
    """Merge bank rows into one account. Shared by SimpleFIN sync and file import.
    remote_txns: [{id, posted (unix), transacted_at?, amount (str), description, memo?, pending?}]"""
    load = (selectinload(m.Transaction.splits), selectinload(m.Transaction.tags))
    rows = list(s.scalars(select(m.Transaction).options(*load).where(
        m.Transaction.account_id == acct_id, m.Transaction.superseded_by_id.is_(None),
        m.Transaction.date >= window[0] - dt.timedelta(days=PENDING_MATCH_DAYS))))
    by_ext = {t.external_id: t for t in rows if t.external_id}
    remote_ids = {str(x["id"]) for x in remote_txns}
    seen = set()
    new_rows: List[m.Transaction] = []

    for tx in sorted(remote_txns, key=lambda x: (x.get("posted") or x.get("transacted_at") or 0)):
        ext = str(tx["id"])
        seen.add(ext)
        pending = bool(tx.get("pending")) or not tx.get("posted")
        d = _date(tx.get("posted")) or _date(tx.get("transacted_at")) or dt.date.today()
        amt = _cents(tx["amount"])

        # 1) same bank id: update in place (pending -> posted with the same id lands here)
        t = by_ext.get(ext)
        if t:
            if _apply_remote(t, tx, d, pending):
                stats.updated += 1
                stats.outcomes[ext] = "updated"
            else:
                stats.outcomes[ext] = "unchanged"
            continue

        payee = _payee(tx)
        # 2) a row we imported earlier whose bank id is gone from this response, re-issued under a
        #    new id (pending -> posted at most banks; some banks re-key posted rows too).
        #    If the old id is still reported, both are real and we leave them alone.
        def reissued(r: m.Transaction) -> bool:
            if r.source != source or not r.external_id or r.external_id in remote_ids:
                return False
            if r.status == "pending":
                same_amt = r.amount_cents == amt or (r.amount_cents * amt > 0
                                                     and abs(r.amount_cents - amt) <= abs(r.amount_cents) * 0.25)
                near = abs((r.date - d).days) <= PENDING_MATCH_DAYS
            else:
                same_amt, near = r.amount_cents == amt, abs((r.date - d).days) <= 3
            return same_amt and near and _similar(r.payee, payee) >= 0.6

        cand = [r for r in rows if reissued(r)]
        if cand:
            old = min(cand, key=lambda r: (abs(r.amount_cents - amt), abs((r.date - d).days)))
            by_ext.pop(old.external_id, None)
            old.external_id = ext
            by_ext[ext] = old
            _apply_remote(old, tx, d, pending)
            stats.updated += 1
            stats.outcomes[ext] = "updated"
            continue

        # 3) your manual / scheduled entry for the same thing: exact amount, nearby date -> adopt it
        cand = [r for r in rows if not r.external_id and r.amount_cents == amt and r.type != "transfer"
                and abs((r.date - d).days) <= MANUAL_MATCH_DAYS]
        if len(cand) == 1 or (cand and max(_similar(r.payee, payee) for r in cand) >= 0.6):
            r = max(cand, key=lambda r: (_similar(r.payee, payee), -abs((r.date - d).days)))
            r.external_id, r.source = ext, source
            r.date, r.status = d, ("pending" if pending else "posted")
            if not r.payee:
                r.payee = payee
            by_ext[ext] = r
            stats.matched += 1
            stats.outcomes[ext] = "matched"
            continue

        # 4) brand new
        t = m.Transaction(account_id=acct_id, date=d, amount_cents=amt, payee=payee,
                          memo=(tx.get("memo") or None), type="income" if amt > 0 else "expense",
                          status="pending" if pending else "posted", source=source, external_id=ext,
                          splits=[m.Split(category_id=None, amount_cents=amt)], tags=[])
        # same amount on a manual/other row nearby but not confident enough to merge: flag for review
        maybe = [r for r in rows if r.source != source and r.amount_cents == amt
                 and abs((r.date - d).days) <= MANUAL_MATCH_DAYS + 3 and r.external_id is None]
        if prepare:
            prepare(t, tx)  # e.g. imported category / transfer flag, before rules run
        s.add(t)
        s.flush()
        if maybe:
            t.review_of_id = maybe[0].id
            stats.flagged += 1
            stats.outcomes[ext] = "review"
        by_ext[ext] = t
        rows.append(t)
        new_rows.append(t)
        stats.added += 1
        stats.outcomes.setdefault(ext, "new")

    rules.categorize(s, new_rows, compiled)

    # pending rows the bank no longer reports inside the fetched window vanished (declined / voided)
    for t in rows:
        if (remove_vanished and t.source == source and t.status == "pending" and t.external_id
                and t.external_id not in remote_ids and window[0] <= t.date <= window[1]):
            s.delete(t)
            stats.removed += 1


def reconcile_opening_balance(s: Session, account_id: Optional[int], balance_cents: Optional[int]) -> None:
    """Make our computed posted balance equal a balance the bank reported."""
    from sqlalchemy import func
    acct = s.get(m.Account, account_id) if account_id else None
    if balance_cents is None or acct is None:
        return
    posted = s.scalar(select(func.coalesce(func.sum(m.Transaction.amount_cents), 0)).where(
        m.Transaction.account_id == acct.id, m.Transaction.superseded_by_id.is_(None),
        m.Transaction.status == "posted")) or 0
    acct.opening_balance_cents = balance_cents - posted


def sync_connection(s: Session, conn: m.SimplefinConnection, today: Optional[dt.date] = None) -> m.SyncRun:
    today = today or dt.date.today()
    run = m.SyncRun(connection_id=conn.id, started_at=dt.datetime.now())
    s.add(run)
    s.flush()
    stats, warnings = Stats(), []
    try:
        access = secrets.decrypt(conn.access_url_enc)
        linked = [ra for ra in s.scalars(select(m.SimplefinAccount).where(
            m.SimplefinAccount.connection_id == conn.id)) if ra.account_id and not ra.ignored]
        # balances + account list first (cheap), so new remote accounts show up even if nothing is linked
        upsert_remote_accounts(s, conn, fetch(access, balances_only=True))
        if linked:
            earliest = min((ra.synced_through - dt.timedelta(days=OVERLAP_DAYS)) if ra.synced_through
                           else today - dt.timedelta(days=conn.history_days) for ra in linked)
            remote: Dict[str, List[dict]] = {ra.remote_id: [] for ra in linked}
            start = earliest
            while start <= today:
                end = min(today, start + dt.timedelta(days=CHUNK_DAYS - 1))
                data = fetch(access, start, end)
                warnings += [e for e in data.get("errors", []) if "recommended range" not in e]
                for a in data.get("accounts", []):
                    if a["id"] in remote:
                        remote[a["id"]].extend(a.get("transactions", []))
                start = end + dt.timedelta(days=1)
            compiled = rules.load(s)
            for ra in linked:
                # de-dupe across chunk boundaries
                txs = list({str(t["id"]): t for t in remote[ra.remote_id]}.values())
                acct_start = (ra.synced_through - dt.timedelta(days=OVERLAP_DAYS)) if ra.synced_through \
                    else today - dt.timedelta(days=conn.history_days)
                sync_account(s, ra.account_id, [t for t in txs if (_date(t.get("posted") or t.get("transacted_at")) or today) >= acct_start],
                             (acct_start, today), compiled, stats)
                s.flush()
                reconcile_opening_balance(s, ra.account_id, ra.balance_cents)
                ra.synced_through = today
        run.status = conn.last_status = "warn" if warnings else "ok"
        run.message = conn.last_message = "; ".join(dict.fromkeys(warnings)) or None
    except (SimplefinError, ValueError, httpx.HTTPError) as e:
        s.rollback()
        s.add(run)
        conn = s.merge(conn)
        run.status = conn.last_status = "error"
        run.message = conn.last_message = str(e) or e.__class__.__name__
        log.warning("simplefin sync failed: %s", run.message)
    for k in ("added", "updated", "matched", "removed", "flagged"):
        setattr(run, k, getattr(stats, k))
    run.finished_at = conn.last_sync_at = dt.datetime.now()
    s.commit()
    return run


def sync_due(session_factory) -> None:
    """Scheduler entry point: sync each connection whose interval has elapsed."""
    with session_factory() as s:
        now = dt.datetime.now()
        for conn in s.scalars(select(m.SimplefinConnection)):
            if conn.sync_every_hours <= 0:
                continue
            if not conn.last_sync_at or now - conn.last_sync_at >= dt.timedelta(hours=conn.sync_every_hours):
                sync_connection(s, conn)
