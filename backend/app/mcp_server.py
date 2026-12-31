"""Cashflow MCP server: lets Claude (or any MCP client) read and work with your Cashflow data.

Runs over stdio, no extra dependencies. It talks to the running Cashflow app's HTTP API on this Mac
(default http://127.0.0.1:8000, override with CASHFLOW_URL), so every change goes through the same
rules, dedupe and search index as the web UI. Set CASHFLOW_MCP_READONLY=1 to disable write tools.

    claude mcp add cashflow -- /path/to/cashflow/backend/.venv/bin/python -m app.mcp_server
"""
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

BASE = os.environ.get("CASHFLOW_URL", "http://127.0.0.1:8000").rstrip("/")
READONLY = os.environ.get("CASHFLOW_MCP_READONLY", "") == "1"
PROTOCOL = "2025-06-18"


class ToolError(Exception):
    pass


def http(method: str, path: str, body: Any = None, **params) -> Any:
    q = {k: v for k, v in params.items() if v is not None and v != ""}
    url = BASE + path + ("?" + urllib.parse.urlencode(q) if q else "")
    data = json.dumps(body, default=str).encode() if body is not None else None
    headers = {"Content-Type": "application/json"}
    if os.environ.get("CASHFLOW_VIEWER"):  # who is asking: the app hides the other person's payees/memos from this view
        headers["X-Cashflow-Viewer"] = os.environ["CASHFLOW_VIEWER"]
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            raw = r.read()
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        try:
            d = json.loads(e.read()).get("detail")
        except Exception:
            d = e.reason
        raise ToolError(f"Cashflow API {e.code}: {d}")
    except urllib.error.URLError:
        raise ToolError(f"Can't reach Cashflow at {BASE}. Is ./run.sh running?")


def cents(dollars: Optional[float]) -> Optional[int]:
    return None if dollars is None else round(float(dollars) * 100)


def money(c: Optional[int]) -> Optional[str]:
    return None if c is None else f"{'-' if c < 0 else ''}${abs(c) / 100:,.2f}"


_cache: Dict[str, Any] = {}


def categories() -> List[dict]:
    if "cats" not in _cache:
        _cache["cats"] = http("GET", "/api/categories")
    return _cache["cats"]


def accounts() -> List[dict]:
    return http("GET", "/api/accounts")


def cat_id(name_or_id: Any) -> Optional[int]:
    if name_or_id in (None, ""):
        return None
    for c in categories():
        if str(c["id"]) == str(name_or_id) or c["name"].lower() == str(name_or_id).strip().lower():
            return c["id"]
    _cache.pop("cats", None)
    raise ToolError(f"Unknown category {name_or_id!r}. Use list_categories, or create_category first.")


def acct_id(name_or_id: Any) -> Optional[int]:
    if name_or_id in (None, ""):
        return None
    acc = accounts()
    for a in acc:
        if str(a["id"]) == str(name_or_id) or a["name"].lower() == str(name_or_id).strip().lower():
            return a["id"]
    raise ToolError(f"Unknown account {name_or_id!r}. Known: {', '.join(a['name'] for a in acc)}")


def slim_txn(t: dict) -> dict:
    cmap = {c["id"]: c["name"] for c in categories()}
    return {"id": t["id"], "date": t["date"], "amount": money(t["amount_cents"]), "payee": t["payee"],
            "account_id": t["account_id"], "type": t["type"], "status": t["status"],
            "category": ", ".join(cmap.get(s["category_id"], "Uncategorized") for s in t["splits"]),
            **({"memo": t["memo"]} if t.get("memo") else {}),
            **({"tags": [x["name"] for x in t["tags"]]} if t.get("tags") else {})}


# ------------------------------------------------------------------ tools
TOOLS: Dict[str, dict] = {}


def tool(name: str, desc: str, props: Dict[str, dict], required: List[str] = (), write: bool = False,
         destructive: bool = False):
    def deco(fn: Callable):
        if write and READONLY:
            return fn
        TOOLS[name] = {"fn": fn, "write": write, "def": {
            "name": name, "description": desc,
            "inputSchema": {"type": "object", "properties": props, "required": list(required)},
            "annotations": {"readOnlyHint": not write, "destructiveHint": destructive}}}
        return fn
    return deco


