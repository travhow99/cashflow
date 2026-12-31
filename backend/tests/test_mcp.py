import json

import pytest

from app import mcp_server as mcp


@pytest.fixture()
def wired(client, monkeypatch):
    def http(method, path, body=None, **params):
        q = {k: v for k, v in params.items() if v is not None and v != ""}
        r = client.request(method, path, json=body, params=q)
        if r.status_code >= 400:
            raise mcp.ToolError(f"Cashflow API {r.status_code}: {r.json().get('detail')}")
        return r.json() if r.content else None
    monkeypatch.setattr(mcp, "http", http)
    mcp._cache.clear()
    return client


def call(_tool, **args):
    r = mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": _tool, "arguments": args}})
    res = r["result"]
    return res.get("isError", False), res["content"][0]["text"]


def test_protocol():
    init = mcp.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}})
    assert init["result"]["serverInfo"]["name"] == "cashflow"
    assert mcp.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    names = [t["name"] for t in mcp.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]]
    assert "overview" in names and "import_file" in names
    assert "error" in mcp.handle({"jsonrpc": "2.0", "id": 3, "method": "bogus"})


def test_import_categorize_rule_flow(wired, tmp_path):
    wired.post("/api/accounts", json={"name": "Checking", "type": "checking", "opening_balance_cents": 0})
    f = tmp_path / "bank.csv"
    f.write_text("Date,Description,Amount\n12/01/2026,SHELL OIL 1,-30.00\n12/05/2026,SHELL OIL 2,-31.00\n")
    err, out = call("import_file", path=str(f), account="checking")
    assert not err and json.loads(out)["rows_total"] == 2                       # preview only
    assert json.loads(call("overview")[1])["uncategorized_transactions"] == 0
    assert json.loads(call("import_file", path=str(f), account="Checking", commit=True)[1])["added"] == 2
    found = json.loads(call("search_transactions", uncategorized=True)[1])
    assert found["total"] == 2
    r = json.loads(call("create_rule", pattern="shell oil", category="Gas")[1])
    assert r["categorized_now"] == 2
    assert json.loads(call("search_transactions", category="gas")[1])["total"] == 2
    err, msg = call("set_category", transaction_ids=[1], category="Nope")
    assert err and "Unknown category" in msg
    t = json.loads(call("add_transaction", account="Checking", date="2026-12-06", amount=-4.5, payee="Cafe", category="Dining Out")[1])
    assert t["amount"] == "-$4.50" and t["tags"] == ["claude"]


def test_import_file_account_options(wired, tmp_path):
    f = tmp_path / "export.csv"
    f.write_text("Date,Account,Description,Category,Amount\n2026-01-02,Card A,Shop,Groceries,-20\n"
                 "2026-01-03,Mystery,Thing,Groceries,-5\n2026-01-04,Old,X,Groceries,-1\n")
    out = json.loads(call("import_file", path=str(f), account_types={"Mystery": "credit"}, merge={"Card A": "Mystery"},
                          skip_accounts=["Old"])[1])
    plan = {a["name"]: a for a in out["accounts"]}
    assert plan["Card A"]["action"] == "merge into 'Mystery'" and plan["Mystery"]["type"] == "credit"
    assert plan["Old"]["action"] == "skip"
    r = json.loads(call("import_file", path=str(f), account_types={"Mystery": "credit"}, merge={"Card A": "Mystery"},
                        skip_accounts=["Old"], commit=True)[1])
    assert r["added"] == 2 and r["accounts_created"] == ["Mystery"]


def test_accounts_bills_pay_delete(wired):
    r = json.loads(call("create_account", name="Checking", type="checking", balance=1200)[1])
    assert (r["role"], r["balance"]) == ("spendable", "$1,200.00")
    card = json.loads(call("create_account", name="Visa", type="credit", balance=450, pay_from_account="Checking",
                           statement_close_day=5, payment_due_day=28)[1])
    assert card["balance"] == "-$450.00"
    b = json.loads(call("create_bill", name="Rent", amount=1500, account="checking", frequency="monthly",
                        next_date="2027-01-01", day1=1, category="Mortgage/Rent")[1])
    assert b["action"] == "created" and b["next_dates"]
    b2 = json.loads(call("create_bill", name="rent", amount=1550, account="Checking", frequency="monthly", next_date="2027-01-01")[1])
    assert b2["action"] == "updated" and b2["amount"] == "$1,550.00" and len(wired.get("/api/bills").json()) == 1
    p = json.loads(call("set_pay_schedule", name="My pay", amount=2100, account="Checking", frequency="biweekly",
                        next_date="2027-01-08", owner="me")[1])
    assert p["action"] == "created"
    p2 = json.loads(call("set_pay_schedule", name="Wife pay", amount=1800, account="Checking", frequency="semimonthly",
                         next_date="2027-01-15", day1=15, day2=30)[1])
    assert p2["frequency"] == "semimonthly" and len(wired.get("/api/income").json()) == 2
    t = json.loads(call("add_transaction", account="Checking", date="2026-12-06", amount=-4.5, payee="Cafe")[1])
    d = json.loads(call("delete_transaction", transaction_ids=[t["id"], 99999])[1])
    assert d["deleted"][0]["payee"] == "Cafe" and d["not_found"] == [99999]
    err, msg = call("create_bill", name="X", amount=5, account="Nope", frequency="monthly", next_date="2027-01-01")
    assert err and "Unknown account" in msg
    tools = {t["name"]: t for t in mcp.handle({"jsonrpc": "2.0", "id": 9, "method": "tools/list"})["result"]["tools"]}
    assert tools["delete_transaction"]["annotations"]["destructiveHint"] is True


def test_category_trends_tool(wired):
    call("create_account", name="Checking", type="checking")
    call("add_transaction", account="Checking", date="2026-11-03", amount=-40, payee="Kroger", category="Groceries")
    r = json.loads(call("category_trends", months=3, category="Groceries")[1])
    assert len(r["periods"]) == 3 and r["categories"][0]["name"] == "Groceries"
    assert "$40.00" in r["categories"][0]["values"].values()


def test_mark_transfer_and_transfer_rule(wired):
    acct = wired.post("/api/accounts", json={"name": "Chk", "type": "checking", "opening_balance_cents": 0}).json()["id"]
    ids = [wired.post("/api/transactions", json={"account_id": acct, "date": "2026-11-0%d" % i,
           "amount_cents": -5000, "payee": "CHASE CARD AUTOPAY"}).json()["id"] for i in (1, 2)]
    t = lambda i: wired.get(f"/api/transactions/{i}").json()["type"]
    err, out = call("mark_transfer", transaction_ids=[ids[0]])
    assert not err and json.loads(out)["changed"] == [ids[0]] and t(ids[0]) == "transfer"
    call("mark_transfer", transaction_ids=[ids[0]], transfer=False)
    assert t(ids[0]) == "expense"
    err, out = call("create_rule", pattern="card autopay", as_transfer=True)
    assert not err, out
    assert json.loads(out)["categorized_now"] == 2 and t(ids[0]) == t(ids[1]) == "transfer"
