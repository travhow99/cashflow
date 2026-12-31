import importlib
import json

from app import mcp_server as mcp
from tests.test_mcp import call, wired  # noqa: F401


def mk(client, amount, payee="Costco"):
    acct = client.post("/api/accounts", json={"name": "Chk", "type": "checking", "opening_balance_cents": 0}).json()["id"]
    return client.post("/api/transactions", json={"account_id": acct, "date": "2026-12-01", "amount_cents": amount,
                                                  "payee": payee, "memo": "bulk", "tags": ["x"]}).json()["id"]


def test_split_expense(wired):
    tid = mk(wired, -10000)
    err, out = call("split_transaction", transaction_id=tid, splits=[
        {"category": "Groceries", "amount": 60.25}, {"category": "Dining Out", "amount": 39.75, "memo": "lunch"}])
    assert not err, out
    r = json.loads(out)
    assert [(s["category"], s["amount"]) for s in r["splits"]] == [("Groceries", "$60.25"), ("Dining Out", "$39.75")]
    t = wired.get(f"/api/transactions/{tid}").json()
    assert sorted(s["amount_cents"] for s in t["splits"]) == [-6025, -3975]
    assert (t["payee"], t["memo"], t["status"], [x["name"] for x in t["tags"]]) == ("Costco", "bulk", "posted", ["x"])
    err, out = call("set_category", transaction_ids=[tid], category="Groceries")
    assert json.loads(out)["skipped"] == [tid] and "split_transaction" in json.loads(out)["notes"][0]
    err, out = call("split_transaction", transaction_id=tid, splits=[{"category": "Groceries", "amount": 100}])
    assert not err and len(wired.get(f"/api/transactions/{tid}").json()["splits"]) == 1


def test_split_income_sign(wired):
    tid = mk(wired, 5000, "Refund")
    err, out = call("split_transaction", transaction_id=tid, splits=[
        {"category": "Groceries", "amount": 20}, {"category": "Dining Out", "amount": 30}])
    assert not err, out
    assert sorted(s["amount_cents"] for s in wired.get(f"/api/transactions/{tid}").json()["splits"]) == [2000, 3000]


def test_split_mismatch(wired):
    tid = mk(wired, -10000)
    err, msg = call("split_transaction", transaction_id=tid, splits=[
        {"category": "Groceries", "amount": 60}, {"category": "Dining Out", "amount": 30}])
    assert err and "$100.00" in msg and "$90.00" in msg and "$10.00 short" in msg
    err, msg = call("split_transaction", transaction_id=tid, splits=[{"category": "Groceries", "amount": 101}])
    assert err and "$1.00 over" in msg


def test_split_transfer_refused(wired):
    tid = mk(wired, -10000)
    call("mark_transfer", transaction_ids=[tid])
    err, msg = call("split_transaction", transaction_id=tid, splits=[{"category": "Groceries", "amount": 100}])
    assert err and "Transfers" in msg


def test_split_hidden_in_readonly(monkeypatch):
    assert "split_transaction" in mcp.TOOLS
    monkeypatch.setenv("CASHFLOW_MCP_READONLY", "1")
    try:
        ro = importlib.reload(mcp)
        assert "split_transaction" not in ro.TOOLS
    finally:
        monkeypatch.delenv("CASHFLOW_MCP_READONLY")
        importlib.reload(mcp)
