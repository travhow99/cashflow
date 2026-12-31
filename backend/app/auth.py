"""Shared passcode for devices on the home network.

- Requests from this Mac itself (localhost) never need the passcode, so you can't lock yourself out.
- Other devices can't reach any /api data until a passcode is set (from this Mac), then must enter it once;
  a signed cookie remembers the device for a year. Changing the passcode signs every device out.
- 5 wrong tries from one address -> locked out for 5 minutes.
"""
import hashlib
import hmac
import ipaddress
import json
import os
import time
from typing import Dict, Optional, Tuple

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from . import models as m, secrets
from .db import get_session

WHO = ("p1", "p2")  # the two people: p1 = whoever owns the Mac ("Me"), p2 = partner

COOKIE = "cf_auth"
MAX_AGE = 365 * 24 * 3600
MAX_FAILS, LOCK_SECONDS = 5, 300
OPEN_PATHS = ("/api/auth/", "/api/health")
_fails: Dict[str, Tuple[int, float]] = {}


def is_local(request: Request) -> bool:
    host = request.client.host if request.client else ""
    if host == "testclient":  # FastAPI TestClient; tests override with a header
        return request.headers.get("x-test-remote") is None
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _key(who: str) -> str:
    return "auth" if who == "p1" else "auth_p2"   # p1 keeps the original key, so existing passcodes still work


def _load(s: Session, who: str = "p1") -> Optional[dict]:
    row = s.get(m.AppSetting, _key(who))
    return json.loads(row.value) if row else None


def passcode_set(s: Session, who: Optional[str] = None) -> bool:
    """With no `who`: is any passcode set (i.e. is phone access on at all)."""
    return any(_load(s, w) is not None for w in (WHO if who is None else (who,)))


def _hash(code: str, salt: bytes) -> str:
    return hashlib.pbkdf2_hmac("sha256", code.encode(), salt, 200_000).hex()


def set_passcode(s: Session, code: Optional[str], who: str = "p1") -> None:
    row = s.get(m.AppSetting, _key(who))
    if not code:
        if row:
            s.delete(row)
        s.commit()
        return
    other = _load(s, "p2" if who == "p1" else "p1")
    if other and hmac.compare_digest(_hash(code, bytes.fromhex(other["salt"])), other["hash"]):
        raise ValueError("That passcode is already used by the other person. Pick a different one.")
    salt = os.urandom(16)
    data = json.dumps({"salt": salt.hex(), "hash": _hash(code, salt)})
    if row:
        row.value = data
    else:
        s.add(m.AppSetting(key=_key(who), value=data))
    s.commit()


def check(s: Session, code: str) -> Optional[str]:
    """Which person this passcode belongs to, or None."""
    found = None
    for who in WHO:  # check both so timing doesn't reveal which exist
        a = _load(s, who)
        if a and hmac.compare_digest(_hash(code, bytes.fromhex(a["salt"])), a["hash"]):
            found = who
    return found


def token(s: Session, who: str = "p1") -> str:
    a = _load(s, who) or {}
    mac = hmac.new(secrets.derived_key("auth-cookie"), (who + a.get("hash", "")).encode(), hashlib.sha256).hexdigest()
    return f"{who}.{mac}"


def cookie_who(s: Session, request: Request) -> Optional[str]:
    c = request.cookies.get(COOKIE, "")
    who = c.split(".", 1)[0]
    if who in WHO and _load(s, who) and hmac.compare_digest(c, token(s, who)):
        return who
    return None


def cookie_ok(s: Session, request: Request) -> bool:
    return cookie_who(s, request) is not None


def current_viewer(request: Request, s: Session = Depends(get_session)) -> str:
    """Who is looking: p1/p2. The Mac itself is p1 (its MCP/chat helper may say p2 via a header; ignored from other devices).
    Anything unidentified gets 'nobody', which sees every owned account as private."""
    if is_local(request):
        h = request.headers.get("x-cashflow-viewer", "")
        return h if h in WHO else "p1"
    return cookie_who(s, request) or "nobody"


def locked(ip: str) -> int:
    n, until = _fails.get(ip, (0, 0.0))
    return max(0, int(until - time.time())) if n >= MAX_FAILS else 0


def record(ip: str, ok: bool) -> None:
    if ok:
        _fails.pop(ip, None)
        return
    n, _ = _fails.get(ip, (0, 0.0))
    n += 1
    _fails[ip] = (n, time.time() + LOCK_SECONDS if n >= MAX_FAILS else 0.0)
    if n > MAX_FAILS:
        _fails[ip] = (MAX_FAILS, time.time() + LOCK_SECONDS)
