import datetime as dt
import json
from typing import List, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import ai, ai_categorize, ai_review, auth, models as m, privacy
from .db import get_session

router = APIRouter(prefix="/api/ai")
DB = Depends(get_session)
VIEWER = Depends(auth.current_viewer)


def _err(e: ai.AIError):
    raise HTTPException(502, str(e))


@router.get("/settings")
def get_settings(s: Session = DB):
    return {**ai.get_settings(s), "available": ai.status()}


class SettingsIn(BaseModel):
    provider: Optional[str] = None
    model: Optional[str] = None
    redact: Optional[bool] = None
    chat_model: Optional[str] = None
    chat_effort: Optional[str] = None
    guard_pct: Optional[int] = None
    partner_share: Optional[int] = None
    chat_context_max: Optional[int] = None
    chat_hourly_cap: Optional[int] = None


@router.put("/settings")
def put_settings(data: SettingsIn, s: Session = DB):
    try:
        return ai.save_settings(s, data.model_dump())
    except ai.AIError as e:
        raise HTTPException(422, str(e))


@router.post("/test")
def test(s: Session = DB):
    try:
        out = ai.complete(s, 'Reply with JSON {"ok": true}.', {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]})
    except ai.AIError as e:
        _err(e)
    return {"ok": bool(out.get("ok")), "provider": ai.provider_label(s)}


@router.get("/categorize")
def categorize_status(s: Session = DB, viewer: str = VIEWER):
    hid = frozenset(privacy.hidden(s, viewer))
    return {"uncategorized": len([t for t in ai_categorize.candidates(s) if t.account_id not in hid]), "queue": ai_categorize.queue(s, hid)}


@router.post("/categorize")
def categorize_run(s: Session = DB, viewer: str = VIEWER):
    try:
        return ai_categorize.suggest(s, viewer=viewer)
    except ai.AIError as e:
        _err(e)


class ResolveIn(BaseModel):
    ids: List[int]
    action: Literal["accept", "correct", "reject"]
    category_id: Optional[int] = None
    make_rule: bool = False


@router.post("/suggestions/resolve")
def resolve(data: ResolveIn, s: Session = DB):
    if data.action == "correct" and not (data.category_id and s.get(m.Category, data.category_id)):
        raise HTTPException(422, "pick a category")
    return {"changed": ai_categorize.resolve(s, data.ids, data.action, data.category_id, data.make_rule)}


@router.get("/stats")
def get_stats(today: Optional[dt.date] = None, s: Session = DB, viewer: str = VIEWER):
    return ai_review.stats(s, today, viewer)


def _report(r: m.AiReport) -> dict:
    return {"id": r.id, "created_at": r.created_at, "provider": r.provider, "narrative": r.narrative,
            "stats": json.loads(r.stats_json)}


@router.get("/reviews")
def list_reviews(s: Session = DB, viewer: str = VIEWER):
    return [_report(r) for r in s.scalars(select(m.AiReport).where(m.AiReport.viewer == viewer).order_by(m.AiReport.id.desc()).limit(20))]


@router.post("/reviews")
def run_review(today: Optional[dt.date] = None, s: Session = DB, viewer: str = VIEWER):
    try:
        return _report(ai_review.review(s, today, viewer))
    except ai.AIError as e:
        _err(e)


@router.delete("/reviews/{rid}", status_code=204)
def delete_review(rid: int, s: Session = DB, viewer: str = VIEWER):
    r = s.get(m.AiReport, rid)
    if r and r.viewer == viewer:
        s.delete(r)
        s.commit()


@router.get("/usage-log")
def usage_log(days: int = 30, s: Session = DB):
    """What each person's AI calls used, per local day, from the app's own call log (cost = the CLI's notional list price)."""
    days = max(1, min(days, 365))
    today = dt.date.today()
    first = today - dt.timedelta(days=days - 1)
    since = dt.datetime.combine(first, dt.time.min).astimezone().astimezone(dt.timezone.utc).replace(tzinfo=None)
    by_day = {first + dt.timedelta(days=i): {} for i in range(days)}
    totals = {}
    for r in s.scalars(select(m.AiUsage).where(m.AiUsage.ts >= since).order_by(m.AiUsage.id)):
        day = r.ts.replace(tzinfo=dt.timezone.utc).astimezone().date()
        if day not in by_day:
            continue
        for tgt in (by_day[day].setdefault(r.viewer, {"calls": 0, "cost_usd": 0.0, "sources": {}}),
                    totals.setdefault(r.viewer, {"calls": 0, "cost_usd": 0.0, "sources": {}})):
            tgt["calls"] += 1
            tgt["cost_usd"] += r.cost_usd
            tgt["sources"][r.source] = tgt["sources"].get(r.source, 0) + 1
    return {"people": privacy.people(s),
            "days": [{"date": str(d), "usage": {k: {**v, "cost_usd": round(v["cost_usd"], 4)} for k, v in u.items()}} for d, u in by_day.items()],
            "totals": {k: {**v, "cost_usd": round(v["cost_usd"], 4)} for k, v in totals.items()}}
