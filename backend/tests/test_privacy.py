import datetime as dt

from app import auth

R = {"x-test-remote": "1"}
P2 = {"x-cashflow-viewer": "p2"}  # the Mac's chat/MCP helper acting for person 2


def setup(c):
    mine = c.post("/api/accounts", json={"name": "Visa 1234", "type": "credit", "owner": "p1"}).json()["id"]
    hers = c.post("/api/accounts", json={"name": "Her Checking 9876", "type": "checking", "owner": "p2"}).json()["id"]
    joint = c.post("/api/accounts", json={"name": "Joint", "type": "checking"}).json()["id"]
    cat = {x["name"]: x["id"] for x in c.get("/api/categories").json()}
    d = str(dt.date.today())
    ids = {}
    for key, acct, payee, amt in (("mine", mine, "SECRET CLINIC", -4500), ("hers", hers, "GIFT SHOP SURPRISE", -3000), ("joint", joint, "Costco", -9000)):
        r = c.post("/api/transactions", headers=P2 if key == "hers" else None, json={"account_id": acct, "date": d, "amount_cents": amt, "payee": payee,
                                              "memo": "memo " + key, "category_id": cat["Groceries"] if "Groceries" in cat else None})
        assert r.status_code == 201, r.text
        ids[key] = r.json()["id"]
    return mine, hers, joint, ids


def test_other_persons_transactions_are_summary_only(client):
    mine, hers, joint, ids = setup(client)
    # p1 (the Mac) sees own + shared in full, hers redacted
    rows = {t["id"]: t for t in client.get("/api/transactions").json()["items"]}
    assert rows[ids["mine"]]["payee"] == "SECRET CLINIC" and rows[ids["mine"]]["memo"] == "memo mine"
    assert rows[ids["joint"]]["payee"] == "Costco"
    h = rows[ids["hers"]]
    assert h["payee"] == "Private" and h["memo"] is None and h["amount_cents"] == -3000 and h["splits"][0]["memo"] is None
    # and the reverse for p2
    rows = {t["id"]: t for t in client.get("/api/transactions", headers=P2).json()["items"]}
    assert rows[ids["mine"]]["payee"] == "Private" and rows[ids["hers"]]["payee"] == "GIFT SHOP SURPRISE"
    assert rows[ids["joint"]]["payee"] == "Costco"
    assert client.get(f"/api/transactions/{ids['hers']}").json()["payee"] == "Private"


def test_search_cannot_probe_hidden_payees(client):
    _, _, _, ids = setup(client)
    assert client.get("/api/transactions", params={"q": "gift"}).json()["total"] == 0       # p1 can't find hers by name
    assert client.get("/api/transactions", params={"q": "gift"}, headers=P2).json()["total"] == 1
    assert client.get("/api/transactions", params={"q": "memo hers"}).json()["total"] == 0
    csv = client.get("/api/export/transactions").text
    assert "GIFT SHOP" not in csv and "Her Checking" not in csv and "SECRET CLINIC" in csv
    assert "SECRET CLINIC" not in client.get("/api/export/transactions", headers=P2).text
    pay = [p["payee"] for p in client.get("/api/payees/recent").json()]
    assert "GIFT SHOP SURPRISE" not in pay and "Costco" in pay


def test_account_names_masked_but_balances_visible(client):
    mine, hers, joint, _ = setup(client)
    accts = {a["id"]: a for a in client.get("/api/accounts").json()}
    assert accts[hers]["name"] == "Wife's checking account" and accts[hers]["balance_cents"] == -3000
    assert accts[mine]["name"] == "Visa 1234" and accts[joint]["name"] == "Joint"
    accts = {a["id"]: a for a in client.get("/api/accounts", headers=P2).json()}
    assert accts[mine]["name"] == "Husband's credit account"
    nw = client.get("/api/networth").json()["accounts"]
    assert all("Her Checking" not in a["name"] for a in nw)


