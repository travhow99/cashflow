"""Recurring-bill detection: app/detect.py + /api/bills/suggestions."""
import datetime as dt

from app.detect import normalize_payee

TODAY = "2026-12-14"


def mk(c, path, body):
    r = c.post(path, json=body)
    assert r.status_code == 201, r.text
    return r.json()


def acct(c, name="Checking"):
    return mk(c, "/api/accounts", {"name": name, "type": "checking", "opening_balance_cents": 5000_00})["id"]


def txn(c, a, d, amt, payee, **kw):
    return mk(c, "/api/transactions", {"account_id": a, "date": str(d), "amount_cents": amt,
                                       "payee": payee, "status": "posted", **kw})


def monthly(year_months, day):
    return [dt.date(y, mo, day) for y, mo in year_months]


MONTHS = [(2026, mo) for mo in range(6, 13)]  # Jun..Dec 2026


def sugg(c, **kw):
    r = c.get("/api/bills/suggestions", params={"today": TODAY, **kw})
    assert r.status_code == 200, r.text
    return {x["key"]: x for x in r.json()}


def test_normalize():
    assert normalize_payee("NETFLIX.COM 866-579") == "netflix.com"
    assert normalize_payee("Netflix.com") == "netflix.com"
    assert normalize_payee("CITY ELECTRIC CO 0423") == "city electric co"
    assert normalize_payee("SPOTIFY*AB12CD #4471 NY") == "spotify ny"


def test_monthly_fixed_varied_payees(client):
    a = acct(client)
    raws = ["NETFLIX.COM 866-579", "Netflix.com", "NETFLIX.COM 866-579-1234", "netflix.com"]
    for i, d in enumerate(monthly(MONTHS, 5)):
        txn(client, a, d, -1599, raws[i % len(raws)])
    s = sugg(client)["netflix.com"]
    assert s["frequency"] == "monthly" and s["day1"] == 5 and s["kind"] == "fixed"
    assert s["amount_cents"] == 1599 and s["occurrences"] == 7 and s["account_id"] == a
    assert s["match_payee"] == "netflix.com" and s["name"] == "Netflix.com"
    assert s["next_date"] == "2027-01-05" and s["confidence"] > 0.8
    assert len(s["samples"]) == 6 and s["samples"][0]["date"] == "2026-12-05"


def test_monthly_variable_electric_with_category(client):
    a = acct(client)
    cat = client.get("/api/categories").json()[0]["id"]
    for d, amt in zip(monthly(MONTHS, 8), [80_00, 95_00, 130_00, 140_00, 90_00, 100_00, 120_00]):
        txn(client, a, d, -amt, "CITY ELECTRIC CO 0423", category_id=cat)
    s = sugg(client)["city electric co"]
    assert s["kind"] == "variable" and s["amount_cents"] == round((90_00 + 100_00 + 120_00) / 3)
    assert s["category_id"] == cat and s["match_payee"] == "city electric co"


def test_biweekly_and_yearly(client):
    a = acct(client)
    start = dt.date(2026, 8, 7)
    for i in range(9):
        txn(client, a, start + dt.timedelta(days=14 * i), -45_00, "DAYCARE CENTER")
    for y in (2024, 2025, 2026):
        txn(client, a, dt.date(y, 3, 2), -139_00, "AMAZON PRIME*RT55 ANNUAL")
    s = sugg(client)
    assert s["daycare center"]["frequency"] == "biweekly"
    assert s["daycare center"]["next_date"] == str(start + dt.timedelta(days=14 * 9))
    # Mar 2024 is outside the 15-month window -> only 2 hits, so check with a longer history below
    assert "amazon prime annual" not in s


def test_yearly(client):
    a = acct(client)
    for d in ("2023-12-01", "2024-12-01", "2025-12-01"):
        txn(client, a, d, -99_00, "DOMAIN REGISTRAR")
    r = client.get("/api/bills/suggestions", params={"today": TODAY})
    # first payment is outside the ~26-month lookback: only 2 inside -> not suggested
    assert all(x["key"] != "domain registrar" for x in r.json())


