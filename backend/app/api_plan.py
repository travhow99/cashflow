"""Income schedules, bills, buckets and the forecast endpoint."""
import datetime as dt
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import auth, detect, models as m, privacy, service
from .db import get_session
from .schedule import Rule, occurrences
from .schemas import BillDismissIn, BillIn, BillSuggestionAccept, BillSuggestionOut, BillOut, BucketIn, BucketOut, IncomeIn, IncomeOut

router = APIRouter(prefix="/api")
DB = Depends(get_session)
VIEWER = Depends(auth.current_viewer)


def _next(item, n: int = 3) -> List[dt.date]:
    today = dt.date.today()
    return occurrences(Rule.of(item), today, today + dt.timedelta(days=400))[:n]


def _check(s: Session, data) -> None:
    if not s.get(m.Account, data.account_id):
        raise HTTPException(422, "unknown account")
    if getattr(data, "category_id", None) and not s.get(m.Category, data.category_id):
        raise HTTPException(422, "unknown category")


def _crud(path: str, model, In, Out, decorate):
    @router.get(f"/{path}", response_model=List[Out])
    def list_(s: Session = DB, viewer: str = VIEWER):
        hid = privacy.hidden(s, viewer)
        outs = [decorate(s, x) for x in s.scalars(select(model).order_by(model.name))]
        for o in outs:  # other person's bills/paychecks: keep dates and amounts, hide what it is
            if getattr(o, "account_id", None) in hid:
                o.name = "Private " + ("income" if path == "income" else "bill" if path == "bills" else "item")
                if hasattr(o, "match_payee"):
                    o.match_payee = None
                if hasattr(o, "owner"):
                    o.owner = None
        return outs

    @router.post(f"/{path}", response_model=Out, status_code=201)
    def create(data: In, s: Session = DB, viewer: str = VIEWER):
        _check(s, data)
        privacy.ensure_can_edit(s, viewer, data.account_id)
        obj = model(**data.model_dump())
        s.add(obj)
        s.commit()
        return decorate(s, obj)

    @router.put(f"/{path}/{{item_id}}", response_model=Out)
    def update(item_id: int, data: In, s: Session = DB, viewer: str = VIEWER):
        obj = s.get(model, item_id)
        if not obj:
            raise HTTPException(404, "not found")
        _check(s, data)
        privacy.ensure_can_edit(s, viewer, obj.account_id)
        privacy.ensure_can_edit(s, viewer, data.account_id)
        for k, v in data.model_dump().items():
            setattr(obj, k, v)
        s.commit()
        return decorate(s, obj)

    @router.delete(f"/{path}/{{item_id}}", status_code=204)
    def delete(item_id: int, s: Session = DB, viewer: str = VIEWER):
        obj = s.get(model, item_id)
        if not obj:
            raise HTTPException(404, "not found")
        privacy.ensure_can_edit(s, viewer, obj.account_id)
        s.delete(obj)
        s.commit()


def _income(s, x):
    out = IncomeOut.model_validate(x)
    out.next_dates = _next(x)
    out.estimate_cents, _ = service.estimate_amount(x, service._history(s, x.account_id, x.match_payee, 1))
    return out


def _bill(s, x):
    out = BillOut.model_validate(x)
    out.next_dates = _next(x)
    out.estimate_cents, _ = service.estimate_amount(x, service._history(s, x.account_id, x.match_payee, -1))
    return out


# Registered before _crud("bills") so /bills/suggestions isn't read as /bills/{item_id}.
@router.get("/bills/suggestions", response_model=List[BillSuggestionOut])
def bill_suggestions(today: Optional[dt.date] = None, include_stale: bool = False, s: Session = DB, viewer: str = VIEWER):
    hid = privacy.hidden(s, viewer)
    return [vars(x) for x in detect.detect(s, today, include_stale) if x.account_id not in hid]


@router.post("/bills/suggestions/accept", response_model=BillOut, status_code=201)
def accept_suggestion(data: BillSuggestionAccept, s: Session = DB, viewer: str = VIEWER):
    _check(s, data)
    privacy.ensure_can_edit(s, viewer, data.account_id)
    obj = m.Bill(**data.model_dump(exclude={"key"}))
    s.add(obj)
    s.commit()
    return _bill(s, obj)


@router.post("/bills/suggestions/dismiss", status_code=204)
def dismiss_suggestion(data: BillDismissIn, s: Session = DB):
    if not s.get(m.Account, data.account_id):
        raise HTTPException(422, "unknown account")
    exists = s.scalar(select(m.BillDismissal).where(
        m.BillDismissal.key == data.key, m.BillDismissal.account_id == data.account_id))
    if not exists:
        s.add(m.BillDismissal(key=data.key, account_id=data.account_id))
        s.commit()


_crud("income", m.IncomeSchedule, IncomeIn, IncomeOut, _income)
_crud("bills", m.Bill, BillIn, BillOut, _bill)
_crud("buckets", m.Bucket, BucketIn, BucketOut, lambda s, x: x)


@router.get("/forecast")
def get_forecast(today: Optional[dt.date] = None, allowance_cents: Optional[int] = None, s: Session = DB, viewer: str = VIEWER):
    return service.build_forecast(s, today, allowance_cents, viewer).to_dict()
