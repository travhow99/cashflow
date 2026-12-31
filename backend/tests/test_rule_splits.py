from test_rules import add, rule, setup


def sp(cats, a=70, b=30, n1="Groceries", n2="Shopping"):
    return [{"category_id": cats[n1], "percent": a}, {"category_id": cats[n2], "percent": b}]


def test_validation(client):
    a, cats = setup(client)
    r = client.post("/api/rules", json={"pattern": "x", "splits": sp(cats, 70, 20)})
    assert r.status_code == 422
    r = client.post("/api/rules", json={"pattern": "x", "splits": [{"category_id": 99999, "percent": 50}, {"category_id": cats["Gas"], "percent": 50}]})
    assert r.status_code == 422
    r = client.post("/api/rules", json={"pattern": "x", "splits": [{"category_id": cats["Gas"], "percent": 100}]})
    assert r.status_code == 422


def test_auto_split_rounding_and_out_shape(client):
    a, cats = setup(client)
    out = rule(client, pattern="costco", splits=sp(cats))
    assert out["splits"] == sp(cats) and out["category_id"] == cats["Groceries"]
    assert client.get("/api/rules").json()[0]["splits"] == sp(cats)
    t = add(client, a, "COSTCO #1", -10_01)
    got = [(x["category_id"], x["amount_cents"]) for x in t["splits"]]
    assert got == [(cats["Groceries"], -7_01), (cats["Shopping"], -3_00)]
    assert sum(x[1] for x in got) == -10_01


def test_positive_amount(client):
    a, cats = setup(client)
    rule(client, pattern="costco", splits=sp(cats, 33, 67))
    t = add(client, a, "COSTCO REFUND", 10_01)
    amts = sorted(x["amount_cents"] for x in t["splits"])
    assert sum(amts) == 10_01 and all(x > 0 for x in amts)


def test_run_rule_and_no_transfer(client):
    a, cats = setup(client)
    t = add(client, a, "COSTCO", -100_00, category_id=cats["Gas"])
    assert len(t["splits"]) == 1
    r = rule(client, pattern="costco", splits=sp(cats))
    assert client.post(f"/api/rules/{r['id']}/run").json()["changed"] == 1
    got = client.get("/api/transactions").json()
    ts = got["items"] if isinstance(got, dict) else got
    assert sorted(x["amount_cents"] for x in ts[0]["splits"]) == [-70_00, -30_00]
    rule(client, pattern="cardpay", set_type="transfer", priority=1, splits=sp(cats))
    tr = add(client, a, "CARDPAY", -5_00)
    assert len(tr["splits"]) == 1 and tr["splits"][0]["category_id"] is None


def test_single_category_unchanged(client):
    a, cats = setup(client)
    out = rule(client, pattern="shell", category_id=cats["Gas"])
    assert out["splits"] is None
    t = add(client, a, "SHELL", -20_00)
    assert len(t["splits"]) == 1 and t["splits"][0]["category_id"] == cats["Gas"]
