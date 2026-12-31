"""File import: CSV (with column mapping) and OFX/QFX. Parsed rows go through the same
matcher as SimpleFIN sync (app.simplefin.sync_account), so re-importing is harmless."""
import csv
import datetime as dt
import hashlib
import io
import re
from dataclasses import asdict, dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Dict, List, Optional, Tuple

DATE_FORMATS = ["%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%d/%m/%Y", "%d/%m/%y", "%Y/%m/%d", "%m-%d-%Y",
                "%d-%m-%Y", "%Y%m%d", "%b %d, %Y", "%d %b %Y", "%m.%d.%Y", "%d.%m.%Y"]


class ImportError_(Exception):
    pass


@dataclass
class Mapping:
    date: Optional[str] = None
    date_format: Optional[str] = None      # None = auto
    amount: Optional[str] = None           # single signed column ...
    debit: Optional[str] = None            # ... or separate debit / credit columns
    credit: Optional[str] = None
    payee: Optional[str] = None
    memo: Optional[str] = None
    account: Optional[str] = None          # exports from other apps: one file, many accounts
    category: Optional[str] = None         # ... and the category you already gave each row
    direction: Optional[str] = None        # a "debit"/"credit" column for unsigned amounts
    flip_sign: bool = False                # card exports often show purchases as positive
    skip_rows: int = 0                     # junk lines before the header


@dataclass
class Row:
    line: int
    date: Optional[dt.date]
    amount_cents: Optional[int]
    payee: str
    memo: Optional[str]
    ext_id: Optional[str] = None
    error: Optional[str] = None
    account: Optional[str] = None
    category: Optional[str] = None


@dataclass
class Parsed:
    format: str                            # csv | ofx
    rows: List[Row]
    columns: List[str] = field(default_factory=list)
    sample: List[List[str]] = field(default_factory=list)
    mapping: Optional[Mapping] = None
    signature: Optional[str] = None        # header fingerprint for saved profiles
    balance_cents: Optional[int] = None    # OFX ledger balance
    balance_date: Optional[dt.date] = None
    account_hint: Optional[str] = None     # OFX ACCTID (last 4)


# ---------------------------------------------------------------- values
def parse_amount(raw: str) -> Optional[int]:
    s = (raw or "").strip()
    if not s:
        return None
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg, s = True, s[1:-1]
    up = s.upper()
    if up.endswith("CR"):
        s = s[:-2]
    elif up.endswith("DR"):
        neg, s = True, s[:-2]
    s = s.replace("$", "").replace(",", "").replace(" ", "").replace(" ", "")
    if s.endswith("-"):
        neg, s = True, s[:-1]
    if s.startswith("+"):
        s = s[1:]
    try:
        v = Decimal(s)
    except InvalidOperation:
        raise ValueError(f"not an amount: {raw!r}")
    cents = int((v * 100).quantize(Decimal("1")))
    return -abs(cents) if neg else cents


def guess_date_format(values: List[str]) -> Optional[str]:
    """Format that parses the most values (a majority), so a junk line doesn't sink the file.
    Order breaks ties: US m/d wins over d/m unless a day > 12 rules it out."""
    vals = [v.strip() for v in values if v and v.strip()][:200]
    if not vals:
        return None
    best, best_n = None, 0
    for fmt in DATE_FORMATS:
        n = 0
        for v in vals:
            try:
                parse_date(v, fmt)
                n += 1
            except ValueError:
                pass
        if n > best_n:
            best, best_n = fmt, n
    return best if best_n > len(vals) / 2 else None


def parse_date(v: str, fmt: str) -> dt.date:
    v = v.strip()
    if fmt.count(" ") == 0 and "%b" not in fmt:
        v = v.split(" ")[0]  # drop a trailing time
    return dt.datetime.strptime(v, fmt).date()


