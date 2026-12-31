import datetime as dt

from app import budget, networth

D = dt.date


def cats(c):
    return {x["name"]: x["id"] for x in c.get("/api/categories").json()}


def acct(c, name="Checking", type="checking", opening=0):
    return c.post("/api/accounts", json={"name": name, "type": type, "opening_balance_cents": opening}).json()["id"]


def tx(c, a, d, amt, cat=None, payee="x"):
    r = c.post("/api/transactions", json={"account_id": a, "date": d, "amount_cents": amt, "payee": payee, "category_id": cat})
    assert r.status_code == 201, r.text


# ------------------------------------------------------------- budget
def test_month_factor():
    assert budget.month_factor(D(2026, 12, 1), D(2026, 12, 31)) == 1
    assert round(budget.month_factor(D(2026, 10, 1), D(2026, 12, 31)), 6) == 3
    assert round(budget.month_factor(D(2026, 12, 4), D(2026, 12, 17)), 4) == round(14 / 31, 4)
    # pay period spanning two months
    assert round(budget.month_factor(D(2026, 11, 27), D(2026, 12, 10)), 4) == round(4 / 30 + 10 / 31, 4)


def test_budget_month_planned_vs_actual(client):
    a = acct(client)
    k = cats(client)
    client.put(f"/api/budgets/{k['Groceries']}", json={"monthly_cents": 600_00})
    tx(client, a, "2026-12-03", -120_00, k["Groceries"])
    tx(client, a, "2026-12-10", -80_00, k["Groceries"])
    tx(client, a, "2026-12-11", 15_00, k["Groceries"], "refund")      # refund reduces spending
    tx(client, a, "2026-12-05", 2000_00, k["Paycheck"])
    tx(client, a, "2026-12-06", -40_00)                               # uncategorized
    tx(client, a, "2026-11-20", -999_00, k["Groceries"])              # other month
    r = client.get("/api/budget", params={"preset": "month", "today": "2026-12-14"}).json()
    g = next(x for x in r["rows"] if x["name"] == "Groceries")
    assert (g["planned_cents"], g["actual_cents"], g["remaining_cents"]) == (600_00, 185_00, 415_00)
    assert r["label"] == "December 2026" and abs(r["pace"] - 14 / 31) < 1e-3
    assert r["uncategorized"] == {"out_cents": 40_00, "in_cents": 0}
    assert r["totals"]["income_cents"] == 2000_00 and r["totals"]["spent_cents"] == 225_00


def test_transfers_excluded_and_avg_and_fill(client):
    a = acct(client)
    b = acct(client, "Savings", "savings")
    k = cats(client)
    client.post("/api/transfers", json={"from_account_id": a, "to_account_id": b, "amount_cents": 500_00, "date": "2026-12-02"})
    for mth, amt in ((9, 90_00), (10, 100_00), (11, 113_00)):
        tx(client, a, f"2026-{mth:02d}-15", -amt, k["Dining Out"])
    r = client.get("/api/budget", params={"preset": "month", "today": "2026-12-14"}).json()
    assert r["totals"]["spent_cents"] == 0
    d = next(x for x in r["rows"] if x["name"] == "Dining Out")
    assert d["avg_monthly_cents"] == 101_00 and d["planned_cents"] is None
    assert client.post("/api/budgets/fill", params={"today": "2026-12-14"}).json() == {"created": 1}
    r = client.get("/api/budget", params={"preset": "month", "today": "2026-12-14"}).json()
    assert next(x for x in r["rows"] if x["name"] == "Dining Out")["monthly_cents"] == 105_00  # rounded up to $5
    client.put(f"/api/budgets/{k['Dining Out']}", json={"monthly_cents": None})
    r = client.get("/api/budget", params={"preset": "month", "today": "2026-12-14"}).json()
    assert next(x for x in r["rows"] if x["name"] == "Dining Out")["monthly_cents"] is None


def test_pay_period_preset_and_offset(client):
    a = acct(client)
    client.post("/api/income", json={"name": "Pay", "account_id": a, "amount_cents": 1, "frequency": "biweekly",
                                     "anchor_date": "2026-12-04", "adjust": "none"})
    r = client.get("/api/budget", params={"preset": "pay_period", "today": "2026-12-14"}).json()
    assert (r["start"], r["end"]) == ("2026-12-04", "2026-12-17")
    r = client.get("/api/budget", params={"preset": "pay_period", "today": "2026-12-14", "offset": -1}).json()
    assert (r["start"], r["end"]) == ("2026-11-20", "2026-12-03")


def test_other_presets(client):
    g = lambda **p: client.get("/api/budget", params={"today": "2026-12-14", **p}).json()
    assert (g(preset="quarter")["start"], g(preset="quarter")["end"]) == ("2026-10-01", "2026-12-31")
    assert (g(preset="ytd")["start"], g(preset="ytd")["end"]) == ("2026-01-01", "2026-12-14")
    assert g(preset="month", offset=-1)["label"] == "November 2026"
    # no pay schedule -> pay period falls back to month
    assert g(preset="pay_period")["label"] == "December 2026"
    assert client.get("/api/budget", params={"preset": "custom", "start": "2026-12-10", "end": "2026-12-01"}).status_code == 422


