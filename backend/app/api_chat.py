import datetime as dt
import os
import secrets
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import ai, auth, chat, models as m
from .db import get_session

router = APIRouter(prefix="/api/chat")
DB = Depends(get_session)
COOKIE = "cf_device"


def device(request: Request, response: Response, who: str = "p1") -> str:
    """Random per-browser id (cookie) plus who is signed in. Chats are filed under both, so each person on each
    device has their own history, and signing in as someone else never shows the previous person's chats."""
    d = request.cookies.get(COOKIE, "")
    if len(d) != 32 or not d.isalnum():
        d = secrets.token_hex(16)
        response.set_cookie(COOKIE, d, max_age=5 * 365 * 24 * 3600, httponly=True, samesite="lax")
    return f"{who}-{d}"


def _mine(s: Session, cid: int, dev: str) -> m.ChatConversation:
    c = s.get(m.ChatConversation, cid)
    if not c or c.device_id != dev:
        raise HTTPException(404, "Chat not found")
    return c


def _summary(c: m.ChatConversation) -> dict:
    return {"id": c.id, "title": c.title, "updated_at": c.updated_at, "created_at": c.created_at,
            "context_tokens": c.context_tokens or 0}


def _guard_info(s: Session, tokens: int) -> dict:
    cfg = ai.get_settings(s)
    mx = int(cfg["chat_context_max"])
    return {"context_tokens": tokens, "context_max": mx, "warn": tokens >= 0.6 * mx}


@router.get("/usage")
def usage(s: Session = DB, viewer: str = Depends(auth.current_viewer)):
    """Last-known Claude 5-hour / weekly utilization (learned from the latest AI call) and the guard thresholds."""
    cfg = ai.get_settings(s)
    return {**ai.get_usage(s), "guard_pct": round(ai.effective_pct(s, viewer)), "owner_guard_pct": int(cfg["guard_pct"]), "share": ai.share_status(s, viewer), "context_max": int(cfg["chat_context_max"]),
            "hourly_cap": int(cfg["chat_hourly_cap"])}


@router.get("/conversations")
def list_conversations(request: Request, response: Response, s: Session = DB, viewer: str = Depends(auth.current_viewer)):
    dev = device(request, response, viewer)
    rows = s.scalars(select(m.ChatConversation).where(m.ChatConversation.device_id == dev)
                     .order_by(m.ChatConversation.updated_at.desc()).limit(100))
    return [_summary(c) for c in rows]


@router.get("/conversations/{cid}")
def get_conversation(cid: int, request: Request, response: Response, s: Session = DB, viewer: str = Depends(auth.current_viewer)):
    c = _mine(s, cid, device(request, response, viewer))
    msgs = s.scalars(select(m.ChatMessage).where(m.ChatMessage.conversation_id == cid).order_by(m.ChatMessage.id))
    return {**_summary(c), **_guard_info(s, c.context_tokens or 0), "messages": [{"role": x.role, "text": x.text} for x in msgs]}


class RenameIn(BaseModel):
    title: str = Field(min_length=1, max_length=120)


@router.patch("/conversations/{cid}")
def rename(cid: int, data: RenameIn, request: Request, response: Response, s: Session = DB, viewer: str = Depends(auth.current_viewer)):
    c = _mine(s, cid, device(request, response, viewer))
    c.title = data.title.strip()
    s.commit()
    return _summary(c)


@router.delete("/conversations/{cid}", status_code=204)
def delete_conversation(cid: int, request: Request, response: Response, s: Session = DB, viewer: str = Depends(auth.current_viewer)):
    c = _mine(s, cid, device(request, response, viewer))
    for x in s.scalars(select(m.ChatMessage).where(m.ChatMessage.conversation_id == cid)):
        s.delete(x)
    s.flush()  # messages first: no ORM relationship tells SQLAlchemy the order
    s.delete(c)
    s.commit()


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    conversation_id: Optional[int] = None


@router.post("")
def send(data: ChatIn, request: Request, response: Response, s: Session = DB, viewer: str = Depends(auth.current_viewer)):
    dev = device(request, response, viewer)
    q = data.message.strip()
    conv = _mine(s, data.conversation_id, dev) if data.conversation_id else None
    cfg = ai.get_settings(s)
    if conv and (conv.context_tokens or 0) >= int(cfg["chat_context_max"]):
        return JSONResponse({"code": "context_full", "detail": "This chat has gotten long, so answers get slower and use more of your Claude limit. "
                             "Start a new chat to keep going."}, status_code=409)
    since = dt.datetime.utcnow() - dt.timedelta(hours=1)
    asked = s.scalar(select(func.count()).select_from(m.ChatMessage).join(m.ChatConversation)
                     .where(m.ChatConversation.device_id == dev, m.ChatMessage.role == "user", m.ChatMessage.created_at >= since)) or 0
    if asked >= int(cfg["chat_hourly_cap"]):
        return JSONResponse({"code": "rate", "detail": f"That's {asked} questions in the last hour from this device, which is the limit. Try again a little later."},
                            status_code=429)
    try:
        answer, sid, ctx = chat.ask(s, q, conv.session_id if conv else None, int(os.environ.get("PORT", 8000)),
                               dt.date.today().strftime("%A %Y-%m-%d"), viewer)
    except ai.LimitError as e:
        return JSONResponse({"code": e.code, "detail": str(e)}, status_code=429)
    except chat.ChatError as e:
        raise HTTPException(502, str(e))
    now = dt.datetime.utcnow()
    if not conv:  # saved only once Claude answered, so failed first questions don't leave empty chats
        conv = m.ChatConversation(device_id=dev, title=(q if len(q) <= 60 else q[:57].rstrip() + "…"), created_at=now)
        s.add(conv)
        s.flush()
    conv.session_id = sid or conv.session_id
    conv.context_tokens = ctx or conv.context_tokens or 0
    conv.updated_at = now
    s.add_all([m.ChatMessage(conversation_id=conv.id, role="user", text=q, created_at=now),
               m.ChatMessage(conversation_id=conv.id, role="assistant", text=answer, created_at=now)])
    s.commit()
    return {"answer": answer, "conversation_id": conv.id, "title": conv.title, **_guard_info(s, conv.context_tokens)}
