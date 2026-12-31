"""SimpleFIN connect + sync against a fake bridge (httpx.MockTransport)."""
import base64
import datetime as dt

import httpx
import pytest

from app import simplefin as sf

TODAY = dt.date.today()


def ts(days_ago: int) -> int:
    d = TODAY - dt.timedelta(days=days_ago)
    return int(dt.datetime(d.year, d.month, d.day, 12).timestamp())


class Bridge:
    def __init__(self):
        self.claimed = False
        self.calls = []
        self.accounts = {
            "chk": {"id": "chk", "name": "Everyday Checking", "currency": "USD", "balance": "1000.00",
                    "available-balance": "990.00", "balance-date": ts(0), "org": {"name": "Big Bank"},
                    "transactions": []},
            "cc": {"id": "cc", "name": "Rewards Visa", "currency": "USD", "balance": "-250.00",
                   "balance-date": ts(0), "org": {"name": "Big Bank"}, "transactions": []},
        }
        self.denied = False

    def tx(self, acct, id, days_ago, amount, desc, pending=False):
        self.accounts[acct]["transactions"] = [t for t in self.accounts[acct]["transactions"] if t["id"] != id]
        self.accounts[acct]["transactions"].append({
            "id": id, "posted": 0 if pending else ts(days_ago), "transacted_at": ts(days_ago),
            "amount": amount, "description": desc, "pending": pending})

    def drop(self, acct, id):
        self.accounts[acct]["transactions"] = [t for t in self.accounts[acct]["transactions"] if t["id"] != id]

    def handler(self, req: httpx.Request):
        self.calls.append(req)
        if req.url.path == "/claim/abc":
            if self.claimed:
                return httpx.Response(403)
            self.claimed = True
            return httpx.Response(200, text="https://user:pw@bridge.test/simplefin")
        if req.url.path == "/simplefin/accounts":
            assert req.headers["authorization"] == "Basic " + base64.b64encode(b"user:pw").decode()
            if self.denied:
                return httpx.Response(403)
            q = req.url.params
            start = int(q.get("start-date", 0))
            end = int(q.get("end-date", 2**40))
            out = []
            for a in self.accounts.values():
                a2 = {k: v for k, v in a.items() if k != "transactions"}
                if q.get("balances-only") != "1":
                    a2["transactions"] = [t for t in a["transactions"]
                                          if start <= (t["posted"] or t["transacted_at"]) < end]
                out.append(a2)
            return httpx.Response(200, json={"errors": [], "accounts": out})
        return httpx.Response(404)


TOKEN = base64.b64encode(b"https://bridge.test/claim/abc").decode()


@pytest.fixture()
def bridge(monkeypatch):
    b = Bridge()
    monkeypatch.setattr(sf, "transport_factory", lambda: httpx.MockTransport(b.handler))
    return b


def connect_and_link(client, bridge):
    c = client.post("/api/simplefin", json={"setup_token": TOKEN, "history_days": 90}).json()
    ras = {a["remote_id"]: a for a in c["accounts"]}
    assert ras["cc"]["suggested_type"] == "credit"
    client.post(f"/api/simplefin/accounts/{ras['chk']['id']}", json={"action": "create"})
    return c["id"], ras


def sync(client, cid):
    r = client.post(f"/api/simplefin/{cid}/sync").json()
    assert r["status"] in ("ok", "warn"), r
    return r


def txns(client):
    return client.get("/api/transactions", params={"limit": 500}).json()["items"]


def test_connect_stores_encrypted_and_token_is_single_use(client, bridge):
    cid, ras = connect_and_link(client, bridge)
    from app.db import SessionLocal
    from app import models as m
    with SessionLocal() as s:
        enc = s.get(m.SimplefinConnection, cid).access_url_enc
    assert "user:pw" not in enc and "bridge.test" not in enc
    r = client.post("/api/simplefin", json={"setup_token": TOKEN})
    assert r.status_code == 400 and "already used" in r.json()["detail"]
    assert client.post("/api/simplefin", json={"setup_token": "not base64!!"}).status_code in (400, 422)


def test_initial_sync_backfills_in_chunks_and_matches_balance(client, bridge):
    bridge.tx("chk", "t1", 80, "2000.00", "ACME PAYROLL")
    bridge.tx("chk", "t2", 30, "-64.12", "TRADER JOE'S #552")
    bridge.tx("chk", "t3", 1, "-12.00", "COFFEE", pending=True)
    cat = {c["name"]: c["id"] for c in client.get("/api/categories").json()}
    client.post("/api/rules", json={"pattern": "trader joe", "category_id": cat["Groceries"]})
    cid, _ = connect_and_link(client, bridge)
    r = sync(client, cid)
    assert r["added"] == 3
    gets = [c for c in bridge.calls if c.url.path.endswith("/accounts") and "start-date" in c.url.params]
    assert len(gets) >= 2  # 90 days in <=45-day chunks
    rows = {t["payee"]: t for t in txns(client)}
    assert rows["TRADER JOE'S #552"]["splits"][0]["category_id"] == cat["Groceries"]
    assert rows["COFFEE"]["status"] == "pending"
    acct = [a for a in client.get("/api/accounts").json() if a["name"] == "Everyday Checking"][0]
    assert acct["posted_balance_cents"] == 1000_00
    assert acct["balance_cents"] == 1000_00 - 12_00


def test_resync_is_idempotent(client, bridge):
    bridge.tx("chk", "t1", 5, "-20.00", "SHELL")
    cid, _ = connect_and_link(client, bridge)
    sync(client, cid)
    r = sync(client, cid)
    assert (r["added"], r["updated"]) == (0, 0)
    assert len(txns(client)) == 1