S = {"type": "string"}
N = {"type": "number"}
I = {"type": "integer"}
B = {"type": "boolean"}


@tool("overview", "Start here. Accounts with balances, the payday forecast headline (after-bills and safe-to-spend), "
      "alerts, and how many transactions are uncategorized.", {})
def overview():
    acc = accounts()
    f = http("GET", "/api/forecast")
    unc = http("GET", "/api/transactions", uncategorized="true", limit=1)["total"]
    return {"accounts": [{"id": a["id"], "name": a["name"], "type": a["type"], "balance": money(a["balance_cents"]),
                          "archived": a["is_archived"]} for a in acc],
            "next_paydays": f.get("paydays"), "after_bills": money(f.get("after_bills_cents")),
            "safe_to_spend": money(f.get("safe_to_spend_cents")),
            "alerts": [a.get("message") for a in f.get("alerts", [])], "uncategorized_transactions": unc}


@tool("list_categories", "All categories (name, group, expense/income).", {})
def list_categories():
    _cache.pop("cats", None)
    return [{"id": c["id"], "name": c["name"], "group": c["group"], "kind": c["kind"]} for c in categories()]


@tool("search_transactions", "Find transactions. All filters optional; amounts in dollars (absolute). Returns newest first.",
      {"text": {**S, "description": "full-text search over payee/memo"}, "account": {**S, "description": "name or id"},
       "category": {**S, "description": "name or id"}, "uncategorized": B,
       "start": {**S, "description": "YYYY-MM-DD"}, "end": {**S, "description": "YYYY-MM-DD"},
       "min_amount": N, "max_amount": N, "tag": S, "limit": {**I, "description": "default 50, max 500"}, "offset": I})
def search_transactions(text=None, account=None, category=None, uncategorized=False, start=None, end=None,
                        min_amount=None, max_amount=None, tag=None, limit=50, offset=0):
    r = http("GET", "/api/transactions", q=text, account_id=acct_id(account), category_id=cat_id(category),
             uncategorized="true" if uncategorized else None, start=start, end=end, min_amount=cents(min_amount),
             max_amount=cents(max_amount), tag=tag, limit=min(int(limit or 50), 500), offset=offset or 0)
    return {"total": r["total"], "transactions": [slim_txn(t) for t in r["items"]]}


@tool("spending_summary", "Planned vs actual by category for a period, with income/spent/net totals and 3-month averages.",
      {"period": {"type": "string", "enum": ["pay_period", "month", "quarter", "ytd", "custom"]},
       "offset": {**I, "description": "-1 = previous period"}, "start": S, "end": S})
def spending_summary(period="month", offset=0, start=None, end=None):
    r = http("GET", "/api/budget", preset=period, offset=offset, start=start, end=end)
    return {"label": r["label"], "start": r["start"], "end": r["end"], "fraction_of_period_elapsed": r["pace"],
            "totals": {k.replace("_cents", ""): money(v) for k, v in r["totals"].items()},
            "uncategorized_spending": money(r["uncategorized"]["out_cents"]),
            "categories": [{"name": x["name"], "kind": x["kind"], "budget_per_month": money(x["monthly_cents"]),
                            "planned": money(x["planned_cents"]), "actual": money(x["actual_cents"]),
                            "avg_3mo": money(x["avg_monthly_cents"])} for x in r["rows"]]}


@tool("trends", "6-month analysis computed by Cashflow: income/spending by month, category trends, subscriptions, "
      "price increases, unusual charges, budget pace, forecast.", {})
def trends():
    return http("GET", "/api/ai/stats")


@tool("category_trends", "Spending (or income) per category per month or quarter over a time span, with totals and "
      "averages. The current period is included and marked partial.",
      {"months": {**I, "description": "how far back, default 12, max 60"},
       "interval": {"type": "string", "enum": ["month", "quarter"]},
       "kind": {"type": "string", "enum": ["expense", "income"]},
       "category": {**S, "description": "only this category (name or id)"}})
