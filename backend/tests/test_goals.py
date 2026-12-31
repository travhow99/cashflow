import datetime as dt

from app import goals, models as m
from app.db import SessionLocal
from tests.test_forecast_service import acct, fc, mk

P2 = {"x-cashflow-viewer": "p2"}
TODAY = dt.date(2026, 12, 14)


def goal(c, a, headers=None, **kw):
    body = {"name": "Emergency fund", "account_id": a["id"], "monthly_cents": 0, **kw}
    r = c.post("/api/goals", json=body, headers=headers)
    assert r.status_code == 201, r.text
    return r.json()


def backdate(gid, last="2026-08"):
    with SessionLocal() as s:
        g = s.get(m.Goal, gid)
        g.last_contrib_month, g.created_at, g.balance_cents, g.behind_cents = last, dt.datetime(2026, 8, 5), 0, 0
        s.query(m.GoalEntry).filter(m.GoalEntry.goal_id == gid).delete()   # creating it already ran this month's set-aside: start clean
        s.commit()


def accrue(today=TODAY):
    with SessionLocal() as s:
        return goals.accrue(s, today)


def test_set_aside_money_is_not_free_to_spend(client):
    chk = acct(client, "Checking", opening=1000_00)
    assert fc(client)["safe_to_spend_cents"] == 1000_00
    g = goal(client, chk, initial_balance_cents=300_00)
    f = fc(client)
    assert f["safe_to_spend_cents"] == 700_00 and f["after_bills_cents"] == 700_00 and f["reserved_cents"] == 300_00
    client.delete(f"/api/goals/{g['id']}")
    assert fc(client)["safe_to_spend_cents"] == 1000_00     # deleting frees the money again


def test_goal_in_a_reserve_account_is_never_offered_for_shortfalls(client):
    chk = acct(client, "Checking", opening=100_00)
    sav = acct(client, "Savings", "savings", opening=1000_00, role="reserve")
    mk(client, "/api/bills", {"name": "Big bill", "account_id": chk["id"], "amount_cents": 250_00, "frequency": "monthly", "anchor_date": "2026-12-16"})
    goal(client, sav, initial_balance_cents=900_00)
    sf = [a for a in fc(client)["alerts"] if a["kind"] == "shortfall"][0]
    assert "only has $100.00 unallocated" in sf["message"]
    assert fc(client)["safe_to_spend_cents"] == fc(client)["after_bills_cents"]          # reserve accounts don't affect safe-to-spend


def test_monthly_set_aside_catches_up_and_stops_at_target(client):
    chk = acct(client, "Checking", opening=5000_00)
    g = goal(client, chk, monthly_cents=100_00, target_cents=250_00, contribute_day=1)
    backdate(g["id"], "2026-08")
    assert accrue() == 4                                     # Sep, Oct, Nov, Dec (Dec 14 is past the 1st)
    v = client.get("/api/goals").json()["goals"][0]
    assert v["balance_cents"] == 250_00 and v["funded"] and v["progress_pct"] == 100 and v["behind_cents"] == 0
    kinds = [e["amount_cents"] for e in client.get(f"/api/goals/{g['id']}/entries").json()]
    assert sorted(kinds) == [50_00, 100_00, 100_00]          # last month only needed $50 to reach the target
    assert accrue() == 0                                     # idempotent


def test_day_of_month_respected(client):
    chk = acct(client, "Checking", opening=5000_00)
    g = goal(client, chk, monthly_cents=100_00, contribute_day=20)
    backdate(g["id"], "2026-11")
    assert accrue() == 0                                     # Dec 20 hasn't come yet
    assert accrue(dt.date(2026, 12, 20)) == 1


def test_only_what_fits_then_behind(client):
    chk = acct(client, "Checking", opening=100_00)
    g = goal(client, chk, monthly_cents=150_00)
    backdate(g["id"], "2026-11")
    accrue()
    v = client.get("/api/goals").json()["goals"][0]
    assert v["balance_cents"] == 100_00 and v["behind_cents"] == 50_00
    assert any(e["kind"] == "short" for e in client.get(f"/api/goals/{g['id']}/entries").json())
    assert client.post(f"/api/goals/{g['id']}/deposit", json={"amount_cents": 20_00}).json()["behind_cents"] == 30_00


def test_savings_account_goal_gets_full_amount(client):
    acct(client, "Checking", opening=10_00)
    sav = acct(client, "Savings", "savings", opening=500_00, role="reserve")
    g = goal(client, sav, monthly_cents=150_00)
    backdate(g["id"], "2026-11")
    accrue()
    assert client.get("/api/goals").json()["goals"][0]["balance_cents"] == 150_00


def test_sinking_fund_suggests_monthly_amount(client):
    chk = acct(client, "Checking", opening=5000_00)
    g = goal(client, chk, name="Car insurance", monthly_cents=50_00, target_cents=1200_00, due_date="2027-06-15", initial_balance_cents=300_00)
    v = client.get("/api/goals").json()["goals"][0]
    assert v["months_left"] >= 5 and v["needed_monthly_cents"] > v["monthly_cents"] and v["on_track"] is False
    assert g["name"] == "Car insurance"


def test_withdraw_and_deposit(client):
    chk = acct(client, "Checking", opening=5000_00)
    g = goal(client, chk, initial_balance_cents=100_00)
    assert client.post(f"/api/goals/{g['id']}/withdraw", json={"amount_cents": 500_00}).status_code == 422
    assert client.post(f"/api/goals/{g['id']}/withdraw", json={"amount_cents": 40_00, "note": "AC repair"}).json()["balance_cents"] == 60_00
    assert fc(client)["safe_to_spend_cents"] == 5000_00 - 60_00


def test_private_goal_hidden_from_the_other_person_but_still_counts(client):
    chk = acct(client, "Checking", opening=1000_00)
    g = goal(client, chk, name="Anniversary trip", monthly_cents=0, shared=False, initial_balance_cents=200_00, target_cents=900_00)
    mine = client.get("/api/goals").json()
    assert mine["goals"][0]["name"] == "Anniversary trip" and mine["goals"][0]["balance_cents"] == 200_00
    theirs = client.get("/api/goals", headers=P2).json()
    v = theirs["goals"][0]
    assert v["name"] == "Private goal" and v["private"] is True and v["balance_cents"] is None and v["target_cents"] is None
    assert theirs["total_balance_cents"] == 200_00                                      # explains their lower safe-to-spend
    assert client.get("/api/forecast", params={"allowance_cents": 0}, headers=P2).json()["safe_to_spend_cents"] == 800_00
    for call in (lambda: client.put(f"/api/goals/{g['id']}", json={"name": "x", "account_id": chk["id"]}, headers=P2),
                 lambda: client.delete(f"/api/goals/{g['id']}", headers=P2),
                 lambda: client.post(f"/api/goals/{g['id']}/withdraw", json={"amount_cents": 1}, headers=P2),
                 lambda: client.get(f"/api/goals/{g['id']}/entries", headers=P2)):
        assert call().status_code == 404


def test_shared_goal_editable_by_both_and_not_on_someone_elses_account(client):
    chk = acct(client, "Checking", opening=1000_00)
    g = goal(client, chk, name="529", shared=True)
    assert client.post(f"/api/goals/{g['id']}/deposit", json={"amount_cents": 10_00}, headers=P2).status_code == 200
    hers = client.post("/api/accounts", json={"name": "Hers", "type": "checking", "owner": "p2"}).json()
    r = client.post("/api/goals", json={"name": "x", "account_id": hers["id"], "monthly_cents": 0})   # the Mac owner can't plant a goal on her account
    assert r.status_code == 403