# ---------------------------------------------------------------- CSV
def _find(cols: List[str], *needles: str, avoid: Tuple[str, ...] = ()) -> Optional[str]:
    low = [(c, c.lower()) for c in cols]
    for n in needles:  # exact header names first
        for c, l in low:
            if l.strip() == n:
                return c
    for n in needles:
        for c, l in low:
            if n in l and not any(a in l for a in avoid):
                return c
    return None


def guess_mapping(cols: List[str]) -> Mapping:
    m = Mapping()
    m.date = _find(cols, "posted date", "posting date", "transaction date", "trans. date", "date")
    m.amount = _find(cols, "amount", "amt", avoid=("balance",))
    if not m.amount:
        m.debit = _find(cols, "debit", "withdrawal", "withdraw", "money out", "outflow", "charge")
        m.credit = _find(cols, "credit", "deposit", "money in", "inflow", "payment")
    m.payee = _find(cols, "description", "payee", "merchant", "name", "details", "narrative", "transaction", avoid=("date", "type", "id"))
    if m.payee == m.date:
        m.payee = None
    memo = _find(cols, "memo", "note", "reference", "extended")
    m.memo = memo if memo not in (m.payee, m.date, m.amount) else None
    m.account = _find(cols, "account name", "account", avoid=("number", "type", "#", "mask"))
    m.category = _find(cols, "category", avoid=("group", "parent", "id")) or _find(cols, "category")
    m.direction = _find(cols, "transaction type", "debit/credit", "dr/cr", "type")
    return m


DEBIT_WORDS = ("debit", "withdrawal", "dr", "out", "expense", "payment out")
CREDIT_WORDS = ("credit", "deposit", "cr", "in", "income")


def _sniff(text: str) -> csv.Dialect:
    try:
        return csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
    except csv.Error:
        return csv.excel


def read_csv(text: str, skip_rows: int = 0) -> Tuple[List[str], List[List[str]]]:
    text = text.lstrip("﻿")
    lines = text.splitlines()[skip_rows:]
    body = "\n".join(lines)
    rows = [r for r in csv.reader(io.StringIO(body), _sniff(body)) if any(c.strip() for c in r)]
    if not rows:
        raise ImportError_("The file has no rows.")
    header = [h.strip() for h in rows[0]]
    if not any(re.search(r"[A-Za-z]", h) for h in header):  # headerless export
        header = [f"Column {i + 1}" for i in range(len(rows[0]))]
        return header, rows
    return header, rows[1:]


def auto_skip(text: str) -> int:
    """Banks sometimes put account info above the header; find the first line that looks like one."""
    for i, line in enumerate(text.lstrip("﻿").splitlines()[:15]):
        l = line.lower()
        if "date" in l and any(k in l for k in ("amount", "debit", "credit", "description", "payee")):
            return i
    return 0


