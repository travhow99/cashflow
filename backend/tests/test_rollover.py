import datetime as dt

from tests.test_reports import acct, cats, tx

D = dt.date
TODAY = "2026-12-14"


def setup(client, rollover_from="2026-09-01", monthly=500_00, rollover=True):
    a = acct(client)
    k = cats(client)
    body = {"monthly_cents": monthly}
    if rollover:
        body.update(rollover=True, rollover_from=rollover_from)
    assert client.put(f"/api/budgets/{k['Groceries']}", json=body).status_code == 204
    return a, k


def row(client, name="Groceries", **params):
    p = {"preset": "month", "today": TODAY, **params}
    r = client.get("/api/budget", params=p).json()
    return next(x for x in r["rows"] if x["name"] == name), r


def test_carry_across_months_with_overspend(client):
    a, k = setup(client)
    tx(client, a, "2026-09-10", -400_00, k["Groceries"])   # +100
    tx(client, a, "2026-10-10", -650_00, k["Groceries"])   # -150
    tx(client, a, "2026-11-10", -450_00, k["Groceries"])   # +50
    tx(client, a, "2026-12-03", -100_00, k["Groceries"])
    g, r = row(client)
    assert g["rollover"] and g["rollover_applied"] and g["carry_in_cents"] == 0
    assert g["available_cents"] == 500_00      # 100 - 150 + 50 nets to zero
    tx(client, a, "2026-11-12", -30_00, k["Groceries"])    # Nov now +20 -> total -30
    g, r = row(client)
    assert g["carry_in_cents"] == -30_00
    assert g["available_cents"] == 470_00 and g["remaining_cents"] == 370_00
    assert r["totals"]["carry_in_cents"] == -30_00


def test_january_reset(client):
    a, k = setup(client, rollover_from="2025-10-01")
    tx(client, a, "2025-12-10", -100_00, k["Groceries"])
    tx(client, a, "2026-01-10", -200_00, k["Groceries"])
    # January: nothing carried from December
    g, _ = row(client, today="2026-01-15")
    assert g["carry_in_cents"] == 0 and g["remaining_cents"] == 300_00
    # February carries only January (+300), not Oct-Dec 2025
    g, _ = row(client, today="2026-02-15")
    assert g["carry_in_cents"] == 300_00 and g["remaining_cents"] == 800_00


def test_start_month_respected(client):
    a, k = setup(client, rollover_from="2026-11-01")
    tx(client, a, "2026-09-10", -900_00, k["Groceries"])   # before start: ignored
    tx(client, a, "2026-10-10", -900_00, k["Groceries"])
    tx(client, a, "2026-11-10", -100_00, k["Groceries"])
    g, _ = row(client)
    assert g["carry_in_cents"] == 400_00
    g, _ = row(client, today="2026-11-20")      # never carries from the current month / earlier than start
    assert g["carry_in_cents"] == 0


def test_toggle_on_sets_this_month_and_off_clears(client):
    a, k = setup(client, rollover=False)
    g, _ = row(client)
    assert g["rollover"] is False and g["carry_in_cents"] == 0 and g["rollover_applied"] is False
    this_month = dt.date.today().replace(day=1)
    client.put(f"/api/budgets/{k['Groceries']}", json={"monthly_cents": 500_00, "rollover": True})
    g, _ = row(client)
    assert g["rollover"] and g["rollover_from"] == str(this_month)
    client.put(f"/api/budgets/{k['Groceries']}", json={"monthly_cents": 600_00})   # unchanged when omitted
    g, _ = row(client)
    assert g["rollover"] and g["monthly_cents"] == 600_00
    client.put(f"/api/budgets/{k['Groceries']}", json={"monthly_cents": 600_00, "rollover": False})
    g, _ = row(client)
    assert not g["rollover"] and g["rollover_from"] is None
    # future backdate rejected, mid-month normalised
    fut = (this_month + dt.timedelta(days=40)).isoformat()
    assert client.put(f"/api/budgets/{k['Groceries']}", json={"monthly_cents": 600_00, "rollover": True, "rollover_from": fut}).status_code == 422
    client.put(f"/api/budgets/{k['Groceries']}", json={"monthly_cents": 600_00, "rollover": True, "rollover_from": "2026-03-17"})
    g, _ = row(client)
    assert g["rollover_from"] == "2026-03-01"


