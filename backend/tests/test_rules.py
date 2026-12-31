def setup(c):
    a = c.post("/api/accounts", json={"name": "Checking", "type": "checking"}).json()
    cats = {x["name"]: x["id"] for x in c.get("/api/categories").json()}
    return a["id"], cats


def add(c, a, payee, amt=-10_00, **kw):
    r = c.post("/api/transactions", json={"account_id": a, "date": "2026-12-01", "amount_cents": amt, "payee": payee, **kw})
    assert r.status_code == 201, r.text
    return r.json()


def rule(c, **kw):
    r = c.post("/api/rules", json=kw)
    assert r.status_code == 201, r.text
    return r.json()


def test_rule_applies_to_new_manual_entry(client):
    a, cats = setup(client)
    rule(client, pattern="trader joe", category_id=cats["Groceries"])
    t = add(client, a, "TRADER JOE'S #552")
    assert t["splits"][0]["category_id"] == cats["Groceries"]


def test_rule_never_overrides_user_choice(client):
    a, cats = setup(client)
    rule(client, pattern="amazon", category_id=cats["Shopping"])
    t = add(client, a, "AMAZON MKTP", category_id=cats["Groceries"])
    assert t["splits"][0]["category_id"] == cats["Groceries"]


def test_priority_and_conditions(client):
    a, cats = setup(client)
    rule(client, pattern="shell", category_id=cats["Gas"], priority=50, max_cents=80_00)
    rule(client, pattern="shell", category_id=cats["Groceries"], priority=60)  # big = convenience store run
    assert add(client, a, "SHELL OIL 123", -45_00)["splits"][0]["category_id"] == cats["Gas"]
    assert add(client, a, "SHELL OIL 123", -95_00)["splits"][0]["category_id"] == cats["Groceries"]


def test_regex_direction_and_transfer(client):
    a, cats = setup(client)
    rule(client, match_type="regex", pattern=r"^(CHASE|CITI) (CARD )?PAYMENT", direction="out", set_type="transfer")
    rule(client, pattern="acme", direction="in", category_id=cats["Paycheck"], rename_payee="ACME Payroll", add_tag="Work")
    t = add(client, a, "CHASE CARD PAYMENT 0042", -300_00)
    assert t["type"] == "transfer" and t["splits"][0]["category_id"] is None
    p = add(client, a, "ACME CORP DIRDEP 1234", 2000_00)
    assert p["payee"] == "ACME Payroll" and p["tags"][0]["name"] == "work"
    assert add(client, a, "ACME CORP refund?", -5_00)["splits"][0]["category_id"] is None


def test_bad_regex_rejected(client):
    setup(client)
    assert client.post("/api/rules", json={"match_type": "regex", "pattern": "(", "add_tag": "x"}).status_code == 422
    assert client.post("/api/rules", json={"pattern": "x"}).status_code == 422  # no action


def test_preview_and_apply_existing(client):
    a, cats = setup(client)
    add(client, a, "NETFLIX.COM")
    add(client, a, "Netflix", category_id=cats["Entertainment"])
    add(client, a, "Spotify")
    pv = client.post("/api/rules/preview", json={"pattern": "netflix", "category_id": cats["Subscriptions"]}).json()
    assert pv["matching"] == 2 and pv["would_change"] == 1
    rule(client, pattern="netflix", category_id=cats["Subscriptions"])
    assert client.post("/api/rules/apply").json()["changed"] == 1
    rows = client.get("/api/transactions", params={"q": "netflix"}).json()["items"]
    assert sorted(r["splits"][0]["category_id"] for r in rows) == sorted([cats["Subscriptions"], cats["Entertainment"]])


def test_full_text_search(client):
    a, _ = setup(client)
    add(client, a, "TRADER JOE'S #552", memo="party snacks")
    add(client, a, "Joe's Pizza")
    add(client, a, "Shell")
    g = lambda q: client.get("/api/transactions", params={"q": q}).json()["total"]
    assert g("tra jo") == 1     # prefix on every word
    assert g("joe") == 2
    assert g("snack") == 1      # memo
    assert g("%%") == 3 or g("%%") == 0  # punctuation-only doesn't crash
    t = client.get("/api/transactions", params={"q": "shell"}).json()["items"][0]
    client.put(f"/api/transactions/{t['id']}", json={"account_id": a, "date": "2026-12-01", "amount_cents": -10_00, "payee": "Exxon"})
    assert g("shell") == 0 and g("exxon") == 1  # index follows edits
