import datetime as dt
from typing import List

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import auth, models as m, privacy, secrets, simplefin as sf
from .db import get_session
from .schemas import (ConnectIn, ConnectionOut, ConnectionPatch, LinkIn, RemoteAccountOut, ResolveIn,
                      SyncRunOut, TransactionOut)

router = APIRouter(prefix="/api")
DB = Depends(get_session)
VIEWER = Depends(auth.current_viewer)


def _conn_out(s: Session, c: m.SimplefinConnection, viewer: str = "p1") -> ConnectionOut:
    out = ConnectionOut.model_validate(c)
    hid = privacy.hidden(s, viewer)
    names = privacy.people(s)
    accts = {a.id: a for a in s.scalars(select(m.Account)) if a.id in hid}
    ras = s.scalars(select(m.SimplefinAccount).where(m.SimplefinAccount.connection_id == c.id)
                    .order_by(m.SimplefinAccount.org_name, m.SimplefinAccount.name))
    out.accounts = []
    for ra in ras:
        r = RemoteAccountOut.model_validate(ra)
        r.suggested_type = sf.guess_type(ra.name)
        if ra.account_id in hid:  # linked to the other person's account
            r.name, r.org_name = privacy.mask_name(accts[ra.account_id].type, accts[ra.account_id].owner, names), None
        out.accounts.append(r)
    out.runs = [SyncRunOut.model_validate(r) for r in s.scalars(
        select(m.SyncRun).where(m.SyncRun.connection_id == c.id).order_by(m.SyncRun.id.desc()).limit(10))]
    return out


@router.get("/simplefin", response_model=List[ConnectionOut])
def list_connections(s: Session = DB, viewer: str = VIEWER):
    return [_conn_out(s, c, viewer) for c in s.scalars(select(m.SimplefinConnection).order_by(m.SimplefinConnection.id))]


@router.post("/simplefin", response_model=ConnectionOut, status_code=201)
def connect(data: ConnectIn, s: Session = DB, viewer: str = VIEWER):
    try:
        access = sf.claim(data.setup_token)
        accounts = sf.fetch(access, balances_only=True)
    except sf.SimplefinError as e:
        raise HTTPException(400, str(e))
    except Exception as e:  # network etc.
        raise HTTPException(502, f"Couldn't reach SimpleFIN: {e.__class__.__name__}")
    conn = m.SimplefinConnection(label=data.label or "SimpleFIN", access_url_enc=secrets.encrypt(access),
                                 history_days=data.history_days)
    s.add(conn)
    s.flush()
    sf.upsert_remote_accounts(s, conn, accounts)
    s.commit()
    return _conn_out(s, conn, viewer)


@router.patch("/simplefin/{conn_id}", response_model=ConnectionOut)
def patch_connection(conn_id: int, data: ConnectionPatch, s: Session = DB, viewer: str = VIEWER):
    c = s.get(m.SimplefinConnection, conn_id) or _404()
    for k, v in data.model_dump(exclude_none=True).items():
        setattr(c, k, v)
    s.commit()
    return _conn_out(s, c, viewer)


@router.delete("/simplefin/{conn_id}", status_code=204)
def disconnect(conn_id: int, s: Session = DB):
    """Forget the credential. Imported transactions and accounts stay."""
    c = s.get(m.SimplefinConnection, conn_id) or _404()
    s.delete(c)
    s.commit()


@router.post("/simplefin/{conn_id}/sync", response_model=SyncRunOut)
def sync_now(conn_id: int, s: Session = DB):
    c = s.get(m.SimplefinConnection, conn_id) or _404()
    return sf.sync_connection(s, c)


@router.post("/simplefin/accounts/{ra_id}", response_model=RemoteAccountOut)
def link_account(ra_id: int, data: LinkIn, s: Session = DB, viewer: str = VIEWER):
    ra = s.get(m.SimplefinAccount, ra_id) or _404()
    privacy.ensure_can_edit(s, viewer, ra.account_id)
    if data.action == "ignore":
        ra.ignored, ra.account_id = True, None
    elif data.action == "unlink":
        ra.ignored, ra.account_id, ra.synced_through = False, None, None
    elif data.action == "link":
        acct = s.get(m.Account, data.account_id or 0)
        if not acct:
            raise HTTPException(422, "unknown account")
        other = s.scalar(select(m.SimplefinAccount).where(m.SimplefinAccount.account_id == acct.id,
                                                          m.SimplefinAccount.id != ra.id))
        if other:
            raise HTTPException(409, f"{acct.name} is already linked to {other.name}")
        ra.account_id, ra.ignored, ra.synced_through = acct.id, False, None
    else:  # create
        typ = data.type or sf.guess_type(ra.name)
        role = data.role or {"credit": "none", "loan": "none", "investment": "none", "savings": "reserve"}.get(typ, "spendable")
        acct = m.Account(name=data.name or ra.name, type=typ, role=role, institution=ra.org_name,
                         opening_balance_cents=ra.balance_cents or 0)
        s.add(acct)
        s.flush()
        ra.account_id, ra.ignored, ra.synced_through = acct.id, False, None
    s.commit()
    out = RemoteAccountOut.model_validate(ra)
    out.suggested_type = sf.guess_type(ra.name)
    return out


# ---------------- duplicate review
@router.get("/review", response_model=List[TransactionOut])
def review_queue(s: Session = DB, viewer: str = VIEWER):
    rows = s.scalars(select(m.Transaction).where(m.Transaction.review_of_id.isnot(None)).order_by(m.Transaction.date.desc()))
    return privacy.redact_txns(s, viewer, [TransactionOut.model_validate(t) for t in rows])


@router.post("/review/{txn_id}", status_code=204)
def resolve(txn_id: int, data: ResolveIn, s: Session = DB):
    t = s.get(m.Transaction, txn_id) or _404()
    other = s.get(m.Transaction, t.review_of_id) if t.review_of_id else None
    if data.action == "merge" and other:
        # keep the bank row, inherit your categorization/notes from the manual one
        if all(sp.category_id is None for sp in t.splits):
            t.splits = [m.Split(category_id=sp.category_id, amount_cents=sp.amount_cents, memo=sp.memo)
                        for sp in other.splits]
        t.memo = t.memo or other.memo
        t.tags = list({x.id: x for x in t.tags + other.tags}.values())
        s.delete(other)
    t.review_of_id = None
    s.commit()


def _404():
    raise HTTPException(404, "not found")
