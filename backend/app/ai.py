"""Local AI providers. Everything goes through `complete()`, which shells out to a CLI
already logged in on this Mac (claude / codex) or calls a local Ollama server.

Privacy: callers only ever send what they build themselves (payees, amounts, category names,
aggregates); account names, numbers and balances are never included. With `redact` on (default),
long digit runs in payees (card / store / reference numbers) are masked before sending.
"""
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from typing import Any, Dict, Optional

import httpx
from sqlalchemy.orm import Session

from . import models as m
from . import usage as usage_mod
from .privacy import people

DEFAULTS: Dict[str, Any] = {"provider": "claude", "model": "", "redact": True, "timeout": 240,
            "chat_model": "sonnet", "chat_effort": "low",  # chat: fast + reliable tool use
            # guardrails: pause Claude calls at this % of the 5-hour or weekly limit (0 = off); chat length and rate caps
            "guard_pct": 90, "chat_context_max": 150_000, "chat_hourly_cap": 30,
            # everyone except the Mac's owner pauses at this % of guard_pct (33 = a third), keeping the rest for the owner
            "partner_share": 33}
PROVIDERS = ("claude", "codex", "ollama")
SEARCH = ("/usr/local/bin", "/opt/homebrew/bin", os.path.expanduser("~/.local/bin"),
          os.path.expanduser("~/.claude/local"), os.path.expanduser("~/.npm-global/bin"))


class AIError(Exception):
    pass


class LimitError(AIError):
    """A guardrail stopped the call (usage limit, chat too long, too many questions)."""
    def __init__(self, msg: str, code: str = "limit"):
        super().__init__(msg)
        self.code = code


def get_settings(s: Session) -> Dict[str, Any]:
    row = s.get(m.AppSetting, "ai")
    out = dict(DEFAULTS)
    if row:
        out.update(json.loads(row.value))
    return out


def save_settings(s: Session, data: Dict[str, Any]) -> Dict[str, Any]:
    cur = get_settings(s)
    cur.update({k: v for k, v in data.items() if k in DEFAULTS and v is not None})
    if cur["provider"] not in PROVIDERS:
        raise AIError(f"provider must be one of {', '.join(PROVIDERS)}")
    if cur["chat_effort"] not in ("low", "medium", "high"):
        raise AIError("chat_effort must be low, medium or high")
    if not (0 <= int(cur["guard_pct"]) <= 100 and 10_000 <= int(cur["chat_context_max"]) <= 900_000 and 1 <= int(cur["chat_hourly_cap"]) <= 500 and 10 <= int(cur["partner_share"]) <= 100):
        raise AIError("guardrail values out of range")
    row = s.get(m.AppSetting, "ai") or m.AppSetting(key="ai", value="{}")
    row.value = json.dumps(cur)
    s.add(row)
    s.commit()
    return cur


def which(name: str) -> Optional[str]:
    p = shutil.which(name)
    if p:
        return p
    for d in SEARCH:
        c = os.path.join(d, name)
        if os.access(c, os.X_OK):
            return c
    return None


def status() -> Dict[str, Any]:
    out = {p: {"installed": bool(which(p)), "path": which(p)} for p in ("claude", "codex")}
    try:
        r = httpx.get("http://127.0.0.1:11434/api/tags", timeout=1.5)
        out["ollama"] = {"installed": True, "models": [x["name"] for x in r.json().get("models", [])]}
    except Exception:
        out["ollama"] = {"installed": False, "models": []}
    return out


_DIGITS = re.compile(r"\d{4,}")
_HASH = re.compile(r"[#*x]{2,}\d*", re.I)


def redact(text: str) -> str:
    return _HASH.sub("#", _DIGITS.sub("#", text or "")).strip()


def _extract_json(text: str) -> Any:
    text = text.strip()
    try:
        return json.loads(text)
    except ValueError:
        pass
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        return json.loads(fence.group(1))
    a, b = text.find("{"), text.rfind("}")
    if a >= 0 and b > a:
        return json.loads(text[a:b + 1])
    raise AIError("The AI didn't return JSON")


# ---- usage guardrails. The claude CLI reports the account's 5-hour and weekly utilization with every
# request (a `rate_limit_event`), but only when called, so we remember the last values and refuse new calls
# while a remembered window is at/over the threshold and hasn't reset yet. (Shared with your own Claude Code use.)
WINDOW_LABEL = {"five_hour": "5-hour", "seven_day": "weekly"}