def category_trends(months=12, interval="month", kind="expense", category=None):
    r = http("GET", "/api/trends", months=months, interval=interval)
    labels = [p["label"] + (" (so far)" if p["partial"] else "") for p in r["periods"]]
    cid = cat_id(category) if category else None
    rows = [x for x in r["categories"] if x["kind"] == kind and (cid is None or x["category_id"] == cid)]
    total = r["spending_total"] if kind == "expense" else r["income_total"]
    return {"periods": labels, "total": dict(zip(labels, map(money, total))),
            "categories": [{"name": x["name"], "avg_per_period_excl_current": money(x["avg_cents"]),
                            "values": dict(zip(labels, map(money, x["values"])))} for x in rows]}


@tool("forecast", "Full payday forecast: periods until the next 2 paydays, upcoming bills and income, daily balances, alerts.", {})
def forecast():
    f = http("GET", "/api/forecast")
    f["days"] = [{"date": d["date"], "spendable_total": money(d["total_cents"]),
                  "events": [f"{e.get('name')}: {money(e.get('amount_cents'))}" for e in d.get("events", [])]}
                 for d in f.get("days", []) if d.get("events")]
    return f


@tool("net_worth", "Net worth now and over time, assets vs liabilities.", {"days": {**I, "description": "history length, default 365"}})
def net_worth(days=365):
    r = http("GET", "/api/networth", days=days)
    pts = r["points"]
    step = max(1, len(pts) // 24)
    return {"now": money(pts[-1]["net_cents"]), "assets": money(pts[-1]["assets_cents"]),
            "liabilities": money(pts[-1]["liabilities_cents"]),
            "history": [{"date": p["date"], "net": money(p["net_cents"])} for p in pts[::step]]}


@tool("list_rules", "Categorization rules (first match by priority wins).", {})
def list_rules():
    return http("GET", "/api/rules")


@tool("list_goals", "Savings goals and sinking funds: balance set aside, monthly amount, target, due date, progress, whether on track. "
      "Set-aside money is never counted as free to spend. A goal marked private shows only its monthly amount.", {})
def list_goals():
    d = http("GET", "/api/goals")
    out = []
    for g in d["goals"]:
        row = {"name": g["name"], "monthly": money(g["monthly_cents"])}
        if not g.get("private"):
            row.update(balance=money(g["balance_cents"]), target=money(g["target_cents"]), due=g.get("due_date"),
                       behind=money(g["behind_cents"]) if g["behind_cents"] else None, progress_pct=g.get("progress_pct"),
                       needed_monthly=money(g.get("needed_monthly_cents")), on_track=g.get("on_track"))
        out.append({k: v for k, v in row.items() if v is not None})
    return {"goals": out, "total_set_aside": money(d["total_balance_cents"]),
            "set_aside_in_spendable_accounts": money(d["reserved_in_spendable_cents"])}


@tool("bill_suggestions", "Recurring bills Cashflow detected in history that aren't set up as bills yet.", {})
def bill_suggestions():
    return http("GET", "/api/bills/suggestions")


@tool("list_bills_and_income", "Configured bills and income schedules.", {})
def list_bills_and_income():
    return {"bills": http("GET", "/api/bills"), "income": http("GET", "/api/income")}


# ---- write tools
@tool("set_category", "Categorize one or more transactions. Split transactions (more than one category) and "
      "transfers are skipped and listed under 'skipped'; use split_transaction to divide or re-divide a transaction "
      "across categories.",
      {"transaction_ids": {"type": "array", "items": I}, "category": {**S, "description": "name or id"}},
      ["transaction_ids", "category"], write=True)
def set_category(transaction_ids, category):
    cid = cat_id(category)
    done, skipped, notes = [], [], []
    for tid in transaction_ids:
        t = http("GET", f"/api/transactions/{tid}")
        if t["type"] == "transfer" or len(t["splits"]) != 1:
            skipped.append(tid)
            if t["type"] != "transfer":
                notes.append(f"#{tid} is split across {len(t['splits'])} categories; use split_transaction to change it")
            continue
        body = {k: t[k] for k in ("account_id", "date", "amount_cents", "payee", "memo", "type", "status")}
        body.update(category_id=cid, tags=[x["name"] for x in t["tags"]])
        http("PUT", f"/api/transactions/{tid}", body)
        done.append(tid)
    return {"updated": done, "skipped": skipped, **({"notes": notes} if notes else {})}


@tool("split_transaction", "Divide one transaction across several categories (replaces any existing split). "
      "Give each split's amount as a positive dollar figure; the amounts must add up to the transaction's total. "
      "Pass a single split to collapse a split transaction back to one category. Transfers can't be split.",
      {"transaction_id": I,
       "splits": {"type": "array", "items": {"type": "object", "properties": {
           "category": {**S, "description": "name or id"}, "amount": {**N, "description": "positive dollars"},
           "memo": S}, "required": ["category", "amount"]}}},
      ["transaction_id", "splits"], write=True)
def split_transaction(transaction_id, splits):
    if not splits:
        raise ToolError("Give at least one split.")
    t = http("GET", f"/api/transactions/{transaction_id}")
    if t["type"] == "transfer":
        raise ToolError("Transfers can't be split; they aren't categorized.")
    parts = []
    for s in splits:
        c = cents(s.get("amount"))
        if c is None or c <= 0:
            raise ToolError("Each split amount must be a positive number of dollars.")
        parts.append((cat_id(s.get("category")), c, s.get("memo")))
    total = abs(t["amount_cents"])
    diff = sum(c for _, c, _ in parts) - total
    if diff:
        raise ToolError(f"Splits add up to {money(total + diff)} but the transaction is {money(total)} "
                        f"({money(abs(diff))} {'over' if diff > 0 else 'short'}).")
    sign = -1 if t["amount_cents"] < 0 else 1
    body = {k: t[k] for k in ("account_id", "date", "amount_cents", "payee", "memo", "type", "status")}
    body.update(tags=[x["name"] for x in t["tags"]],
                splits=[{"category_id": cid, "amount_cents": sign * c, "memo": m} for cid, c, m in parts])
    r = http("PUT", f"/api/transactions/{transaction_id}", body)
    cmap = {c["id"]: c["name"] for c in categories()}
    return {"id": transaction_id, "payee": r["payee"], "total": money(total),
            "splits": [{"category": cmap.get(s["category_id"], "Uncategorized"), "amount": money(abs(s["amount_cents"])),
                        **({"memo": s["memo"]} if s.get("memo") else {})} for s in r["splits"]]}


@tool("create_rule", "Create a categorization rule so future imports are categorized automatically. "
      "Use preview=true first to see what it would match.",
      {"pattern": S, "category": S, "match_type": {"type": "string", "enum": ["contains", "exact", "regex"]},
       "direction": {"type": "string", "enum": ["any", "in", "out"]}, "rename_payee": S,
       "as_transfer": {**B, "description": "mark matches as transfers (no category needed)"},
       "preview": {**B, "description": "only show matches, don't save"},
       "apply_now": {**B, "description": "also categorize existing uncategorized matches (default true)"}},
      ["pattern"], write=True)
def create_rule(pattern, category=None, match_type="contains", direction="any", rename_payee=None,
                preview=False, apply_now=True, as_transfer=False):
    body = {"pattern": pattern, "match_type": match_type, "direction": direction,
            "category_id": None if as_transfer else cat_id(category), "rename_payee": rename_payee or None,
            "set_type": "transfer" if as_transfer else None}
    if preview:
        r = http("POST", "/api/rules/preview", body)
        return {"matching": r["matching"], "would_change": r["would_change"], "sample": [slim_txn(t) for t in r["sample"]]}
    rule = http("POST", "/api/rules", body)
    if apply_now and as_transfer:
        applied = http("POST", f"/api/rules/{rule['id']}/run")["changed"]
    else:
        applied = http("POST", "/api/rules/apply")["changed"] if apply_now else 0
    return {"rule": rule, "categorized_now": applied}


@tool("mark_transfer", "Mark transactions as transfers between your own accounts (e.g. credit card payments, "
      "savings moves) so they are excluded from spending and income. transfer=false undoes it. "
      "For a recurring payee, use create_rule with as_transfer=true instead.",
      {"transaction_ids": {"type": "array", "items": I},
       "transfer": {**B, "description": "default true; false turns them back into income/expense"}},
      ["transaction_ids"], write=True)
def mark_transfer(transaction_ids, transfer=True):
    return http("POST", "/api/transactions/mark-transfer", {"transaction_ids": transaction_ids, "transfer": transfer})


@tool("create_category", "Add a category.", {"name": S, "group": S, "kind": {"type": "string", "enum": ["expense", "income"]},
      "discretionary": B}, ["name"], write=True)
def create_category(name, group=None, kind="expense", discretionary=False):
    _cache.pop("cats", None)
    return http("POST", "/api/categories", {"name": name, "group": group, "kind": kind, "is_discretionary": discretionary})


@tool("add_transaction", "Add a manual transaction. amount: dollars, negative = money out.",
      {"account": S, "date": S, "amount": N, "payee": S, "category": S, "memo": S}, ["account", "date", "amount", "payee"], write=True)
def add_transaction(account, date, amount, payee, category=None, memo=None):
    t = http("POST", "/api/transactions", {"account_id": acct_id(account), "date": date, "amount_cents": cents(amount),
                                           "payee": payee, "category_id": cat_id(category), "memo": memo, "tags": ["claude"]})
    return slim_txn(t)


@tool("set_budget", "Set (or clear with 0) a category's monthly budget in dollars.", {"category": S, "monthly": N},
      ["category", "monthly"], write=True)
def set_budget(category, monthly):
    http("PUT", f"/api/budgets/{cat_id(category)}", {"monthly_cents": cents(monthly) or None})
    return {"ok": True}


@tool("import_file", "Import a bank CSV / OFX / QFX file from this Mac. Defaults to a dry run (preview); pass "
      "commit=true to import. Exports from other finance apps with an Account column need no account: the preview's "
      "'accounts' plan shows, per account name in the file, whether it maps to an existing account or will be created, "
      "its guessed type, and suggested merges (same card under two names). Adjust with account_types / merge / map_to / "
      "skip_accounts, re-preview, then commit with the same options. The file's categories are kept (missing ones created) "
      "and transfers / card payments are marked as transfers.",
      {"path": {**S, "description": "absolute path to the file"},
       "account": {**S, "description": "target account; omit for multi-account files"}, "commit": B,
       "account_types": {"type": "object", "additionalProperties": {"type": "string", "enum": [
           "checking", "savings", "credit", "cash", "loan", "investment"]},
           "description": "file account name -> type for accounts that will be created"},
       "merge": {"type": "object", "additionalProperties": S,
                 "description": "file account name -> another file account name to import into together; '' cancels a suggested merge"},
       "map_to": {"type": "object", "additionalProperties": S,
                  "description": "file account name -> existing Cashflow account (name or id)"},
       "skip_accounts": {"type": "array", "items": S, "description": "file account names not to import"},
       "keep_categories": {**B, "description": "apply the file's categories (default true)"},
       "show_rows": {**I, "description": "preview rows to include (default 10)"},
       "save_profile": {**S, "description": "remember this CSV layout under a name"}}, ["path"], write=True)
def import_file(path, account=None, commit=False, account_types=None, merge=None, map_to=None, skip_accounts=None,
                keep_categories=True, show_rows=10, save_profile=None):
    p = Path(path).expanduser()
    if not p.is_file():
        raise ToolError(f"No file at {p}")
    choices: Dict[str, dict] = {}
    for n, ty in (account_types or {}).items():
        choices.setdefault(n, {})["type"] = ty
    for n, into in (merge or {}).items():
        choices.setdefault(n, {})["merge_into"] = into
    for n, target in (map_to or {}).items():
        choices.setdefault(n, {})["account_id"] = acct_id(target)
    for n in (skip_accounts or []):
        choices.setdefault(n, {})["skip"] = True
    body = {"content": p.read_text(errors="replace"), "filename": p.name, "account_id": acct_id(account),
            "accounts": choices, "use_categories": keep_categories}
    if not commit:
        r = http("POST", "/api/import/preview", body)
        names = {a["id"]: a["name"] for a in accounts()} if r.get("accounts") else {}
        out = {"format": r["format"], "mapping": r["mapping"], "date_range": r["date_range"], "counts": r["counts"],
               "rows_total": len(r["rows"]), "errors": [x for x in r["rows"] if x["error"]][:10],
               "categories": r.get("categories"), "multi_account": r.get("multi_account"),
               "sample_rows": [{k: x[k] for k in ("date", "payee", "amount_cents", "account", "category", "outcome")}
                               for x in r["rows"][:show_rows or 0]]}
        if r.get("accounts"):
            out["accounts"] = [{"name": a["name"], "rows": a["rows"], "dates": a["date_range"],
                                "action": "skip" if a["skip"] else (f"merge into '{a['merge_into']}'" if a["merge_into"]
                                          else f"existing: {names.get(a['account_id'], a['account_id'])}" if a["account_id"]
                                          else "create"),
                                "type": a["type"]} for a in r["accounts"]]
        return out
    if save_profile:
        body["save_profile"] = save_profile
    return http("POST", "/api/import/commit", body)


# ---- schedules, accounts, deletes
FREQ = {"type": "string", "enum": ["once", "weekly", "biweekly", "semimonthly", "monthly", "quarterly", "yearly", "custom_days"]}
SCHED = {
    "frequency": FREQ,
    "next_date": {**S, "description": "YYYY-MM-DD of a real occurrence (the next one, or a recent one)"},
    "day1": {**I, "description": "semimonthly: first day (e.g. 1); monthly: day of month"},
    "day2": {**I, "description": "semimonthly: second day (e.g. 15)"},
    "interval_days": {**I, "description": "custom_days only"},
    "weekend_shift": {"type": "string", "enum": ["before", "after", "none"],
                      "description": "if it lands on a weekend/holiday, move it before (default) or after"},
    "match_payee": {**S, "description": "text that appears in the bank description, so paid occurrences are recognized"},
    "end_date": S,
}


def _sched(frequency, next_date, day1=None, day2=None, interval_days=None, weekend_shift="before",
           match_payee=None, end_date=None) -> dict:
    return {"frequency": frequency, "anchor_date": next_date, "day1": day1, "day2": day2,
            "interval_days": interval_days, "adjust": weekend_shift or "before",
            "match_payee": match_payee or None, "end_date": end_date or None}


def _upsert(path: str, name: str, body: dict) -> dict:
    existing = next((x for x in http("GET", f"/api/{path}") if x["name"].strip().lower() == name.strip().lower()), None)
    out = http("PUT", f"/api/{path}/{existing['id']}", body) if existing else http("POST", f"/api/{path}", body)
    return {"action": "updated" if existing else "created", "id": out["id"], "name": out["name"],
            "amount": money(out["amount_cents"]), "frequency": out["frequency"],
            "next_dates": out.get("next_dates", [])[:4]}


@tool("create_bill", "Add a recurring bill (or update the bill with this name). amount in dollars, positive. "
      "kind=variable for bills whose amount changes (utilities); Cashflow then estimates from history via match_payee.",
      {"name": S, "amount": N, "account": {**S, "description": "account it's paid from (name or id)"},
       "category": S, "kind": {"type": "string", "enum": ["fixed", "variable"]}, **SCHED},
      ["name", "amount", "account", "frequency", "next_date"], write=True)
def create_bill(name, amount, account, frequency, next_date, category=None, kind="fixed", **sched):
    body = {"name": name, "amount_cents": abs(cents(amount)), "account_id": acct_id(account),
            "category_id": cat_id(category), "kind": kind, **_sched(frequency, next_date, **sched)}
    return _upsert("bills", name, body)


@tool("set_pay_schedule", "Create or update a paycheck / income schedule by name (e.g. 'My pay', 'Wife's pay'). "
      "amount: typical take-home in dollars. estimate: fixed, or conservative / average to learn from past deposits.",
      {"name": S, "amount": N, "account": {**S, "description": "account it's deposited to"}, "owner": S,
       "estimate": {"type": "string", "enum": ["fixed", "conservative", "average"]}, "category": S,
       "active": {**B, "description": "false to pause it"}, **SCHED},
      ["name", "amount", "account", "frequency", "next_date"], write=True)
def set_pay_schedule(name, amount, account, frequency, next_date, owner=None, estimate="fixed", category=None,
                     active=True, **sched):
    body = {"name": name, "amount_cents": abs(cents(amount)), "account_id": acct_id(account), "owner": owner,
            "estimate": estimate, "category_id": cat_id(category), "active": active,
            **_sched(frequency, next_date, **sched)}
    return _upsert("income", name, body)


@tool("create_account", "Add an account. Credit cards and loans: give balance as the amount owed (positive); it's stored negative.",
      {"name": S, "type": {"type": "string", "enum": ["checking", "savings", "credit", "cash", "loan", "investment"]},
       "balance": {**N, "description": "current balance in dollars (default 0)"}, "institution": S,
       "role": {"type": "string", "enum": ["spendable", "reserve", "none"],
                "description": "spendable = counts toward safe-to-spend (default for checking/cash); reserve = savings"},
       "min_buffer": {**N, "description": "keep at least this much in it (dollars)"},
       "statement_close_day": I, "payment_due_day": I,
       "pay_from_account": {**S, "description": "credit cards: account the statement is paid from"}},
      ["name", "type"], write=True)
def create_account(name, type, balance=0, institution=None, role=None, min_buffer=0, statement_close_day=None,
                   payment_due_day=None, pay_from_account=None):
    bal = cents(balance or 0)
    if type in ("credit", "loan"):
        bal = -abs(bal)
    role = role or {"checking": "spendable", "cash": "spendable", "savings": "reserve"}.get(type, "none")
    a = http("POST", "/api/accounts", {"name": name, "type": type, "role": role, "institution": institution,
                                       "opening_balance_cents": bal, "min_buffer_cents": cents(min_buffer or 0),
                                       "statement_close_day": statement_close_day, "payment_due_day": payment_due_day,
                                       "pay_from_account_id": acct_id(pay_from_account)})
    return {"id": a["id"], "name": a["name"], "type": a["type"], "role": a["role"], "balance": money(a["balance_cents"])}


@tool("delete_transaction", "Permanently delete transactions by id (both legs of a transfer). Confirm with the user first; "
      "returns what was deleted. A bank re-import would bring a deleted bank transaction back.",
      {"transaction_ids": {"type": "array", "items": I}}, ["transaction_ids"], write=True, destructive=True)
def delete_transaction(transaction_ids):
    deleted, missing = [], []
    for tid in transaction_ids:
        try:
            t = http("GET", f"/api/transactions/{tid}")
        except ToolError:
            missing.append(tid)
            continue
        http("DELETE", f"/api/transactions/{tid}")
        deleted.append(slim_txn(t))
    return {"deleted": deleted, "not_found": missing}


# ------------------------------------------------------------------ JSON-RPC over stdio
def handle(msg: dict) -> Optional[dict]:
    mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
    if mid is None:
        return None  # notification
    if method == "initialize":
        result = {"protocolVersion": params.get("protocolVersion", PROTOCOL),
                  "capabilities": {"tools": {}}, "serverInfo": {"name": "cashflow", "version": "1.0"},
                  "instructions": "Personal budgeting data for one household. Call overview first. Amounts are dollars. "
                                  "Prefer rules over one-off set_category for repeat payees. import_file previews unless commit=true."}
    elif method == "ping":
        result = {}
    elif method == "tools/list":
        result = {"tools": [t["def"] for t in TOOLS.values()]}
    elif method == "tools/call":
        t = TOOLS.get(params.get("name"))
        if not t:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32602, "message": f"unknown tool {params.get('name')}"}}
        try:
            out = t["fn"](**(params.get("arguments") or {}))
            result = {"content": [{"type": "text", "text": json.dumps(out, default=str, indent=1)}]}
        except (ToolError, TypeError, ValueError) as e:
            result = {"content": [{"type": "text", "text": str(e)}], "isError": True}
    else:
        return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {method}"}}
    return {"jsonrpc": "2.0", "id": mid, "result": result}


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        reply = handle(msg)
        if reply is not None:
            sys.stdout.write(json.dumps(reply, default=str) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