def test_pending_to_posted_same_id_keeps_category(client, bridge):
    bridge.tx("chk", "p1", 2, "-40.00", "RESTAURANT", pending=True)
    cid, _ = connect_and_link(client, bridge)
    sync(client, cid)
    t = txns(client)[0]
    cat = {c["name"]: c["id"] for c in client.get("/api/categories").json()}["Dining Out"]
    client.put(f"/api/transactions/{t['id']}", json={"account_id": t["account_id"], "date": t["date"],
               "amount_cents": t["amount_cents"], "payee": "Thai place", "category_id": cat, "status": "pending"})
    bridge.tx("chk", "p1", 1, "-48.00", "RESTAURANT")  # tip added, now posted
    r = sync(client, cid)
    rows = txns(client)
    assert len(rows) == 1 and r["updated"] == 1
    assert rows[0]["status"] == "posted" and rows[0]["amount_cents"] == -48_00
    assert rows[0]["payee"] == "Thai place" and rows[0]["splits"][0]["category_id"] == cat


def test_pending_to_posted_new_id_no_double_count(client, bridge):
    bridge.tx("chk", "pend-9", 3, "-25.00", "GAS STATION 123", pending=True)
    cid, _ = connect_and_link(client, bridge)
    sync(client, cid)
    bridge.drop("chk", "pend-9")
    bridge.tx("chk", "post-77", 2, "-25.00", "GAS STATION 123 SPRINGFIELD")
    sync(client, cid)
    rows = txns(client)
    assert len(rows) == 1 and rows[0]["status"] == "posted"


def test_vanished_pending_is_removed(client, bridge):
    bridge.tx("chk", "hold", 2, "-100.00", "HOTEL HOLD", pending=True)
    cid, _ = connect_and_link(client, bridge)
    sync(client, cid)
    bridge.drop("chk", "hold")
    assert sync(client, cid)["removed"] == 1
    assert txns(client) == []


def test_manual_entry_is_adopted_not_duplicated(client, bridge):
    cid, ras = connect_and_link(client, bridge)
    acct = client.get("/api/accounts").json()[0]
    client.post("/api/transactions", json={"account_id": acct["id"], "date": str(TODAY - dt.timedelta(days=2)),
                                           "amount_cents": -84_12, "payee": "Trader Joe's"})
    bridge.tx("chk", "b1", 1, "-84.12", "TRADER JOE'S #552")
    r = sync(client, cid)
    rows = txns(client)
    assert r["matched"] == 1 and len(rows) == 1 and rows[0]["source"] == "simplefin"
    assert rows[0]["payee"] == "Trader Joe's"  # your name kept


def test_uncertain_duplicate_goes_to_review(client, bridge):
    cid, _ = connect_and_link(client, bridge)
    acct = client.get("/api/accounts").json()[0]
    for p in ("Lunch", "Snacks"):  # two manual rows with the same amount -> ambiguous
        client.post("/api/transactions", json={"account_id": acct["id"], "date": str(TODAY - dt.timedelta(days=6)),
                                               "amount_cents": -10_00, "payee": p})
    bridge.tx("chk", "b1", 1, "-10.00", "SQ *CAFE")
    r = sync(client, cid)
    assert r["flagged"] == 1
    q = client.get("/api/review").json()
    assert len(q) == 1
    client.post(f"/api/review/{q[0]['id']}", json={"action": "merge"})
    assert client.get("/api/review").json() == [] and len(txns(client)) == 2


def test_revoked_access_reports_error(client, bridge):
    cid, _ = connect_and_link(client, bridge)
    bridge.denied = True
    r = client.post(f"/api/simplefin/{cid}/sync").json()
    assert r["status"] == "error" and "reconnect" in r["message"]
    conn = client.get("/api/simplefin").json()[0]
    assert conn["last_status"] == "error"


def test_link_existing_and_conflict(client, bridge):
    a = client.post("/api/accounts", json={"name": "My Visa", "type": "credit", "role": "none"}).json()
    c = client.post("/api/simplefin", json={"setup_token": TOKEN}).json()
    ras = {x["remote_id"]: x for x in c["accounts"]}
    assert client.post(f"/api/simplefin/accounts/{ras['cc']['id']}", json={"action": "link", "account_id": a["id"]}).status_code == 200
    assert client.post(f"/api/simplefin/accounts/{ras['chk']['id']}", json={"action": "link", "account_id": a["id"]}).status_code == 409
    bridge.tx("cc", "c1", 3, "-250.00", "AMAZON")
    sync(client, c["id"])
    visa = [x for x in client.get("/api/accounts").json() if x["id"] == a["id"]][0]
    assert visa["balance_cents"] == -250_00


def test_bank_reissues_posted_id(client, bridge):
    """Demo bridge (and some banks) re-key the same posted txn; don't import it twice."""
    bridge.tx("chk", "1797199200", 1, "-98.81", "Grocery store")
    bridge.tx("chk", "x2", 1, "-98.81", "Grocery store")  # a genuine 2nd identical purchase
    cid, _ = connect_and_link(client, bridge)
    sync(client, cid)
    bridge.drop("chk", "1797199200")
    bridge.tx("chk", "1797202800", 1, "-98.81", "Grocery store")
    r = sync(client, cid)
    assert (r["added"], r["updated"]) == (0, 1)
    assert len(txns(client)) == 2  # both genuine purchases survive
