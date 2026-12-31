"""Ledger schema. All money is integer cents, signed: negative = money out."""
import datetime as dt
from typing import List, Optional

from sqlalchemy import (
    Boolean, Date, DateTime, Float, ForeignKey, Integer, String, Table, Column, Text, UniqueConstraint, func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base

ACCOUNT_TYPES = ("checking", "savings", "credit", "cash", "loan", "investment")
ACCOUNT_ROLES = ("spendable", "reserve", "none")
TXN_TYPES = ("income", "expense", "transfer", "refund")
TXN_STATUSES = ("pending", "posted", "scheduled")
CATEGORY_KINDS = ("expense", "income")


class Account(Base):
    __tablename__ = "accounts"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    type: Mapped[str] = mapped_column(String(20))
    # spendable: counts toward safe-to-spend; reserve: can cover shortfalls (minus buckets)
    role: Mapped[str] = mapped_column(String(20), default="spendable")
    institution: Mapped[Optional[str]] = mapped_column(String(120))
    opening_balance_cents: Mapped[int] = mapped_column(Integer, default=0)
    opening_date: Mapped[Optional[dt.date]] = mapped_column(Date)
    min_buffer_cents: Mapped[int] = mapped_column(Integer, default=0)
    # credit cards: forecaster places statement balance on due day
    statement_close_day: Mapped[Optional[int]] = mapped_column(Integer)
    payment_due_day: Mapped[Optional[int]] = mapped_column(Integer)
    pay_from_account_id: Mapped[Optional[int]] = mapped_column(ForeignKey("accounts.id"))
    is_archived: Mapped[bool] = mapped_column(Boolean, default=False)
    owner: Mapped[Optional[str]] = mapped_column(String(4))  # p1 | p2 | None = shared (full detail for both)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now())


class Category(Base):
    __tablename__ = "categories"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(80), unique=True)
    group: Mapped[Optional[str]] = mapped_column(String(80))
    kind: Mapped[str] = mapped_column(String(10), default="expense")
    # discretionary categories feed the daily-spend allowance in safe-to-spend
    is_discretionary: Mapped[bool] = mapped_column(Boolean, default=False)


transaction_tags = Table(
    "transaction_tags",
    Base.metadata,
    Column("transaction_id", ForeignKey("transactions.id", ondelete="CASCADE"), primary_key=True),
    Column("tag_id", ForeignKey("tags.id", ondelete="CASCADE"), primary_key=True),
)


class Tag(Base):
    __tablename__ = "tags"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(60), unique=True)


class Transaction(Base):
    __tablename__ = "transactions"
    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"), index=True)
    date: Mapped[dt.date] = mapped_column(Date, index=True)
    amount_cents: Mapped[int] = mapped_column(Integer)
    payee: Mapped[str] = mapped_column(String(200), default="")
    memo: Mapped[Optional[str]] = mapped_column(Text)
    type: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(10), default="posted")
    transfer_group_id: Mapped[Optional[str]] = mapped_column(String(36), index=True)
    source: Mapped[str] = mapped_column(String(20), default="manual")  # manual|simplefin|csv|ofx
    external_id: Mapped[Optional[str]] = mapped_column(String(200), index=True)
    import_hash: Mapped[Optional[str]] = mapped_column(String(64), index=True)
    superseded_by_id: Mapped[Optional[int]] = mapped_column(ForeignKey("transactions.id"))
    # set by import when this row might duplicate another; cleared when you resolve it
    review_of_id: Mapped[Optional[int]] = mapped_column(ForeignKey("transactions.id", ondelete="SET NULL"))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now())

    account: Mapped[Account] = relationship()
    splits: Mapped[List["Split"]] = relationship(
        back_populates="transaction", cascade="all, delete-orphan", order_by="Split.id"
    )
    tags: Mapped[List[Tag]] = relationship(secondary=transaction_tags)


class Split(Base):
    __tablename__ = "splits"
    id: Mapped[int] = mapped_column(primary_key=True)
    transaction_id: Mapped[int] = mapped_column(
        ForeignKey("transactions.id", ondelete="CASCADE"), index=True
    )
    category_id: Mapped[Optional[int]] = mapped_column(ForeignKey("categories.id"), index=True)
    amount_cents: Mapped[int] = mapped_column(Integer)
    memo: Mapped[Optional[str]] = mapped_column(String(200))

    transaction: Mapped[Transaction] = relationship(back_populates="splits")
    category: Mapped[Optional[Category]] = relationship()


