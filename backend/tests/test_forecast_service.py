"""End-to-end: schedules + ledger in the DB -> /api/forecast."""


def mk(c, path, body):
    r = c.post(path, json=body)
    assert r.status_code == 201, r.text
    return r.json()


def acct(c, name, type="checking", opening=0, **kw):
    return mk(c, "/api/accounts", {"name": name, "type": type, "opening_balance_cents": opening, **kw})


def txn(c, a, d, amt, payee, status="posted"):
    return mk(c, "/api/transactions", {"account_id": a, "date": d, "amount_cents": amt, "payee": payee, "status": status})


def fc(c, today="2026-12-14", **kw):
    return c.get("/api/forecast", params={"today": today, "allowance_cents": 0, **kw}).json()


def test_variable_bill_uses_3_month_average(client):
    a = acct(client, "Checking", opening=1000_00)
    for d, amt in (("2026-09-18", -90_00), ("2026-10-18", -120_00), ("2026-11-18", -150_00), ("2026-08-18", -500_00)):
        txn(client, a["id"], d, amt, "CITY ELECTRIC CO")
    b = mk(client, "/api/bills", {"name": "Electric", "account_id": a["id"], "amount_cents": 100_00,
                                   "kind": "variable", "frequency": "monthly", "anchor_date": "2026-01-18",
                                   "match_payee": "electric"})
    assert b["estimate_cents"] == 120_00
    mk(client, "/api/income", {"name": "Pay", "account_id": a["id"], "amount_cents": 1_00,
                                "frequency": "biweekly", "anchor_date": "2026-12-04"})
    f = fc(client)
    ev = [e for d in f["days"] for e in d["events"] if e["label"] == "Electric"]
    assert ev[0]["date"] == "2026-12-18" and ev[0]["amount_cents"] == -120_00 and ev[0]["estimated"]


def test_already_paid_bill_not_double_counted(client):
    a = acct(client, "Checking", opening=1000_00)
    mk(client, "/api/bills", {"name": "Rent", "account_id": a["id"], "amount_cents": 800_00,
                               "frequency": "monthly", "anchor_date": "2026-01-15", "match_payee": "landlord"})
    txn(client, a["id"], "2026-12-12", -800_00, "LANDLORD LLC")  # paid early
    f = fc(client)
    rent = [e for d in f["days"] for e in d["events"] if e["label"] == "Rent"]
    assert all(e["date"] >= "2027-01-01" for e in rent)
    assert f["spendable_now_cents"] == 200_00


def test_conservative_income_and_wife_schedule(client):
    a = acct(client, "Joint", opening=0)
    for d, amt in (("2026-11-13", 1800_00), ("2026-11-27", 1500_00), ("2026-12-11", 1700_00)):
        txn(client, a["id"], d, amt, "ACME PAYROLL")
    mk(client, "/api/income", {"name": "My pay", "owner": "Me", "account_id": a["id"], "amount_cents": 2000_00,
                                "estimate": "conservative", "frequency": "biweekly", "anchor_date": "2026-11-13",
                                "match_payee": "acme"})
    mk(client, "/api/income", {"name": "Wife pay", "owner": "Wife", "account_id": a["id"], "amount_cents": 1200_00,
                                "frequency": "semimonthly", "day1": 1, "day2": 15, "anchor_date": "2026-01-01"})
    f = fc(client)
    inc = [(e["date"], e["label"], e["amount_cents"]) for d in f["days"] for e in d["events"] if e["kind"] == "income"]
    assert ("2026-12-15", "Wife pay", 1200_00) in inc
    assert ("2026-12-24", "My pay", 1500_00) in inc  # Dec 25 holiday -> Thu 24, min of last 3
    assert ("2026-12-11", "My pay", 1500_00) not in inc  # already deposited
    assert f["paydays"][:2] == ["2026-12-15", "2026-12-24"]


def test_credit_card_statement_payment(client):
    chk = acct(client, "Checking", opening=3000_00)
    card = acct(client, "Visa", "credit", role="none", statement_close_day=5, payment_due_day=28,
                pay_from_account_id=chk["id"])
    txn(client, card["id"], "2026-12-01", -400_00, "Store")    # on Dec 5 statement
    txn(client, card["id"], "2026-12-10", -150_00, "Grocer")   # next statement
    txn(client, card["id"], "2026-12-08", 100_00, "Payment")   # partial payment after close
    mk(client, "/api/income", {"name": "Pay", "account_id": chk["id"], "amount_cents": 10_00,
                                "frequency": "monthly", "day1": 30, "anchor_date": "2026-01-30"})
    f = fc(client, today="2026-12-14")
    cards = [(e["date"], e["amount_cents"]) for d in f["days"] for e in d["events"] if e["kind"] == "card"]
    assert cards[0] == ("2026-12-28", -300_00)  # 400 statement - 100 paid
    assert ("2027-01-28", -150_00) in cards or f["horizon_end"] < "2027-01-28"


def test_buckets_and_scheduled_txn(client):
    chk = acct(client, "Checking", opening=100_00)
    sav = acct(client, "Savings", "savings", opening=1000_00, role="reserve")
    mk(client, "/api/buckets", {"name": "Emergency", "account_id": sav["id"], "allocated_cents": 800_00})
    txn(client, chk["id"], "2026-12-16", -250_00, "Car repair", status="scheduled")
    mk(client, "/api/income", {"name": "Pay", "account_id": chk["id"], "amount_cents": 1000_00,
                                "frequency": "biweekly", "anchor_date": "2026-12-18"})
    f = fc(client)
    sf = [a for a in f["alerts"] if a["kind"] == "shortfall"][0]
    assert sf["amount_cents"] == 150_00
    assert "Suggest transferring $150.00 from Savings" in sf["message"]