def test_delete_budget_drops_rollover(client):
    a, k = setup(client)
    client.put(f"/api/budgets/{k['Groceries']}", json={"monthly_cents": None})
    client.put(f"/api/budgets/{k['Groceries']}", json={"monthly_cents": 100_00})
    g, _ = row(client)
    assert not g["rollover"]


def test_non_month_aligned_not_applied(client):
    a, k = setup(client)
    tx(client, a, "2026-10-10", -100_00, k["Groceries"])
    g, r = row(client, preset="custom", start="2026-12-05", end="2026-12-18")
    assert g["rollover"] and g["rollover_applied"] is False
    assert g["carry_in_cents"] == 400_00 + 500_00 + 500_00   # Sep (unspent), Oct (+400), Nov (+500)
    assert g["remaining_cents"] == g["planned_cents"] - g["actual_cents"]
    assert g["available_cents"] == g["planned_cents"]
    assert r["totals"]["carry_in_cents"] == 0


def test_quarter_and_year_views_apply(client):
    a, k = setup(client, rollover_from="2026-01-01")
    tx(client, a, "2026-01-10", -100_00, k["Groceries"])
    g, _ = row(client, preset="year")
    assert g["rollover_applied"] and g["carry_in_cents"] == 0     # starts in January
    g, _ = row(client, preset="quarter")                          # Q4: Jan..Sep carried
    assert g["rollover_applied"] and g["carry_in_cents"] == 9 * 500_00 - 100_00


def test_refunds_net(client):
    a, k = setup(client, rollover_from="2026-11-01")
    tx(client, a, "2026-11-05", -300_00, k["Groceries"])
    tx(client, a, "2026-11-20", 50_00, k["Groceries"], "refund")
    g, _ = row(client)
    assert g["carry_in_cents"] == 500_00 - 250_00


def test_transfers_excluded(client):
    a, k = setup(client, rollover_from="2026-11-01")
    tx(client, a, "2026-11-05", -100_00, k["Groceries"])
    b = acct(client, "Savings", "savings")
    assert client.post("/api/transfers", json={"from_account_id": a, "to_account_id": b, "amount_cents": 300_00, "date": "2026-11-06"}).status_code < 300
    g, _ = row(client)
    assert g["carry_in_cents"] == 400_00


def test_income_and_unbudgeted_rows_unaffected(client):
    a, k = setup(client)
    tx(client, a, "2026-12-05", 2000_00, k["Paycheck"])
    tx(client, a, "2026-12-06", -20_00, k["Dining Out"] if "Dining Out" in k else k["Groceries"])
    r = client.get("/api/budget", params={"preset": "month", "today": TODAY}).json()
    p = next(x for x in r["rows"] if x["name"] == "Paycheck")
    assert "rollover" not in p and "carry_in_cents" not in p
    for x in r["rows"]:
        if x["kind"] == "expense" and x["name"] != "Groceries":
            assert x["rollover"] is False and x["carry_in_cents"] == 0 and x["remaining_cents"] == (
                None if x["planned_cents"] is None else x["planned_cents"] - x["actual_cents"])


def test_rollover_off_identical(client):
    a, k = setup(client, rollover=False)
    tx(client, a, "2026-11-10", -100_00, k["Groceries"])
    tx(client, a, "2026-12-10", -120_00, k["Groceries"])
    g, r = row(client)
    assert (g["planned_cents"], g["actual_cents"], g["remaining_cents"], g["available_cents"]) == (500_00, 120_00, 380_00, 500_00)
    assert r["totals"]["carry_in_cents"] == 0