FREQUENCIES = ("once", "weekly", "biweekly", "semimonthly", "monthly", "quarterly", "yearly", "custom_days")


class _Recurrence:
    """Shared schedule fields. See app/schedule.py for how dates are generated."""
    frequency: Mapped[str] = mapped_column(String(20))
    anchor_date: Mapped[dt.date] = mapped_column(Date)       # a known occurrence date
    day1: Mapped[Optional[int]] = mapped_column(Integer)      # day of month (monthly/semimonthly)
    day2: Mapped[Optional[int]] = mapped_column(Integer)      # second day (semimonthly)
    interval_days: Mapped[Optional[int]] = mapped_column(Integer)  # custom_days
    adjust: Mapped[str] = mapped_column(String(10), default="before")  # before|after|none
    end_date: Mapped[Optional[dt.date]] = mapped_column(Date)
    # case-insensitive substring of payee used to read history and detect "already paid"
    match_payee: Mapped[Optional[str]] = mapped_column(String(120))
    active: Mapped[bool] = mapped_column(Boolean, default=True)


class IncomeSchedule(_Recurrence, Base):
    __tablename__ = "income_schedules"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    owner: Mapped[Optional[str]] = mapped_column(String(60))
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    amount_cents: Mapped[int] = mapped_column(Integer)  # expected net, positive
    estimate: Mapped[str] = mapped_column(String(15), default="fixed")  # fixed|conservative|average
    category_id: Mapped[Optional[int]] = mapped_column(ForeignKey("categories.id"))


class Bill(_Recurrence, Base):
    __tablename__ = "bills"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))  # paid from
    amount_cents: Mapped[int] = mapped_column(Integer)  # positive; fallback for variable
    kind: Mapped[str] = mapped_column(String(10), default="fixed")  # fixed|variable
    category_id: Mapped[Optional[int]] = mapped_column(ForeignKey("categories.id"))


class Bucket(Base):
    """Earmarked money inside a real account; never offered to cover shortfalls."""
    __tablename__ = "buckets"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))
    allocated_cents: Mapped[int] = mapped_column(Integer, default=0)
    target_cents: Mapped[Optional[int]] = mapped_column(Integer)


class Rule(Base):
    """Deterministic categorization. Lowest priority number that matches wins."""
    __tablename__ = "rules"
    id: Mapped[int] = mapped_column(primary_key=True)
    priority: Mapped[int] = mapped_column(Integer, default=100)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    # conditions (all given ones must match)
    match_type: Mapped[str] = mapped_column(String(10), default="contains")  # contains|exact|regex
    pattern: Mapped[str] = mapped_column(String(200))
    account_id: Mapped[Optional[int]] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"))
    direction: Mapped[str] = mapped_column(String(5), default="any")  # any|in|out
    min_cents: Mapped[Optional[int]] = mapped_column(Integer)  # absolute amount
    max_cents: Mapped[Optional[int]] = mapped_column(Integer)
    # actions
    category_id: Mapped[Optional[int]] = mapped_column(ForeignKey("categories.id", ondelete="CASCADE"))
    set_type: Mapped[Optional[str]] = mapped_column(String(10))  # e.g. mark card payments as transfer
    rename_payee: Mapped[Optional[str]] = mapped_column(String(200))
    add_tag: Mapped[Optional[str]] = mapped_column(String(60))
    split_json: Mapped[Optional[str]] = mapped_column(Text)  # JSON [{category_id, percent}], NULL = single category
    hits: Mapped[int] = mapped_column(Integer, default=0)

    @property
    def splits(self):
        import json
        return json.loads(self.split_json) if self.split_json else None


class SimplefinConnection(Base):
    __tablename__ = "simplefin_connections"
    id: Mapped[int] = mapped_column(primary_key=True)
    label: Mapped[str] = mapped_column(String(120), default="SimpleFIN")
    access_url_enc: Mapped[str] = mapped_column(Text)  # Fernet-encrypted, see app/secrets.py
    sync_every_hours: Mapped[int] = mapped_column(Integer, default=4)
    history_days: Mapped[int] = mapped_column(Integer, default=365)  # first sync backfill
    last_sync_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime)
    last_status: Mapped[Optional[str]] = mapped_column(String(10))  # ok|warn|error
    last_message: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now())