# ------------------------------------------------------------- net worth
def test_networth_from_ledger(client):
    today = dt.date.today()
    a = acct(client, opening=1000_00)
    card = acct(client, "Visa", "credit")
    d = lambda n: str(today - dt.timedelta(days=n))
    tx(client, a, d(30), -100_00)
    tx(client, a, d(10), 500_00)
    tx(client, card, d(20), -250_00)
    r = client.get("/api/networth", params={"days": 40, "interval": "day"}).json()
    pts = {p["date"]: p for p in r["points"]}
    last = r["points"][-1]
    assert (last["assets_cents"], last["liabilities_cents"], last["net_cents"]) == (1400_00, 250_00, 1150_00)
    assert pts[d(25)]["net_cents"] == 900_00             # card had nothing owed yet
    assert pts[d(15)]["net_cents"] == 900_00 - 250_00
    assert pts[d(35)]["net_cents"] == 1000_00            # before first txn: the opening balance


def test_investment_value_changes_are_dated(client, monkeypatch):
    """Balance updates without transactions shouldn't rewrite history."""
    from app.db import SessionLocal
    inv = acct(client, "Brokerage", "investment")
    today = dt.date.today()
    client.post(f"/api/accounts/{inv}/balance", json={"balance_cents": 10_000_00, "date": str(today - dt.timedelta(days=60))})
    client.post(f"/api/accounts/{inv}/balance", json={"balance_cents": 11_000_00, "date": str(today - dt.timedelta(days=30))})
    client.post(f"/api/accounts/{inv}/balance", json={"balance_cents": 12_500_00})
    r = client.get("/api/networth", params={"days": 90, "interval": "day"}).json()
    by = {p["date"]: p["net_cents"] for p in r["points"]}
    assert by[str(today - dt.timedelta(days=45))] == 10_000_00
    assert by[str(today - dt.timedelta(days=10))] == 11_000_00
    assert by[str(today)] == 12_500_00
    assert by[str(today - dt.timedelta(days=80))] == 10_000_00  # before tracking: earliest known value
    assert client.get("/api/accounts").json()[0]["balance_cents"] == 12_500_00


def test_backdated_import_shows_in_history_after_snapshots(client):
    from app.db import SessionLocal
    today = dt.date.today()
    a = acct(client, opening=500_00)
    tx(client, a, str(today - dt.timedelta(days=20)), -10_00)
    with SessionLocal() as s:  # simulate a snapshot recorded 15 days ago
        networth.record_snapshots(s, today - dt.timedelta(days=15))
    tx(client, a, str(today - dt.timedelta(days=18)), -90_00)  # imported later, dated earlier
    r = client.get("/api/networth", params={"days": 30, "interval": "day"}).json()
    by = {p["date"]: p["net_cents"] for p in r["points"]}
    assert by[str(today - dt.timedelta(days=16))] == 400_00
    assert by[str(today)] == 400_00


def test_pay_period_follows_primary_earner(client):
    a = acct(client)
    client.post("/api/income", json={"name": "Me", "account_id": a, "amount_cents": 2000_00, "frequency": "biweekly",
                                     "anchor_date": "2026-12-04", "adjust": "none"})
    client.post("/api/income", json={"name": "Wife", "account_id": a, "amount_cents": 1400_00, "frequency": "semimonthly",
                                     "day1": 1, "day2": 15, "anchor_date": "2026-01-01", "adjust": "none"})
    r = client.get("/api/budget", params={"preset": "pay_period", "today": "2026-12-14"}).json()
    assert (r["start"], r["end"]) == ("2026-12-04", "2026-12-17") and r["label"].startswith("Me:")


def test_opening_date_zeroes_earlier_history(client):
    today = dt.date.today()
    a = client.post("/api/accounts", json={"name": "New card", "type": "checking", "opening_balance_cents": 50_00,
                                           "opening_date": str(today - dt.timedelta(days=5))}).json()["id"]
    by = {p["date"]: p["net_cents"] for p in client.get("/api/networth", params={"days": 10, "interval": "day"}).json()["points"]}
    assert by[str(today - dt.timedelta(days=6))] == 0 and by[str(today - dt.timedelta(days=5))] == 50_00


def test_trends_by_month(client):
    a = acct(client)
    k = cats(client)
    tx(client, a, "2026-10-05", -100_00, k["Groceries"])
    tx(client, a, "2026-11-05", -150_00, k["Groceries"])
    tx(client, a, "2026-11-09", 20_00, k["Groceries"], "refund")
    tx(client, a, "2026-12-02", -30_00, k["Groceries"])
    tx(client, a, "2026-11-01", 3000_00, k["Paycheck"])
    tx(client, a, "2026-11-03", -12_00)
    r = client.get("/api/trends", params={"months": 3, "today": "2026-12-14"}).json()
    assert [p["label"] for p in r["periods"]] == ["Oct 2026", "Nov 2026", "Dec 2026"] and r["periods"][-1]["partial"]
    g = next(x for x in r["categories"] if x["name"] == "Groceries")
    assert g["values"] == [100_00, 130_00, 30_00] and g["avg_cents"] == 115_00     # avg skips partial month
    assert next(x for x in r["categories"] if x["name"] == "Uncategorized")["values"] == [0, 12_00, 0]
    r6 = client.get("/api/trends", params={"months": 6, "today": "2026-12-14"}).json()
    assert r6["first_index"] == 3 and next(x for x in r6["categories"] if x["name"] == "Groceries")["avg_cents"] == 115_00
    assert r["spending_total"] == [100_00, 142_00, 30_00] and r["income_total"][1] == 3000_00
    q = client.get("/api/trends", params={"months": 12, "interval": "quarter", "today": "2026-12-14"}).json()
    assert q["periods"][-1]["label"] == "Q4 2026" and len(q["periods"]) == 4