def parse_stream(out: str) -> dict:
    """Parse `claude -p --output-format stream-json --verbose` (or the older single-JSON) output into
    {result, rate, context_tokens}. context_tokens = size of the last model call's prompt."""
    out = out.strip()
    try:
        one = json.loads(out)
        if isinstance(one, dict) and "result" in one:
            return {"result": one, "rate": None, "context_tokens": 0}
    except ValueError:
        pass
    result, rate, ctx = None, None, 0
    for line in out.splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        t = e.get("type")
        if t == "result":
            result = e
        elif t == "rate_limit_event":
            rate = e.get("rate_limit_info") or rate
        elif t == "assistant":
            u = (e.get("message") or {}).get("usage") or {}
            ctx = (u.get("input_tokens") or 0) + (u.get("cache_read_input_tokens") or 0) + (u.get("cache_creation_input_tokens") or 0) or ctx
    return {"result": result, "rate": rate, "context_tokens": ctx}


def save_usage(s: Session, rate: Optional[dict]) -> None:
    if not rate:
        return
    wins = {k: {"utilization": w.get("utilization"), "resets_at": w.get("resetsAt"), "status": w.get("status")}
            for k, w in (rate.get("unifiedWindows") or {}).items() if k in WINDOW_LABEL}
    if not wins:
        return
    row = s.get(m.AppSetting, "usage") or m.AppSetting(key="usage", value="{}")
    row.value = json.dumps({"windows": wins, "updated": int(time.time())})
    s.add(row)
    s.commit()


def get_usage(s: Session) -> dict:
    row = s.get(m.AppSetting, "usage")
    d = json.loads(row.value) if row else {"windows": {}, "updated": None}
    now = time.time()
    for w in d["windows"].values():  # a window that has reset is a fresh start
        w["stale"] = bool(w.get("resets_at") and w["resets_at"] <= now)
    return d


def effective_pct(s: Session, viewer: str = "p1") -> float:
    """The usage level (% of the 5-hour/weekly limit) at which this person is paused; 0 = never.
    The owner pauses at guard_pct; anyone else at partner_share% of that, which leaves the rest of the limit for the owner."""
    cfg = get_settings(s)
    pct = int(cfg["guard_pct"])
    if viewer == "p1":
        return pct
    return (pct or 100) * int(cfg["partner_share"]) / 100


def share_status(s: Session, viewer: str) -> dict:
    """For non-owners: how much of their share of each window is used. mode 'metered' (estimated from their own calls)
    or 'ceiling' (not calibrated yet: the account meter itself is compared with their share)."""
    cfg = get_settings(s)
    out = {}
    if viewer == "p1" or int(cfg["partner_share"]) >= 100:
        return out
    share_pts = (int(cfg["guard_pct"]) or 100) * int(cfg["partner_share"]) / 100
    for k, w in get_usage(s)["windows"].items():
        if w.get("stale") or w.get("utilization") is None:
            continue
        used = usage_mod.partner_used_points(s, k, w["resets_at"])
        mode = "metered" if used is not None else "ceiling"
        used = used if used is not None else w["utilization"] * 100
        out[k] = {"mode": mode, "used_pts": used, "share_pts": share_pts, "pct_of_share": min(100, round(used / share_pts * 100)),
                  "resets_at": w.get("resets_at")}
    return out


def check_limits(s: Session, viewer: str = "p1") -> None:
    """Raise LimitError if a usage window is at/over the pause level, or (for non-owners) their share of it is used up."""
    for k, st in share_status(s, viewer).items():
        if st["used_pts"] >= st["share_pts"]:
            when = dt.datetime.fromtimestamp(st["resets_at"]).strftime("%a %-I:%M %p") if st["resets_at"] else "later"
            owner = people(s)["p1"]
            what = (f"you've used about {round(st['used_pts'])}% of the Claude limit in the {WINDOW_LABEL[k]} window, and your share is {round(st['share_pts'])}%"
                    if st["mode"] == "metered" else
                    f"the {WINDOW_LABEL[k]} Claude limit is at {round(st['used_pts'])}%, and your share stops at {round(st['share_pts'])}%")
            raise LimitError(f"Paused: {what}, so the rest stays available for {owner}. It resets {when}.", "limit")
    pct = int(get_settings(s)["guard_pct"])   # account-wide guard: applies to everyone
    if not pct:
        return
    for k, w in get_usage(s)["windows"].items():
        if w.get("stale") or w.get("utilization") is None:
            continue
        blocked = w["status"] not in (None, "allowed", "allowed_warning")
        if blocked or w["utilization"] * 100 >= pct:
            when = dt.datetime.fromtimestamp(w["resets_at"]).strftime("%a %-I:%M %p") if w.get("resets_at") else "later"
            raise LimitError(f"Paused to protect your Claude limit: the {WINDOW_LABEL[k]} limit is at "
                             f"{round(w['utilization'] * 100)}% (pauses at {round(pct)}%). It resets {when}.", "limit")