class SimplefinAccount(Base):
    """An account the bridge reports, and which local account (if any) it feeds."""
    __tablename__ = "simplefin_accounts"
    id: Mapped[int] = mapped_column(primary_key=True)
    connection_id: Mapped[int] = mapped_column(ForeignKey("simplefin_connections.id", ondelete="CASCADE"), index=True)
    remote_id: Mapped[str] = mapped_column(String(200))
    name: Mapped[str] = mapped_column(String(200))
    org_name: Mapped[Optional[str]] = mapped_column(String(200))
    currency: Mapped[Optional[str]] = mapped_column(String(10))
    balance_cents: Mapped[Optional[int]] = mapped_column(Integer)
    available_cents: Mapped[Optional[int]] = mapped_column(Integer)
    balance_date: Mapped[Optional[dt.datetime]] = mapped_column(DateTime)
    account_id: Mapped[Optional[int]] = mapped_column(ForeignKey("accounts.id", ondelete="SET NULL"), unique=True)
    ignored: Mapped[bool] = mapped_column(Boolean, default=False)
    synced_through: Mapped[Optional[dt.date]] = mapped_column(Date)


class SyncRun(Base):
    __tablename__ = "sync_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    connection_id: Mapped[int] = mapped_column(ForeignKey("simplefin_connections.id", ondelete="CASCADE"), index=True)
    started_at: Mapped[dt.datetime] = mapped_column(DateTime)
    finished_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime)
    status: Mapped[str] = mapped_column(String(10), default="running")
    added: Mapped[int] = mapped_column(Integer, default=0)
    updated: Mapped[int] = mapped_column(Integer, default=0)
    matched: Mapped[int] = mapped_column(Integer, default=0)   # joined to manual/pending rows
    removed: Mapped[int] = mapped_column(Integer, default=0)   # vanished pending rows
    flagged: Mapped[int] = mapped_column(Integer, default=0)   # possible duplicates for review
    message: Mapped[Optional[str]] = mapped_column(Text)


class BillDismissal(Base):
    """A detected recurring-bill suggestion the user chose to hide (see app/detect.py)."""
    __tablename__ = "bill_dismissals"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(120))
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE", name="fk_bill_dismissals_account_id"))
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, server_default=func.now())


class ImportProfile(Base):
    """Saved CSV column mapping, matched to files by their header row."""
    __tablename__ = "import_profiles"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    signature: Mapped[str] = mapped_column(Text, index=True)
    account_id: Mapped[Optional[int]] = mapped_column(ForeignKey("accounts.id", ondelete="SET NULL", name="fk_import_profiles_account"))
    mapping_json: Mapped[str] = mapped_column(Text)
    last_used_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime)


class Budget(Base):
    """Planned spending (or expected income) per category, per month. Prorated for other ranges."""
    __tablename__ = "budgets"
    id: Mapped[int] = mapped_column(primary_key=True)
    category_id: Mapped[int] = mapped_column(ForeignKey("categories.id", ondelete="CASCADE", name="fk_budgets_category"), unique=True)
    monthly_cents: Mapped[int] = mapped_column(Integer)  # positive
    # rollover: what was left (or overspent) in earlier months of the year carries into this month.
    # rollover_from = first day of the month it was switched on; carrying never reaches back before it or before Jan 1.
    rollover: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    rollover_from: Mapped[Optional[dt.date]] = mapped_column(Date)


class BalanceSnapshot(Base):
    """What the account's opening balance was on a date (plus the balance, for reference).
    History = opening-as-of-that-day + transactions through the day, so back-dated imports
    still show up, while value changes without transactions (investments, manual updates)
    are pinned to the day they happened."""
    __tablename__ = "balance_snapshots"
    __table_args__ = (UniqueConstraint("account_id", "date", name="uq_snapshot_account_date"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE", name="fk_snapshots_account"), index=True)
    date: Mapped[dt.date] = mapped_column(Date)
    balance_cents: Mapped[int] = mapped_column(Integer)
    opening_cents: Mapped[int] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(10), default="auto")  # auto|manual


class AppSetting(Base):
    """Small key/value store for preferences set in the UI (AI provider, privacy...)."""
    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(String(60), primary_key=True)
    value: Mapped[str] = mapped_column(Text)


class AiSuggestion(Base):
    """A category the AI proposes for one transaction; nothing changes until you accept it."""
    __tablename__ = "ai_suggestions"
    id: Mapped[int] = mapped_column(primary_key=True)
    transaction_id: Mapped[int] = mapped_column(
        ForeignKey("transactions.id", ondelete="CASCADE", name="fk_ai_sugg_txn"), index=True)
    category_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("categories.id", ondelete="CASCADE", name="fk_ai_sugg_category"))
    confidence: Mapped[float] = mapped_column(default=0.0)
    reason: Mapped[str] = mapped_column(String(300), default="")
    status: Mapped[str] = mapped_column(String(10), default="pending")  # pending|accepted|corrected|rejected
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=dt.datetime.utcnow)