def test_yearly_inside_window(client, monkeypatch):
    from app import detect
    a = acct(client)
    for d in ("2024-12-01", "2025-11-30", "2026-12-01"):
        txn(client, a, d, -99_00, "DOMAIN REGISTRAR")
    s = sugg(client)["domain registrar"]
    assert s["frequency"] == "yearly" and s["day1"] == 1 and s["next_date"] == "2027-12-01"


def test_irregular_and_too_few_not_detected(client):
    a = acct(client)
    for d in ("2026-06-01", "2026-06-09", "2026-07-30", "2026-08-02", "2026-10-15", "2026-12-01"):
        txn(client, a, d, -25_00, "CORNER CAFE")
    for d in monthly(MONTHS[-2:], 3):
        txn(client, a, d, -10_00, "GYM CLUB")
    s = sugg(client)
    assert "corner cafe" not in s and "gym club" not in s


def test_transfers_and_income_ignored(client):
    a, b = acct(client), acct(client, "Savings")
    for d in monthly(MONTHS, 1):
        txn(client, a, d, 2000_00, "ACME PAYROLL")
        r = client.post("/api/transfers", json={"from_account_id": a, "to_account_id": b, "date": str(d),
                                                "amount_cents": 100_00, "payee": "SAVINGS SWEEP"})
        assert r.status_code == 201, r.text
    assert sugg(client) == {}


def test_covered_by_existing_bill_and_dismissed(client):
    a = acct(client)
    for d in monthly(MONTHS, 5):
        txn(client, a, d, -1599, "NETFLIX.COM 866-579")
        txn(client, a, d, -50_00, "INTERNET PROVIDER")
    mk(client, "/api/bills", {"name": "TV", "account_id": a, "amount_cents": 1599, "frequency": "monthly",
                              "day1": 5, "anchor_date": "2026-01-05", "match_payee": "netflix"})
    s = sugg(client)
    assert "netflix.com" not in s and "internet provider" in s
    r = client.post("/api/bills/suggestions/dismiss", json={"key": "internet provider", "account_id": a})
    assert r.status_code == 204
    assert sugg(client) == {}


def test_stale_excluded(client):
    a = acct(client)
    for mo in range(2, 9):  # Feb..Aug 2026, nothing since
        txn(client, a, dt.date(2026, mo, 10), -12_99, "HULU 877-824")
    assert "hulu" not in sugg(client)
    s = sugg(client, include_stale=True)["hulu"]
    assert s["stale"] is True


def test_accept_creates_bill_in_forecast(client):
    a = acct(client)
    for d in monthly(MONTHS, 20):
        txn(client, a, d, -1599, "Netflix.com")
    s = sugg(client)["netflix.com"]
    body = {k: s[k] for k in ("name", "account_id", "frequency", "day1", "anchor_date", "amount_cents",
                              "kind", "match_payee", "category_id")}
    body.update(key=s["key"], name="Netflix")
    r = client.post("/api/bills/suggestions/accept", json=body)
    assert r.status_code == 201, r.text
    assert [b["name"] for b in client.get("/api/bills").json()] == ["Netflix"]
    assert sugg(client) == {}
    mk(client, "/api/income", {"name": "Pay", "account_id": a, "amount_cents": 1_00,
                               "frequency": "monthly", "day1": 30, "anchor_date": "2026-01-30"})
    f = client.get("/api/forecast", params={"today": TODAY, "allowance_cents": 0}).json()
    ev = [(e["date"], e["amount_cents"]) for d in f["days"] for e in d["events"] if e["label"] == "Netflix"]
    assert ("2026-12-18", -1599) in ev  # Dec 20 is Sunday -> Friday 18


def test_discretionary_category_not_suggested(client):
    a = acct(client)
    groceries = next(c["id"] for c in client.get("/api/categories").json() if c["name"] == "Groceries")
    for i in range(8):
        d = (dt.date.fromisoformat(TODAY) - dt.timedelta(days=7 * i + 1)).isoformat()
        client.post("/api/transactions", json={"account_id": a, "date": d, "amount_cents": -120_00,
                                               "payee": "KROGER #12", "category_id": groceries})
    assert "kroger" not in sugg(client)
