"""Scenario tests for the pure engine. Today = Mon Dec 14 2026 throughout."""
import datetime as dt

from app.forecast import AccountState, Event, run

D = dt.date
TODAY = D(2026, 12, 14)


def chk(bal, buffer=0):
    return AccountState(1, "Checking", "spendable", bal, buffer)


def sav(bal, bucket=0):
    return AccountState(2, "Savings", "reserve", bal, 0, bucket)


def pay(d, amt=2000_00, acct=1):
    return Event(d, acct, amt, "Paycheck", "income")


def bill(d, amt, label, acct=1):
    return Event(d, acct, -amt, label, "bill")


def kinds(f):
    return [a.kind for a in f.alerts]


def test_spec_example_shortfall_before_payday():
    """$145 short for Electric on the 18th, payday on the 20th -> suggest savings."""
    f = run(TODAY, [chk(55_00), sav(1000_00)],
            [bill(D(2026, 12, 18), 200_00, "Electric"), pay(D(2026, 12, 20)), pay(D(2027, 1, 3))])
    sf = next(a for a in f.alerts if a.kind == "shortfall")
    assert sf.amount_cents == 145_00 and sf.date == D(2026, 12, 18)
    assert "$145.00 short for Electric" in sf.message and "Savings" in sf.message
    assert sf.suggest_from_account_id == 2
    assert f.after_bills_cents == -145_00


def test_runway_message():
    f = run(TODAY, [chk(500_00)],
            [bill(D(2026, 12, 15), 300_00, "Rent"), bill(D(2026, 12, 16), 172_50, "Car"),
             pay(D(2026, 12, 18)), pay(D(2027, 1, 1))])
    r = next(a for a in f.alerts if a.kind == "runway")
    assert r.amount_cents == 27_50
    assert r.message == "Runway: After paying Rent and Car, you'll have $27.50 left until payday Friday (Dec 18)."
    assert "shortfall" not in kinds(f)


def test_looks_past_next_payday():
    """Big bill right after payday 1 makes today's spending unsafe."""
    f = run(TODAY, [chk(400_00)],
            [pay(D(2026, 12, 18), 1000_00), bill(D(2026, 12, 19), 1300_00, "Mortgage"), pay(D(2027, 1, 1))])
    assert f.after_bills_cents == 100_00  # 400 + 1000 - 1300
    assert f.horizon_end == D(2027, 1, 1)


def test_buffer_respected():
    f = run(TODAY, [chk(300_00, buffer=100_00)], [pay(D(2026, 12, 18)), pay(D(2027, 1, 1))])
    assert f.after_bills_cents == 200_00


def test_buckets_not_offered():
    f = run(TODAY, [chk(0), sav(1000_00, bucket=900_00)],
            [bill(D(2026, 12, 15), 300_00, "Insurance"), pay(D(2026, 12, 18)), pay(D(2027, 1, 1))])
    sf = next(a for a in f.alerts if a.kind == "shortfall")
    assert "only has $100.00 unallocated" in sf.message


def test_allowance_and_tight_warning():
    # 4 days until payday... window is to 2nd payday (Jan 1 = 18 days)
    f = run(TODAY, [chk(400_00)], [pay(D(2026, 12, 18), 100_00), pay(D(2027, 1, 1))], daily_allowance_cents=30_00)
    assert f.after_bills_cents == 400_00
    # worst day: Dec 17 (4 days of spending before the paycheck) vs Dec 31 (18 days - 100 income)
    assert f.safe_to_spend_cents == min(400_00 - 4 * 30_00, 500_00 - 18 * 30_00)
    assert "tight" in kinds(f)


def test_income_lands_before_bill_same_day():
    f = run(TODAY, [chk(0)], [bill(D(2026, 12, 18), 500_00, "Rent"), pay(D(2026, 12, 18)), pay(D(2027, 1, 1))])
    assert "shortfall" not in kinds(f)


def test_two_earners_paydays_merge():
    f = run(TODAY, [chk(100_00)],
            [pay(D(2026, 12, 18)), Event(D(2026, 12, 15), 1, 900_00, "Wife pay", "income"), pay(D(2027, 1, 1))])
    assert f.paydays[:2] == [D(2026, 12, 15), D(2026, 12, 18)]
    assert f.horizon_end == D(2026, 12, 18)


def test_account_low_but_total_fine():
    a = AccountState(1, "Checking A", "spendable", 50_00)
    b = AccountState(3, "Checking B", "spendable", 2000_00)
    f = run(TODAY, [a, b], [bill(D(2026, 12, 15), 120_00, "Phone"), pay(D(2026, 12, 18)), pay(D(2027, 1, 1))])
    low = next(x for x in f.alerts if x.kind == "account_low")
    assert "Checking A drops to -$70.00" in low.message and "from Checking B" in low.message


def test_no_paydays_setup_hint():
    f = run(TODAY, [chk(100_00)], [])
    assert "setup" in kinds(f)
    assert f.horizon_end == TODAY + dt.timedelta(days=30)


def test_payday_today_counts_as_now():
    f = run(TODAY, [chk(0)], [pay(TODAY), pay(D(2026, 12, 28)), pay(D(2027, 1, 11))])
    assert f.horizon_end == D(2027, 1, 11)
    assert f.after_bills_cents == 2000_00
