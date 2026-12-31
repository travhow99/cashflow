import datetime as dt
from typing import List, Literal, Optional, Dict

from pydantic import BaseModel, ConfigDict, Field, model_validator

AccountType = Literal["checking", "savings", "credit", "cash", "loan", "investment"]
AccountRole = Literal["spendable", "reserve", "none"]
TxnType = Literal["income", "expense", "transfer", "refund"]
TxnStatus = Literal["pending", "posted", "scheduled"]


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---- accounts
class AccountIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    type: AccountType
    role: AccountRole = "spendable"
    institution: Optional[str] = None
    opening_balance_cents: int = 0
    opening_date: Optional[dt.date] = None
    min_buffer_cents: int = Field(0, ge=0)
    statement_close_day: Optional[int] = Field(None, ge=1, le=31)
    payment_due_day: Optional[int] = Field(None, ge=1, le=31)
    pay_from_account_id: Optional[int] = None
    is_archived: bool = False
    owner: Optional[Literal["p1", "p2"]] = None   # None = shared


class AccountOut(ORM, AccountIn):
    id: int
    balance_cents: int = 0          # posted + pending
    posted_balance_cents: int = 0


# ---- categories / tags
class CategoryIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    group: Optional[str] = None
    kind: Literal["expense", "income"] = "expense"
    is_discretionary: bool = False


class CategoryOut(ORM, CategoryIn):
    id: int


class TagOut(ORM):
    id: int
    name: str


# ---- transactions
class SplitIn(BaseModel):
    category_id: Optional[int] = None
    amount_cents: int
    memo: Optional[str] = None


class SplitOut(ORM, SplitIn):
    id: int


class TransactionIn(BaseModel):
    account_id: int
    date: dt.date
    amount_cents: int
    payee: str = ""
    memo: Optional[str] = None
    type: Optional[TxnType] = None  # inferred from sign if omitted
    status: TxnStatus = "posted"
    category_id: Optional[int] = None  # shortcut for a single split
    splits: Optional[List[SplitIn]] = None
    tags: List[str] = []

    @model_validator(mode="after")
    def _check(self):
        if self.splits:
            if self.category_id is not None:
                raise ValueError("give category_id or splits, not both")
            if sum(s.amount_cents for s in self.splits) != self.amount_cents:
                raise ValueError("splits must sum to amount_cents")
        if self.type == "transfer":
            raise ValueError("use /api/transfers to create transfers")
        return self


class TransactionOut(ORM):
    id: int
    account_id: int
    date: dt.date
    amount_cents: int
    payee: str
    memo: Optional[str]
    type: str
    status: str
    transfer_group_id: Optional[str]
    source: str
    review_of_id: Optional[int] = None
    splits: List[SplitOut]
    tags: List[TagOut]


class TransferIn(BaseModel):
    from_account_id: int
    to_account_id: int
    amount_cents: int = Field(gt=0)
    date: dt.date
    memo: Optional[str] = None
    status: TxnStatus = "posted"

    @model_validator(mode="after")
    def _check(self):
        if self.from_account_id == self.to_account_id:
            raise ValueError("from and to accounts must differ")
        return self


class TransactionPage(BaseModel):
    items: List[TransactionOut]
    total: int


# ---- schedules
Frequency = Literal["once", "weekly", "biweekly", "semimonthly", "monthly", "quarterly", "yearly", "custom_days"]


class RecurrenceIn(BaseModel):
    frequency: Frequency
    anchor_date: dt.date
    day1: Optional[int] = Field(None, ge=1, le=31)
    day2: Optional[int] = Field(None, ge=1, le=31)
    interval_days: Optional[int] = Field(None, ge=1, le=366)
    adjust: Literal["before", "after", "none"] = "before"
    end_date: Optional[dt.date] = None
    match_payee: Optional[str] = None
    active: bool = True

    @model_validator(mode="after")
    def _rec(self):
        if self.frequency == "custom_days" and not self.interval_days:
            raise ValueError("custom_days needs interval_days")
        return self


class IncomeIn(RecurrenceIn):
    name: str = Field(min_length=1, max_length=120)
    owner: Optional[str] = None
    account_id: int
    amount_cents: int = Field(gt=0)
    estimate: Literal["fixed", "conservative", "average"] = "fixed"
    category_id: Optional[int] = None


class IncomeOut(ORM, IncomeIn):
    id: int
    next_dates: List[dt.date] = []
    estimate_cents: int = 0


class BillIn(RecurrenceIn):
    name: str = Field(min_length=1, max_length=120)
    account_id: int
    amount_cents: int = Field(gt=0)
    kind: Literal["fixed", "variable"] = "fixed"
    category_id: Optional[int] = None


class BillOut(ORM, BillIn):
    id: int
    next_dates: List[dt.date] = []
    estimate_cents: int = 0


class BillSuggestionAccept(BillIn):
    key: Optional[str] = None


class BillDismissIn(BaseModel):
    key: str = Field(min_length=1, max_length=120)
    account_id: int


class BillSampleOut(BaseModel):
    date: dt.date
    amount_cents: int
    payee: str