def test_cannot_edit_the_other_persons_data(client):
    mine, hers, joint, ids = setup(client)
    body = {"account_id": hers, "date": str(dt.date.today()), "amount_cents": -1, "payee": "x"}
    assert client.post("/api/transactions", json=body).status_code == 403
    assert client.put(f"/api/transactions/{ids['hers']}", json=body).status_code == 403
    assert client.delete(f"/api/transactions/{ids['hers']}").status_code == 403
    assert client.post(f"/api/accounts/{hers}/balance", json={"balance_cents": 5}).status_code == 403
    assert client.post("/api/transactions", json={**body, "account_id": mine}).status_code == 201


def test_bills_forecast_and_suggestions_mask_names(client):
    mine, hers, joint, _ = setup(client)
    r = client.post("/api/bills", headers=P2, json={"name": "Therapy Co", "account_id": hers, "amount_cents": 8000, "frequency": "monthly",
                                    "anchor_date": str(dt.date.today() + dt.timedelta(days=5)),
                                    "day1": (dt.date.today() + dt.timedelta(days=5)).day, "match_payee": "therapy"})
    assert r.status_code == 201, r.text
    names = [b["name"] for b in client.get("/api/bills").json()]
    assert names == ["Private bill"]
    assert [b["name"] for b in client.get("/api/bills", headers=P2).json()] == ["Therapy Co"]
    assert "Therapy" not in str(client.get("/api/forecast").json())
    assert "Therapy" in str(client.get("/api/forecast", headers=P2).json())


def test_ai_stats_leave_out_hidden_payees(client):
    from app import ai_review
    from app.db import SessionLocal
    mine, hers, joint, _ = setup(client)
    with SessionLocal() as s:
        st1 = str(ai_review.stats(s, viewer="p1"))
        st2 = str(ai_review.stats(s, viewer="p2"))
    assert "GIFT SHOP" not in st1 and "SECRET CLINIC" not in st2


def test_only_owner_changes_ownership(client):
    mine, hers, joint, _ = setup(client)
    body = {"name": "Joint", "type": "checking", "owner": "p2"}
    assert client.put(f"/api/accounts/{joint}", json=body, headers=P2).status_code == 200   # p2 may claim a shared account for herself
    body = {"name": "x", "type": "checking", "owner": "p1"}
    assert client.put(f"/api/accounts/{joint}", json=body, headers=P2).status_code == 403   # ...but can't hand it to p1


def test_two_passcodes_identify_the_person(client):
    assert client.put("/api/auth/passcode", json={"passcode": "1111", "who": "p1"}).status_code == 204
    assert client.put("/api/auth/passcode", json={"passcode": "2222", "who": "p2"}).status_code == 204
    assert client.put("/api/auth/passcode", json={"passcode": "2222", "who": "p1"}).status_code == 422   # must differ
    mine, hers, joint, ids = setup(client)
    client.post("/api/auth/login", json={"passcode": "2222"}, headers=R)
    st = client.get("/api/auth/status", headers=R).json()
    assert st["who"] == "p2"
    assert client.get(f"/api/transactions/{ids['mine']}", headers=R).json()["payee"] == "Private"
    assert client.get(f"/api/transactions/{ids['hers']}", headers=R).json()["payee"] == "GIFT SHOP SURPRISE"
    # a remote device can't claim to be someone else by sending the helper header
    r = client.get(f"/api/transactions/{ids['mine']}", headers={**R, **{"x-cashflow-viewer": "p1"}})
    assert r.json()["payee"] == "Private"
    # p2 can't change p1's passcode
    assert client.put("/api/auth/passcode", json={"passcode": "9999", "who": "p1"}, headers=R).status_code == 403
    client.cookies.clear()
    client.post("/api/auth/login", json={"passcode": "1111"}, headers=R)
    assert client.get("/api/auth/status", headers=R).json()["who"] == "p1"
    assert client.get(f"/api/transactions/{ids['hers']}", headers=R).json()["payee"] == "Private"
    # changing hers signs out only her
    client.put("/api/auth/passcode", json={"passcode": "3333", "who": "p2"})
    assert client.get("/api/accounts", headers=R).status_code == 200