class AiReport(Base):
    """A saved financial review: the numbers we computed + what the AI wrote about them."""
    __tablename__ = "ai_reports"
    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=dt.datetime.utcnow)
    provider: Mapped[str] = mapped_column(String(40))
    stats_json: Mapped[str] = mapped_column(Text)
    narrative: Mapped[str] = mapped_column(Text)
    viewer: Mapped[Optional[str]] = mapped_column(String(4))  # who asked for it: reports contain that person's view only


class ChatConversation(Base):
    """A saved chat. `device_id` is a random id in a cookie, so each phone/browser sees only its own chats."""
    __tablename__ = "chat_conversations"
    id: Mapped[int] = mapped_column(primary_key=True)
    device_id: Mapped[str] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(String(120))
    session_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)  # Claude Code session to --resume
    context_tokens: Mapped[int] = mapped_column(Integer, default=0)  # prompt size of the last turn: how "long" the chat is
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=dt.datetime.utcnow)
    updated_at: Mapped[dt.datetime] = mapped_column(DateTime, default=dt.datetime.utcnow)


class ChatMessage(Base):
    __tablename__ = "chat_messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("chat_conversations.id"), index=True)
    role: Mapped[str] = mapped_column(String(12))  # user | assistant
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=dt.datetime.utcnow)


class AiUsage(Base):
    """One row per Claude call made by the app: who, what it cost (the CLI's notional list-price cost), and the account's
    5-hour / weekly meter readings at the start of the call. Used to estimate each person's share of the limit."""
    __tablename__ = "ai_usage"
    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[dt.datetime] = mapped_column(DateTime, default=dt.datetime.utcnow, index=True)
    viewer: Mapped[str] = mapped_column(String(8))
    source: Mapped[str] = mapped_column(String(20))  # chat | review | categorize
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    u5: Mapped[Optional[float]] = mapped_column(Float)
    r5: Mapped[Optional[int]] = mapped_column(Integer)   # when that 5-hour window resets (identifies the window)
    u7: Mapped[Optional[float]] = mapped_column(Float)
    r7: Mapped[Optional[int]] = mapped_column(Integer)


class Goal(Base):
    """A savings goal or sinking fund: money set aside each month inside an account.
    balance_cents is the earmarked amount; it is never counted as free in safe-to-spend."""
    __tablename__ = "goals"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    account_id: Mapped[int] = mapped_column(ForeignKey("accounts.id"))     # where the money physically sits
    monthly_cents: Mapped[int] = mapped_column(Integer, default=0)         # set aside each month
    contribute_day: Mapped[int] = mapped_column(Integer, default=1)        # day of month (1-28)
    target_cents: Mapped[Optional[int]] = mapped_column(Integer)
    due_date: Mapped[Optional[dt.date]] = mapped_column(Date)              # e.g. the month a yearly bill is due
    balance_cents: Mapped[int] = mapped_column(Integer, default=0)
    behind_cents: Mapped[int] = mapped_column(Integer, default=0)          # monthly amounts that did not fit and were not made up
    last_contrib_month: Mapped[Optional[str]] = mapped_column(String(7))   # 'YYYY-MM' of the last month handled
    shared: Mapped[bool] = mapped_column(Boolean, default=True)            # False: the other person sees only 'Private goal' + monthly amount
    owner: Mapped[str] = mapped_column(String(8), default="p1")            # who created it
    is_archived: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[dt.datetime] = mapped_column(DateTime, default=dt.datetime.utcnow)


class GoalEntry(Base):
    """History of a goal's balance: monthly set-asides, extra deposits, withdrawals, and months that fell short."""
    __tablename__ = "goal_entries"
    id: Mapped[int] = mapped_column(primary_key=True)
    goal_id: Mapped[int] = mapped_column(ForeignKey("goals.id"), index=True)
    date: Mapped[dt.date] = mapped_column(Date)
    amount_cents: Mapped[int] = mapped_column(Integer)   # + into the goal, - out of it
    kind: Mapped[str] = mapped_column(String(12))        # monthly | deposit | withdrawal | short
    note: Mapped[Optional[str]] = mapped_column(String(200))