def parse_csv(text: str, mapping: Optional[Mapping] = None) -> Parsed:
    skip = mapping.skip_rows if mapping else auto_skip(text)
    cols, data = read_csv(text, skip)
    m = mapping or guess_mapping(cols)
    m.skip_rows = skip
    idx = {c: i for i, c in enumerate(cols)}
    get = lambda r, c: (r[idx[c]] if c in idx and idx[c] < len(r) else "")
    if m.direction and m.direction in idx:
        # only a real debit/credit column counts (a "Type" column might be anything)
        vals = {get(r, m.direction).strip().lower() for r in data[:200]} - {""}
        if not vals or not vals <= set(DEBIT_WORDS + CREDIT_WORDS):
            m.direction = None
    if not m.date or m.date not in idx:
        return Parsed("csv", [], cols, data[:8], m, _signature(cols))
    fmt = m.date_format or guess_date_format([get(r, m.date) for r in data])
    m.date_format = fmt
    rows: List[Row] = []
    seen: Dict[tuple, int] = {}
    for n, r in enumerate(data, start=skip + 2):
        row = Row(n, None, None, get(r, m.payee).strip() if m.payee else "", get(r, m.memo).strip() or None if m.memo else None)
        try:
            if not fmt:
                raise ValueError("couldn't recognize the date format")
            row.date = parse_date(get(r, m.date), fmt)
            if m.amount:
                amt = parse_amount(get(r, m.amount))
            else:
                deb = parse_amount(get(r, m.debit)) if m.debit else None
                cred = parse_amount(get(r, m.credit)) if m.credit else None
                if deb is None and cred is None:
                    amt = None
                else:
                    amt = (abs(cred) if cred else 0) - (abs(deb) if deb else 0)
            if amt is None:
                raise ValueError("no amount")
            if m.direction:
                d = get(r, m.direction).strip().lower()
                if d in DEBIT_WORDS:
                    amt = -abs(amt)
                elif d in CREDIT_WORDS:
                    amt = abs(amt)
            row.amount_cents = -amt if m.flip_sign else amt
            if not row.payee:
                row.payee = row.memo or ""
            if m.account:
                row.account = get(r, m.account).strip() or None
            if m.category:
                row.category = get(r, m.category).strip() or None
        except ValueError as e:
            row.error = str(e)
        if not row.error:
            # stable id: same file content -> same ids; identical rows on one day get an ordinal
            k = (row.date, row.amount_cents, row.payee.lower(), row.account or "")
            seen[k] = seen.get(k, 0) + 1
            acc = f"|{row.account.lower()}" if row.account else ""   # unchanged ids for single-account files
            row.ext_id = "csv:" + hashlib.sha1(f"{k[0]}|{k[1]}|{k[2]}|{seen[k]}{acc}".encode()).hexdigest()[:20]
        rows.append(row)
    return Parsed("csv", rows, cols, data[:8], m, _signature(cols))


def _signature(cols: List[str]) -> str:
    return "|".join(c.strip().lower() for c in cols)


# ---------------------------------------------------------------- OFX / QFX
_TAG = re.compile(r"<(\w+)>([^<\r\n]*)")


def _ofx_date(v: str) -> dt.date:
    return dt.datetime.strptime(v.strip()[:8], "%Y%m%d").date()


def is_ofx(text: str) -> bool:
    head = text.lstrip("﻿")[:2000].upper()
    return "OFXHEADER" in head or "<OFX>" in head or "<?OFX" in head


def parse_ofx(text: str) -> Parsed:
    """Handles both SGML (OFX 1.x, unclosed tags) and XML (OFX 2.x)."""
    up = text.upper()
    rows: List[Row] = []
    for n, block in enumerate(re.findall(r"<STMTTRN>(.*?)</STMTTRN>", text, re.S | re.I), start=1):
        f = {k.upper(): v.strip() for k, v in _TAG.findall(block)}
        row = Row(n, None, None, f.get("NAME") or f.get("PAYEE") or f.get("MEMO") or "", f.get("MEMO") or None)
        try:
            row.date = _ofx_date(f["DTPOSTED"])
            row.amount_cents = parse_amount(f["TRNAMT"])
            fitid = f.get("FITID")
            row.ext_id = "ofx:" + (fitid or hashlib.sha1(f"{row.date}|{row.amount_cents}|{row.payee}".encode()).hexdigest()[:20])
            if row.memo == row.payee:
                row.memo = None
        except (KeyError, ValueError) as e:
            row.error = f"bad transaction: {e}"
        rows.append(row)
    if not rows and "<OFX" not in up:
        raise ImportError_("Not an OFX/QFX file.")
    p = Parsed("ofx", rows)
    bal = re.search(r"<LEDGERBAL>(.*?)(</LEDGERBAL>|<AVAILBAL>|</STMTRS>|</CCSTMTRS>)", text, re.S | re.I)
    if bal:
        f = {k.upper(): v.strip() for k, v in _TAG.findall(bal.group(1))}
        try:
            p.balance_cents = parse_amount(f.get("BALAMT", ""))
            p.balance_date = _ofx_date(f["DTASOF"]) if f.get("DTASOF") else None
        except ValueError:
            pass
    acct = re.search(r"<ACCTID>([^<\r\n]+)", text, re.I)
    if acct:
        p.account_hint = acct.group(1).strip()[-4:]
    return p


