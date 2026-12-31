"""Chat: ask questions about your finances; answered by the `claude` CLI on this Mac.

Claude gets the Cashflow MCP server in read-only mode (CASHFLOW_MCP_READONLY=1) and an allow-list of the
read tools only, with every built-in tool (shell, files, web) turned off, so a chat can look things up
but never change data or touch the Mac. Follow-up questions continue the same Claude session
(`--resume`); the browser keeps the session id and the visible history.

Privacy note: unlike the review/categorize features, chat can see account names and balances, because
questions like "how much is in savings?" need them. It still only goes to the Claude account the CLI is signed in to.
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Optional, Tuple

from . import ai, config, privacy, usage as usage_mod

READ_TOOLS = ("overview", "list_goals", "list_categories", "search_transactions", "spending_summary", "trends", "category_trends",
              "forecast", "net_worth", "list_rules", "bill_suggestions", "list_bills_and_income")
SESSION_RE = re.compile(r"^[0-9a-fA-F-]{36}$")
TIMEOUT = int(os.environ.get("CASHFLOW_CHAT_TIMEOUT", 180))
WORKDIR = Path(config.DATA_DIR) / "chat"  # fixed, empty cwd: sessions resume from here and no project files are visible

PROMPT_FILE = Path(__file__).with_name("chat_prompt.md")  # edit this file to change how the chat behaves (no restart needed)
EFFORTS = ("low", "medium", "high")


class ChatError(Exception):
    pass


def _mcp_config(port: int, viewer: str = "p1") -> str:
    backend = str(Path(__file__).resolve().parent.parent)
    return json.dumps({"mcpServers": {"cashflow": {
        "command": sys.executable, "args": ["-m", "app.mcp_server"],
        "env": {"PYTHONPATH": backend, "CASHFLOW_URL": f"http://127.0.0.1:{port}", "CASHFLOW_MCP_READONLY": "1", "CASHFLOW_VIEWER": viewer}}}})


def build_cmd(exe: str, session_id: Optional[str], model: str, port: int, today: str, effort: str = "low",
              viewer: str = "p1", names: Optional[dict] = None) -> list:
    cmd = [exe, "-p", "--output-format", "stream-json", "--verbose", "--tools", "", "--strict-mcp-config",
           "--mcp-config", _mcp_config(port, viewer), "--permission-mode", "dontAsk",
           "--allowedTools", ",".join(f"mcp__cashflow__{t}" for t in READ_TOOLS),
           "--append-system-prompt", PROMPT_FILE.read_text().replace("{today}", today).replace("{me}", (names or {}).get(viewer, "the user"))]
    if model:
        cmd += ["--model", model]
    if effort in EFFORTS:
        cmd += ["--effort", effort]
    if session_id:
        cmd += ["--resume", session_id]
    return cmd


def ask(s, question: str, session_id: Optional[str], port: int, today: str, viewer: str = "p1") -> Tuple[str, str, int]:
    """Returns (answer, session_id, context_tokens). Raises ai.LimitError when a usage guardrail trips."""
    cfg = ai.get_settings(s)
    if cfg["provider"] != "claude":
        raise ChatError("Chat needs the Claude Code provider. Switch to it on the AI tab.")
    exe = ai.which("claude")
    if not exe:
        raise ChatError("Claude Code CLI not found on this Mac.")
    ai.check_limits(s, viewer)
    if session_id and not SESSION_RE.match(session_id):
        session_id = None
    WORKDIR.mkdir(parents=True, exist_ok=True)
    try:
        r = subprocess.run(build_cmd(exe, session_id, cfg.get("chat_model", ""), port, today, cfg.get("chat_effort", "low"), viewer, privacy.people(s)),
                           input=question, capture_output=True, text=True, timeout=TIMEOUT, cwd=WORKDIR)
    except subprocess.TimeoutExpired:
        raise ChatError(f"Claude took longer than {TIMEOUT}s. Try a narrower question.")
    parsed = ai.parse_stream(r.stdout)
    cached = ai.get_usage(s)["windows"]
    ai.save_usage(s, parsed["rate"])
    res = parsed["result"]
    if res:
        usage_mod.log(s, viewer, "chat", res.get("total_cost_usd"), parsed["rate"], cached)
    if not res:
        raise ChatError((r.stderr or r.stdout or "unreadable reply from claude").strip()[-400:])
    if res.get("is_error"):
        msg = str(res.get("result") or res.get("subtype") or "claude failed")
        if session_id and "session" in msg.lower():
            return ask(s, question, None, port, today, viewer)  # session was cleaned up: start fresh
        if "auth" in msg.lower() or "login" in msg.lower():
            msg += " — open Terminal and run `claude` once to sign in again."
        raise ChatError(msg)
    return str(res.get("result", "")).strip(), res.get("session_id") or session_id or "", parsed["context_tokens"]