def _run(cmd, prompt: str, timeout: int) -> str:
    with tempfile.TemporaryDirectory(prefix="cashflow-ai-") as cwd:  # empty dir: no project files to read
        try:
            r = subprocess.run(cmd, input=prompt, capture_output=True, text=True, timeout=timeout, cwd=cwd)
        except subprocess.TimeoutExpired:
            raise AIError(f"The AI took longer than {timeout}s")
        except FileNotFoundError:
            raise AIError(f"{cmd[0]} not found")
    if r.returncode != 0 and not r.stdout.strip():
        raise AIError((r.stderr or "AI command failed").strip()[-400:])
    return r.stdout


def _claude(s: Session, prompt: str, schema: Optional[dict], cfg: dict, viewer: str = "p1", source: str = "ai") -> Any:
    exe = which("claude")
    if not exe:
        raise AIError("Claude Code CLI not found. Install it, or pick another provider in AI settings.")
    check_limits(s, viewer)
    cmd = [exe, "-p", "--output-format", "stream-json", "--verbose", "--no-session-persistence", "--tools", "", "--strict-mcp-config"]
    if cfg.get("model"):
        cmd += ["--model", cfg["model"]]
    if schema:
        cmd += ["--json-schema", json.dumps(schema)]
    out = _run(cmd, prompt, cfg["timeout"])
    parsed = parse_stream(out)
    cached = get_usage(s)["windows"]
    save_usage(s, parsed["rate"])
    res = parsed["result"]
    if res:
        usage_mod.log(s, viewer, source, res.get("total_cost_usd"), parsed["rate"], cached)
    if not res:
        raise AIError(out.strip()[-400:] or "unreadable reply from claude")
    if res.get("is_error"):
        msg = str(res.get("result") or res.get("subtype") or "claude failed")
        if "auth" in msg.lower() or "login" in msg.lower():
            msg += " — open Terminal and run `claude` once to sign in again."
        raise AIError(msg)
    if schema:
        if isinstance(res.get("structured_output"), (dict, list)):
            return res["structured_output"]
        return _extract_json(res.get("result", ""))
    return res.get("result", "")


def _codex(prompt: str, schema: Optional[dict], cfg: dict) -> Any:
    exe = which("codex")
    if not exe:
        raise AIError("Codex CLI not found. Install it, or pick another provider in AI settings.")
    with tempfile.TemporaryDirectory() as tmp:
        last = os.path.join(tmp, "out.txt")
        cmd = [exe, "exec", "--skip-git-repo-check", "--sandbox", "read-only", "--output-last-message", last]
        if cfg.get("model"):
            cmd += ["--model", cfg["model"]]
        if schema:
            sp = os.path.join(tmp, "schema.json")
            with open(sp, "w") as f:
                json.dump(schema, f)
            cmd += ["--output-schema", sp]
        cmd.append("-")
        out = _run(cmd, prompt, cfg["timeout"])
        text = open(last).read() if os.path.exists(last) else out
    return _extract_json(text) if schema else text.strip()


def _ollama(prompt: str, schema: Optional[dict], cfg: dict) -> Any:
    body = {"model": cfg.get("model") or "llama3.1", "prompt": prompt, "stream": False}
    if schema:
        body["format"] = schema
    try:
        r = httpx.post("http://127.0.0.1:11434/api/generate", json=body, timeout=cfg["timeout"])
        r.raise_for_status()
    except httpx.HTTPError as e:
        raise AIError(f"Ollama isn't reachable on this Mac ({e.__class__.__name__}).")
    text = r.json().get("response", "")
    return _extract_json(text) if schema else text.strip()


def complete(s: Session, prompt: str, schema: Optional[dict] = None, viewer: str = "p1", source: str = "ai") -> Any:
    """Send a prompt to the configured provider. Returns parsed JSON when a schema is given, else text."""
    cfg = get_settings(s)
    if cfg["provider"] == "claude":
        return _claude(s, prompt, schema, cfg, viewer, source)
    fn = {"codex": _codex, "ollama": _ollama}[cfg["provider"]]
    return fn(prompt, schema, cfg)


def provider_label(s: Session) -> str:
    cfg = get_settings(s)
    return cfg["provider"] + (f" ({cfg['model']})" if cfg.get("model") else "")