def parse(text: str, mapping: Optional[Mapping] = None) -> Parsed:
    if is_ofx(text):
        return parse_ofx(text)
    return parse_csv(text, mapping)


def to_remote(rows: List[Row]) -> List[dict]:
    """Shape rows like SimpleFIN transactions for the shared matcher."""
    out = []
    for r in rows:
        if r.error:
            continue
        ts = int(dt.datetime(r.date.year, r.date.month, r.date.day, 12).timestamp())
        out.append({"id": r.ext_id, "posted": ts, "amount": str(Decimal(r.amount_cents) / 100),
                    "description": r.payee, "memo": r.memo, "pending": False, "category": r.category})
    return out


def mapping_dict(m: Optional[Mapping]) -> Optional[dict]:
    return asdict(m) if m else None


# ---------------------------------------------------------------- multi-account helpers
TRANSFER_CATS = ("transfer", "credit card payment", "card payment", "balance adjustment", "internal transfer")


def is_transfer_category(name: Optional[str]) -> bool:
    n = (name or "").strip().lower()
    return any(w in n for w in TRANSFER_CATS)


LOAN_CATS = ("loan", "mortgage", "finance charge", "auto payment", "student")
CARD_PAYMENT = re.compile(r"thank you|autopay|payment received|online payment|mobile payment|payment - |^payment$", re.I)
_ADDRESS = re.compile(r"\b\d{2,6}\s+\w+.*\b(dr|drive|st|street|ave|avenue|rd|road|ln|lane|ct|court|way|blvd|pl|place|cir|trl)\b", re.I)


def guess_account_type(name: str, amounts: List[int], categories: Optional[List[Optional[str]]] = None,
                       payees: Optional[List[str]] = None) -> str:
    """Name first, then what the rows look like (loan payments, card 'payment - thank you' credits)."""
    n = name.lower()
    cats = [(c or "").lower() for c in (categories or [])]
    payees = payees or []
    has = lambda words: any(w in n for w in words)
    if has(("checking", "chequing")):
        return "checking"
    if has(("saving", "high yield", "hysa", "money market", "emergency", "cd ")):
        return "savings"
    if has(("brokerage", "401k", "401(k)", "ira", "roth", "invest", "hsa", "fidelity", "vanguard",
            "schwab", "robinhood", "403b", "529")):
        return "investment"
    if has(("credit", "card", "visa", "mastercard", "amex", "american express", "discover", "sapphire",
            "freedom", "venture", "quicksilver", "savor", "blue cash", "blue preferred", "gold card",
            "platinum", "rewards card", "citi", "double cash", "custom cash", "bilt", "apple card")):
        return "credit"
    if has(("loan", "mortgage", "auto account", "auto loan", "student", "heloc", "lending", "financ")) or _ADDRESS.search(name):
        return "loan"
    if cats and sum(any(w in c for w in LOAN_CATS) for c in cats) >= len(cats) / 2:
        return "loan"
    # card accounts receive "Payment - Thank You" credits
    credits = [p for p, amt in zip(payees, amounts) if amt > 0]
    if credits and sum(bool(CARD_PAYMENT.search(p)) for p in credits) >= max(2, len(credits) * 0.3):
        return "credit"
    if has(("cash", "wallet")):
        return "cash"
    return "checking"


def ending_digits(name: str) -> Optional[str]:
    """'Visa Rewards - Ending in 1111' -> '1111' (used to spot one card exported under two names)."""
    m_ = re.search(r"ending in\s*([0-9a-z]{3,6})\s*$", name, re.I)
    return m_.group(1).lower() if m_ else None


def split_category(name: str) -> Tuple[Optional[str], str]:
    """'Food: Groceries' / 'Food > Groceries' / 'Food/Groceries' -> ('Food', 'Groceries')."""
    for sep in (":", " > ", "/"):
        if sep in name:
            g, c = name.split(sep, 1)
            if g.strip() and c.strip():
                return g.strip(), c.strip()
    return None, name.strip()
