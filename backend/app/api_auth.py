from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from . import auth, privacy
from .db import get_session

router = APIRouter(prefix="/api/auth")
DB = Depends(get_session)


def _cookie(response: Response, who: str, s: Session) -> None:
    response.set_cookie(auth.COOKIE, auth.token(s, who), max_age=auth.MAX_AGE, httponly=True, samesite="lax")


@router.get("/status")
def status(request: Request, s: Session = DB):
    local = auth.is_local(request)
    who = auth.current_viewer(request, s)
    return {"local": local, "passcode_set": auth.passcode_set(s), "authed": local or auth.cookie_ok(s, request),
            "who": who if who in auth.WHO else None, "people": privacy.people(s),
            "passcodes": {w: auth.passcode_set(s, w) for w in auth.WHO}}


class LoginIn(BaseModel):
    passcode: str


@router.post("/login", status_code=204)
def login(data: LoginIn, request: Request, response: Response, s: Session = DB):
    ip = request.client.host if request.client else "?"
    wait = auth.locked(ip)
    if wait:
        raise HTTPException(429, f"Too many wrong tries. Try again in {wait // 60 + 1} min.")
    if not auth.passcode_set(s):
        raise HTTPException(403, "No passcode set yet. Set one in Settings on the Mac running Cashflow.")
    who = auth.check(s, data.passcode)
    auth.record(ip, bool(who))
    if not who:
        raise HTTPException(401, "Wrong passcode")
    _cookie(response, who, s)


@router.post("/logout", status_code=204)
def logout(response: Response):
    response.delete_cookie(auth.COOKIE)


class PasscodeIn(BaseModel):
    passcode: Optional[str] = Field(None, min_length=4, max_length=64)  # null removes it
    who: Literal["p1", "p2"] = "p1"


@router.put("/passcode", status_code=204)
def set_passcode(data: PasscodeIn, request: Request, response: Response, s: Session = DB):
    local = auth.is_local(request)
    me = auth.cookie_who(s, request)
    if not (local or me == data.who):
        raise HTTPException(403, "Change a passcode from the Mac, or sign in as that person first")
    if not data.passcode and not local:
        raise HTTPException(403, "Only the Mac running Cashflow can remove a passcode")
    try:
        auth.set_passcode(s, data.passcode, data.who)
    except ValueError as e:
        raise HTTPException(422, str(e))
    if data.passcode and not local:  # keep this device signed in
        _cookie(response, data.who, s)


class PeopleIn(BaseModel):
    p1: str = Field(min_length=1, max_length=30)
    p2: str = Field(min_length=1, max_length=30)


@router.put("/people")
def set_people(data: PeopleIn, request: Request, s: Session = DB):
    if not auth.is_local(request):
        raise HTTPException(403, "Change names from the Mac")
    return privacy.save_people(s, data.model_dump())