class BillSuggestionOut(BaseModel):
    key: str
    name: str
    account_id: int
    frequency: str
    day1: Optional[int] = None
    anchor_date: dt.date
    amount_cents: int
    kind: str
    match_payee: str
    category_id: Optional[int] = None
    occurrences: int
    last_date: dt.date
    next_date: Optional[dt.date] = None
    confidence: float
    stale: bool
    samples: List[BillSampleOut] = []


class BucketIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    account_id: int
    allocated_cents: int = Field(0, ge=0)
    target_cents: Optional[int] = Field(None, ge=0)


class BucketOut(ORM, BucketIn):
    id: int


# ---- rules
class RuleSplit(BaseModel):
    category_id: int
    percent: int = Field(ge=1, le=99)


class RuleIn(BaseModel):
    priority: int = 100
    active: bool = True
    match_type: Literal["contains", "exact", "regex"] = "contains"
    pattern: str = Field(min_length=1, max_length=200)
    account_id: Optional[int] = None
    direction: Literal["any", "in", "out"] = "any"
    min_cents: Optional[int] = Field(None, ge=0)
    max_cents: Optional[int] = Field(None, ge=0)
    category_id: Optional[int] = None
    set_type: Optional[Literal["income", "expense", "transfer", "refund"]] = None
    rename_payee: Optional[str] = None
    add_tag: Optional[str] = None
    splits: Optional[List[RuleSplit]] = None  # auto-split by percent; category_id mirrors the first row

    @model_validator(mode="after")
    def _has_action(self):
        if self.splits is not None:
            if not 2 <= len(self.splits) <= 5:
                raise ValueError("a split rule needs 2-5 categories")
            if sum(x.percent for x in self.splits) != 100:
                raise ValueError("split percents must add up to 100")
            self.category_id = self.splits[0].category_id
        if not (self.category_id or self.set_type or self.rename_payee or self.add_tag):
            raise ValueError("a rule needs at least one action")
        return self


class RuleOut(ORM, RuleIn):
    id: int
    hits: int = 0


class RulePreview(BaseModel):
    matching: int          # existing transactions this rule would match
    would_change: int      # ...that are uncategorized and this rule would win
    sample: List[TransactionOut]


# ---- simplefin
class ConnectIn(BaseModel):
    setup_token: str = Field(min_length=10)
    label: Optional[str] = None
    history_days: int = Field(365, ge=30, le=3650)


class ConnectionPatch(BaseModel):
    label: Optional[str] = None
    sync_every_hours: Optional[int] = Field(None, ge=0, le=168)  # 0 = manual only


class RemoteAccountOut(ORM):
    id: int
    remote_id: str
    name: str
    org_name: Optional[str]
    currency: Optional[str]
    balance_cents: Optional[int]
    available_cents: Optional[int]
    balance_date: Optional[dt.datetime]
    account_id: Optional[int]
    ignored: bool
    synced_through: Optional[dt.date]
    suggested_type: str = "checking"


class SyncRunOut(ORM):
    id: int
    started_at: dt.datetime
    finished_at: Optional[dt.datetime]
    status: str
    added: int
    updated: int
    matched: int
    removed: int
    flagged: int
    message: Optional[str]


class ConnectionOut(ORM):
    id: int
    label: str
    sync_every_hours: int
    history_days: int
    last_sync_at: Optional[dt.datetime]
    last_status: Optional[str]
    last_message: Optional[str]
    accounts: List[RemoteAccountOut] = []
    runs: List[SyncRunOut] = []


class LinkIn(BaseModel):
    """Link to an existing account, create a new one, or ignore."""
    action: Literal["link", "create", "ignore", "unlink"]
    account_id: Optional[int] = None
    name: Optional[str] = None
    type: Optional[Literal["checking", "savings", "credit", "cash", "loan", "investment"]] = None
    role: Optional[Literal["spendable", "reserve", "none"]] = None


class ResolveIn(BaseModel):
    action: Literal["merge", "keep"]  # merge: they're the same, keep the bank row; keep: both are real


# ---- file import
class MappingIn(BaseModel):
    date: Optional[str] = None
    date_format: Optional[str] = None
    amount: Optional[str] = None
    debit: Optional[str] = None
    credit: Optional[str] = None
    payee: Optional[str] = None
    memo: Optional[str] = None
    account: Optional[str] = None
    category: Optional[str] = None
    direction: Optional[str] = None
    flip_sign: bool = False
    skip_rows: int = Field(0, ge=0, le=50)


class AccountChoice(BaseModel):
    """What to do with one account name found in a multi-account file."""
    account_id: Optional[int] = None                 # existing account; None = create new
    type: Optional[Literal["checking", "savings", "credit", "cash", "loan", "investment"]] = None
    skip: bool = False
    merge_into: Optional[str] = None                 # another account name in the same file ("" = don't merge)


class ImportIn(BaseModel):
    content: str = Field(max_length=20_000_000)
    filename: Optional[str] = None
    account_id: Optional[int] = None
    mapping: Optional[MappingIn] = None
    accounts: Optional[Dict[str, AccountChoice]] = None   # multi-account files: name -> choice
    use_categories: bool = True                           # apply the file's categories (creating missing ones)


class ImportCommitIn(ImportIn):
    account_id: Optional[int] = None    # required unless the file has an account column
    save_profile: Optional[str] = None   # name to save this CSV mapping under
    set_balance: bool = False            # OFX: set account balance from the file's ledger balance
