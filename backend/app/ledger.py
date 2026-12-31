"""Ledger operations shared by API routes (and later by importers)."""
import uuid
from typing import Dict, List, Optional

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from . import models as m
from .schemas import TransactionIn, TransferIn

DEFAULT_CATEGORIES = [
    ("Paycheck", "Income", "income", False),
    ("Other Income", "Income", "income", False),
    ("Mortgage/Rent", "Housing", "expense", False),
    ("Utilities", "Housing", "expense", False),
    ("Internet & Phone", "Housing", "expense", False),
    ("Groceries", "Food", "expense", True),
    ("Dining Out", "Food", "expense", True),
    ("Gas", "Transportation", "expense", True),
    ("Car Payment", "Transportation", "expense", False),
    ("Insurance", "Bills", "expense", False),
    ("Subscriptions", "Bills", "expense", False),
    ("Shopping", "Personal", "expense", True),
    ("Health", "Personal", "expense", False),
    ("Entertainment", "Personal", "expense", True),
    ("Fees & Interest", "Financial", "expense", False),
    ("Miscellaneous", "Other", "expense", True),
]


def seed_categories(s: Session) -> None:
    if s.scalar(select(func.count()).select_from(m.Category)):
        return
    for name, group, kind, disc in DEFAULT_CATEGORIES:
        s.add(m.Category(name=name, group=group, kind=kind, is_discretionary=disc))
    s.commit()


def account_balances(s: Session) -> Dict[int, Dict[str, int]]:
    """Opening balance + all non-superseded posted/pending transactions."""
    live = m.Transaction.superseded_by_id.is_(None)
    rows = s.execute(
        select(
            m.Transaction.account_id,
            func.sum(case((m.Transaction.status == "posted", m.Transaction.amount_cents), else_=0)),
            func.sum(case((m.Transaction.status == "pending", m.Transaction.amount_cents), else_=0)),
        ).where(live).group_by(m.Transaction.account_id)
    ).all()
    sums = {aid: (posted or 0, pending or 0) for aid, posted, pending in rows}
    out = {}
    for acct in s.scalars(select(m.Account)):
        posted, pending = sums.get(acct.id, (0, 0))
        base = acct.opening_balance_cents + posted
        out[acct.id] = {"posted_balance_cents": base, "balance_cents": base + pending}
    return out


def infer_type(amount_cents: int) -> str:
    return "income" if amount_cents > 0 else "expense"


def _get_tags(s: Session, names: List[str]) -> List[m.Tag]:
    tags = []
    for raw in names:
        name = raw.strip().lower()
        if not name:
            continue
        tag = s.scalar(select(m.Tag).where(m.Tag.name == name))
        if not tag:
            tag = m.Tag(name=name)
            s.add(tag)
        if tag not in tags:
            tags.append(tag)
    return tags


def apply_transaction(s: Session, txn: m.Transaction, data: TransactionIn) -> m.Transaction:
    txn.account_id = data.account_id
    txn.date = data.date
    txn.amount_cents = data.amount_cents
    txn.payee = data.payee.strip()
    txn.memo = data.memo
    txn.status = data.status
    txn.type = data.type or infer_type(data.amount_cents)
    if data.splits:
        splits = [m.Split(category_id=x.category_id, amount_cents=x.amount_cents, memo=x.memo)
                  for x in data.splits]
    else:
        splits = [m.Split(category_id=data.category_id, amount_cents=data.amount_cents)]
    txn.splits = splits
    txn.tags = _get_tags(s, data.tags)
    return txn


def create_transfer(s: Session, data: TransferIn) -> List[m.Transaction]:
    group = str(uuid.uuid4())
    names = {a.id: a.name for a in s.scalars(
        select(m.Account).where(m.Account.id.in_([data.from_account_id, data.to_account_id])))}
    legs = []
    for acct, other, amt in (
        (data.from_account_id, data.to_account_id, -data.amount_cents),
        (data.to_account_id, data.from_account_id, data.amount_cents),
    ):
        legs.append(m.Transaction(
            account_id=acct, date=data.date, amount_cents=amt, type="transfer",
            status=data.status, memo=data.memo, transfer_group_id=group,
            payee=("Transfer to " if amt < 0 else "Transfer from ") + names.get(other, "?"),
            splits=[m.Split(category_id=None, amount_cents=amt)],
        ))
    s.add_all(legs)
    return legs


def find_category(s: Session, category_id: Optional[int]) -> bool:
    return category_id is None or s.get(m.Category, category_id) is not None
