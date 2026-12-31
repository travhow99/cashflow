"""Who may see what. Two people share Cashflow; each account can belong to one of them (p1/p2) or be shared (no owner).

On an account that belongs to the *other* person you see only: date, amount, category and the balance.
Payee, memo, tags and the account's own name are replaced, text search skips those transactions, and
payee-derived features (subscriptions, bill suggestions, AI queue) leave them out. The Mac (p1) can set owners.
"""
import json
from typing import Dict, Iterable, List, Optional, Set

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import models as m

DEFAULT_NAMES = {"p1": "Husband", "p2": "Wife"}
PRIVATE = "Private"


def people(s: Session) -> Dict[str, str]:
    row = s.get(m.AppSetting, "people")
    return {**DEFAULT_NAMES, **(json.loads(row.value) if row else {})}


def save_people(s: Session, names: Dict[str, str]) -> Dict[str, str]:
    row = s.get(m.AppSetting, "people") or m.AppSetting(key="people", value="{}")
    row.value = json.dumps({k: v.strip() for k, v in names.items() if k in DEFAULT_NAMES and v.strip()})
    s.add(row)
    s.commit()
    return people(s)


def hidden(s: Session, viewer: str) -> Set[int]:
    """Account ids that belong to someone other than the viewer."""
    return {i for i, o in s.execute(select(m.Account.id, m.Account.owner)) if o and o != viewer}


def mask_name(acct_type: str, owner: str, names: Dict[str, str]) -> str:
    return f"{names.get(owner, 'Private')}'s {acct_type} account"


def mask_accounts(s: Session, viewer: str, outs: Iterable) -> None:
    """Rename other people's accounts in place (works on AccountOut or any object with id/name/type)."""
    owners = {i: o for i, o in s.execute(select(m.Account.id, m.Account.owner))}
    names = people(s)
    for o in outs:
        own = owners.get(o.id)
        if own and own != viewer:
            o.name = mask_name(o.type, own, names)
            if hasattr(o, "institution"):
                o.institution = None


def redact_txns(s: Session, viewer: str, outs: List) -> List:
    hid = hidden(s, viewer)
    if hid:
        for t in outs:
            if t.account_id in hid:
                t.payee, t.memo, t.tags = PRIVATE, None, []
                for sp in t.splits:
                    sp.memo = None
    return outs


def ensure_can_edit(s: Session, viewer: str, account_id: Optional[int]) -> None:
    from fastapi import HTTPException
    if account_id is not None and account_id in hidden(s, viewer):
        raise HTTPException(403, "That account belongs to someone else, so it's view-only for you.")
