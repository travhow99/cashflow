def mk_acct(c, name="Checking", type="checking", opening=100_00, **kw):
    r = c.post("/api/accounts", json={"name": name, "type": type,
                                      "opening_balance_cents": opening, **kw})
    assert r.status_code == 201, r.text
    return r.json()


def cat_id(c, name):
    return next(x["id"] for x in c.get("/api/categories").json() if x["name"] == name)


def test_seeded_categories(client):
    names = [c["name"] for c in client.get("/api/categories").json()]
    assert "Groceries" in names and "Paycheck" in names


def test_balance_counts_posted_and_pending_not_scheduled(client):
    a = mk_acct(client)
    for amt, status in ((-20_00, "posted"), (-5_00, "pending"), (-50_00, "scheduled"), (300_00, "posted")):
        r = client.post("/api/transactions", json={
            "account_id": a["id"], "date": "2026-12-01", "amount_cents": amt, "status": status})
        assert r.status_code == 201, r.text
    acct = client.get("/api/accounts").json()[0]
    assert acct["posted_balance_cents"] == 100_00 - 20_00 + 300_00
    assert acct["balance_cents"] == 100_00 - 20_00 - 5_00 + 300_00


def test_type_inferred_and_single_split(client):
    a = mk_acct(client)
    t = client.post("/api/transactions", json={
        "account_id": a["id"], "date": "2026-12-02", "amount_cents": -42_10,
        "payee": "Trader Joe's", "category_id": cat_id(client, "Groceries"), "tags": ["Weekly"]}).json()
    assert t["type"] == "expense"
    assert len(t["splits"]) == 1 and t["splits"][0]["amount_cents"] == -42_10
    assert t["tags"][0]["name"] == "weekly"


def test_splits_must_sum(client):
    a = mk_acct(client)
    bad = client.post("/api/transactions", json={
        "account_id": a["id"], "date": "2026-12-02", "amount_cents": -100_00,
        "splits": [{"amount_cents": -60_00}, {"amount_cents": -30_00}]})
    assert bad.status_code == 422
    ok = client.post("/api/transactions", json={
        "account_id": a["id"], "date": "2026-12-02", "amount_cents": -100_00,
        "splits": [{"amount_cents": -60_00, "category_id": cat_id(client, "Groceries")},
                   {"amount_cents": -40_00, "category_id": cat_id(client, "Shopping")}]})
    assert ok.status_code == 201
    assert client.get("/api/transactions", params={"category_id": cat_id(client, "Shopping")}).json()["total"] == 1


def test_transfer_creates_linked_legs_and_deletes_together(client):
    chk = mk_acct(client, "Checking")
    sav = mk_acct(client, "Savings", "savings", opening=0, role="reserve")
    legs = client.post("/api/transfers", json={
        "from_account_id": chk["id"], "to_account_id": sav["id"],
        "amount_cents": 25_00, "date": "2026-12-03"}).json()
    assert {l["amount_cents"] for l in legs} == {-25_00, 25_00}
    assert legs[0]["transfer_group_id"] == legs[1]["transfer_group_id"]
    bals = {a["name"]: a["balance_cents"] for a in client.get("/api/accounts").json()}
    assert bals == {"Checking": 75_00, "Savings": 25_00}
    # transfers are excluded from uncategorized queue
    assert client.get("/api/transactions", params={"uncategorized": True}).json()["total"] == 0
    assert client.delete(f"/api/transactions/{legs[0]['id']}").status_code == 204
    assert client.get("/api/transactions").json()["total"] == 0


def test_filters_and_export(client):
    a = mk_acct(client)
    for payee, amt, d in (("Shell", -40_00, "2026-11-20"), ("Kroger", -120_00, "2026-12-01"),
                          ("ACME Payroll", 2000_00, "2026-12-05")):
        client.post("/api/transactions", json={"account_id": a["id"], "date": d,
                                               "amount_cents": amt, "payee": payee})
    g = lambda **p: client.get("/api/transactions", params=p).json()["total"]
    assert g(q="kro") == 1
    assert g(start="2026-12-01") == 2
    assert g(min_amount=100_00) == 2
    assert g(type="income") == 1
    csv = client.get("/api/export/transactions", params={"q": "shell"}).text
    assert "Shell" in csv and "Kroger" not in csv
    assert client.get("/api/export/transactions", params={"format": "json"}).json()[0]["payee"] == "Shell"


def test_cannot_delete_account_with_transactions(client):
    a = mk_acct(client)
    client.post("/api/transactions", json={"account_id": a["id"], "date": "2026-12-01", "amount_cents": -1})
    assert client.delete(f"/api/accounts/{a['id']}").status_code == 409
