import datetime as dt

from app import importer as imp

CHASE_CARD = """Transaction Date,Post Date,Description,Category,Type,Amount,Memo
12/01/2026,12/02/2026,TRADER JOE'S #552,Groceries,Sale,-64.12,
12/03/2026,12/04/2026,NETFLIX.COM,Entertainment,Sale,-15.49,
12/05/2026,12/05/2026,Payment Thank You-Mobile,,Payment,300.00,
"""

BANK_DEBIT_CREDIT = """Account Name: Checking
Account Number: XXXX1234

Date,Description,Debit,Credit,Balance
2026-12-01,ACME PAYROLL,,"2,000.00",2500.00
2026-12-02,COFFEE,4.50,,2495.50
2026-12-02,COFFEE,4.50,,2491.00
"""

CARD_POSITIVE = """date,merchant,amount
12/10/2026,AMAZON,25.00
12/11/2026,SHELL,40.00
12/12/2026,REFUND AMAZON,-5.00
"""

OFX_SGML = """OFXHEADER:100
DATA:OFXSGML
VERSION:102

<OFX><BANKMSGSRSV1><STMTTRNRS><STMTRS><CURDEF>USD
<BANKACCTFROM><BANKID>123<ACCTID>9876543210<ACCTTYPE>CHECKING</BANKACCTFROM>
<BANKTRANLIST><DTSTART>20261201<DTEND>20261210
<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20261203120000[-5:EST]<TRNAMT>-42.10<FITID>A1<NAME>KROGER #12<MEMO>POS PURCHASE</STMTTRN>
<STMTTRN><TRNTYPE>CREDIT<DTPOSTED>20261205<TRNAMT>1500.00<FITID>A2<NAME>EMPLOYER DIRECT DEP</STMTTRN>
</BANKTRANLIST>
<LEDGERBAL><BALAMT>3457.90<DTASOF>20261210</LEDGERBAL>
</STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>
"""

OFX_XML = """<?xml version="1.0"?><?OFX OFXHEADER="200" VERSION="220"?>
<OFX><CREDITCARDMSGSRSV1><CCSTMTTRNRS><CCSTMTRS><CCACCTFROM><ACCTID>4111</ACCTID></CCACCTFROM>
<BANKTRANLIST><STMTTRN><TRNTYPE>DEBIT</TRNTYPE><DTPOSTED>20261207</DTPOSTED><TRNAMT>-9.99</TRNAMT><FITID>X9</FITID><NAME>SPOTIFY</NAME></STMTTRN></BANKTRANLIST>
<LEDGERBAL><BALAMT>-9.99</BALAMT><DTASOF>20261210</DTASOF></LEDGERBAL></CCSTMTRS></CCSTMTTRNRS></CREDITCARDMSGSRSV1></OFX>"""


def acct(c, type="checking", name="Checking"):
    return c.post("/api/accounts", json={"name": name, "type": type}).json()["id"]


def preview(c, content, **kw):
    r = c.post("/api/import/preview", json={"content": content, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def commit(c, content, account_id, **kw):
    r = c.post("/api/import/commit", json={"content": content, "account_id": account_id, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def test_guess_mapping_chase_style():
    p = imp.parse_csv(CHASE_CARD)
    assert p.mapping.date == "Transaction Date" and p.mapping.amount == "Amount"
    assert p.mapping.payee == "Description" and p.mapping.memo == "Memo"
    assert [r.amount_cents for r in p.rows] == [-64_12, -15_49, 300_00]


def test_preamble_debit_credit_and_duplicate_rows():
    p = imp.parse_csv(BANK_DEBIT_CREDIT)
    assert p.mapping.skip_rows == 3 and p.mapping.debit == "Debit" and p.mapping.credit == "Credit"
    assert [r.amount_cents for r in p.rows] == [2000_00, -4_50, -4_50]
    assert p.rows[1].ext_id != p.rows[2].ext_id  # two real coffees, distinct ids


def test_date_formats():
    assert imp.guess_date_format(["12/01/2026", "12/31/2026"]) == "%m/%d/%Y"
    assert imp.guess_date_format(["13/01/2026", "31/12/2026"]) == "%d/%m/%Y"
    assert imp.guess_date_format(["2026-12-01 13:45:00"]) == "%Y-%m-%d"


def test_ofx_sgml_and_xml():
    p = imp.parse(OFX_SGML)
    assert p.format == "ofx" and [(r.date, r.amount_cents, r.payee, r.memo) for r in p.rows] == [
        (dt.date(2026, 12, 3), -42_10, "KROGER #12", "POS PURCHASE"), (dt.date(2026, 12, 5), 1500_00, "EMPLOYER DIRECT DEP", None)]
    assert p.balance_cents == 3457_90 and p.account_hint == "3210"
    x = imp.parse(OFX_XML)
    assert x.rows[0].amount_cents == -9_99 and x.rows[0].ext_id == "ofx:X9" and x.balance_cents == -9_99


def test_preview_is_dry_run_then_commit_then_reimport_is_noop(client):
    a = acct(client)
    pv = preview(client, BANK_DEBIT_CREDIT, account_id=a)
    assert pv["counts"] == {"new": 3}
    assert client.get("/api/transactions").json()["total"] == 0  # preview wrote nothing
    r = commit(client, BANK_DEBIT_CREDIT, a)
    assert r["added"] == 3
    pv2 = preview(client, BANK_DEBIT_CREDIT, account_id=a)
    assert pv2["counts"] == {"already imported": 3}
    assert commit(client, BANK_DEBIT_CREDIT, a)["added"] == 0
    assert client.get("/api/transactions").json()["total"] == 3


def test_overlapping_exports(client):
    a = acct(client)
    commit(client, OFX_SGML, a)
    later = OFX_SGML.replace("</BANKTRANLIST>", "<STMTTRN><DTPOSTED>20261209<TRNAMT>-7.00<FITID>A3<NAME>BAKERY</STMTTRN></BANKTRANLIST>")
    assert commit(client, later, a)["added"] == 1
    assert client.get("/api/transactions").json()["total"] == 3


def test_manual_entry_adopted_and_rules_apply(client):
    a = acct(client)
    cats = {c["name"]: c["id"] for c in client.get("/api/categories").json()}
    client.post("/api/rules", json={"pattern": "kroger", "category_id": cats["Groceries"]})
    client.post("/api/transactions", json={"account_id": a, "date": "2026-12-02", "amount_cents": 1500_00, "payee": "Paycheck"})
    pv = preview(client, OFX_SGML, account_id=a)
    assert sorted(r["outcome"] for r in pv["rows"]) == ["matches your entry", "new"]
    commit(client, OFX_SGML, a)
    rows = {t["payee"]: t for t in client.get("/api/transactions").json()["items"]}
    assert set(rows) == {"Paycheck", "KROGER #12"}
    assert rows["KROGER #12"]["splits"][0]["category_id"] == cats["Groceries"]


def test_credit_card_flip_and_saved_profile(client):
    card = acct(client, "credit", "Visa")
    pv = preview(client, CARD_POSITIVE, account_id=card)
    assert pv["flip_suggested"] is True
    m = dict(pv["mapping"], flip_sign=True)
    pv = preview(client, CARD_POSITIVE, account_id=card, mapping=m)
    assert [r["amount_cents"] for r in pv["rows"]] == [-25_00, -40_00, 5_00] and not pv["flip_suggested"]
    commit(client, CARD_POSITIVE, card, mapping=m, save_profile="My Visa export")
    # next time: no mapping sent -> saved profile (incl. flip + account) is used automatically
    pv = preview(client, CARD_POSITIVE)
    assert pv["profile"]["name"] == "My Visa export" and pv["account_id"] == card
    assert pv["counts"] == {"already imported": 3}


def test_set_balance_from_ofx(client):
    a = acct(client)
    commit(client, OFX_SGML, a, set_balance=True)
    bal = client.get("/api/accounts").json()[0]["balance_cents"]
    assert bal == 3457_90


def test_bad_rows_reported_not_fatal(client):
    a = acct(client)
    text = "Date,Description,Amount\n12/01/2026,OK,-1.00\nnot a date,BAD,-2.00\n12/03/2026,NOAMT,\n"
    pv = preview(client, text, account_id=a)
    assert pv["counts"] == {"new": 1, "error": 2}
    assert commit(client, text, a)["skipped_errors"] == 2
    assert client.post("/api/import/commit", json={"content": "a,b\n1,2\n", "account_id": a}).status_code == 400


# ---------------------------------------------------------------- multi-account exports (other finance apps)
MULTI = """Date,Merchant,Category,Account,Original Statement,Notes,Amount,Tags
2026-01-03,Kroger,Groceries,Joint Checking,KROGER #123,,-82.10,
2026-01-04,Acme Corp,Paycheck,Joint Checking,ACME PAYROLL,,2500.00,
2026-01-05,Chase Card Payment,Credit Card Payment,Joint Checking,PAYMENT,,-300.00,
2026-01-05,Payment Thank You,Credit Card Payment,Chase Sapphire,PAYMENT,,300.00,
2026-01-06,Shell,Gas & Fuel,Chase Sapphire,SHELL OIL,,-40.00,
2026-01-07,Kroger,Groceries,Chase Sapphire,KROGER,,12.00,
2026-01-08,Interest,Interest Income,Ally Savings,INTEREST,,4.10,
"""


def test_multi_account_preview_and_commit(client):
    k = {c["name"]: c["id"] for c in client.get("/api/categories").json()}
    existing = client.post("/api/accounts", json={"name": "Joint Checking", "type": "checking", "opening_balance_cents": 0}).json()["id"]
    p = client.post("/api/import/preview", json={"content": MULTI, "filename": "export.csv"}).json()
    assert p["multi_account"] is True and p["mapping"]["account"] == "Account" and p["mapping"]["category"] == "Category"
    plan = {a["name"]: a for a in p["accounts"]}
    assert plan["Joint Checking"]["account_id"] == existing                     # matched by name
    assert (plan["Chase Sapphire"]["account_id"], plan["Chase Sapphire"]["type"]) == (None, "credit")
    assert plan["Ally Savings"]["type"] == "savings"
    assert p["counts"] == {"new": 7} and p["categories"]["transfers"] == 2
    assert "Gas & Fuel" in p["categories"]["new"] and "Groceries" not in p["categories"]["new"]
    assert len(client.get("/api/accounts").json()) == 1                         # preview created nothing

    r = client.post("/api/import/commit", json={"content": MULTI, "accounts": {"Ally Savings": {"skip": True}}}).json()
    assert r["added"] == 6 and r["accounts_created"] == ["Chase Sapphire"]
    assert sorted(r["categories_created"]) == ["Gas & Fuel"]
    accts = {a["name"]: a for a in client.get("/api/accounts").json()}
    assert set(accts) == {"Joint Checking", "Chase Sapphire"} and accts["Chase Sapphire"]["type"] == "credit"
    txns = client.get("/api/transactions", params={"limit": 50}).json()["items"]
    by = {(t["payee"], t["account_id"]): t for t in txns}
    kro = by[("Kroger", existing)]
    assert kro["splits"][0]["category_id"] == k["Groceries"]
    assert by[("Chase Card Payment", existing)]["type"] == "transfer"           # not spending
    refund = by[("Kroger", accts["Chase Sapphire"]["id"])]
    assert refund["type"] == "refund" and refund["splits"][0]["category_id"] == k["Groceries"]
    cats = {c["name"]: c for c in client.get("/api/categories").json()}
    assert cats["Gas & Fuel"]["kind"] == "expense"
    # re-importing the same export is a no-op
    again = client.post("/api/import/commit", json={"content": MULTI, "accounts": {"Ally Savings": {"skip": True}}}).json()
    assert again["added"] == 0 and again["unchanged"] == 6


def test_unsigned_amounts_with_debit_credit_column(client):
    a = client.post("/api/accounts", json={"name": "C", "type": "checking", "opening_balance_cents": 0}).json()["id"]
    csv = "Date,Description,Amount,Transaction Type,Category\n01/02/2026,Coffee,4.50,debit,Coffee Shops\n01/03/2026,Pay,100.00,credit,Paycheck\n"
    p = client.post("/api/import/preview", json={"content": csv, "account_id": a}).json()
    assert [r["amount_cents"] for r in p["rows"]] == [-450, 10000] and p["multi_account"] is False
    client.post("/api/import/commit", json={"content": csv, "account_id": a, "use_categories": False})
    assert all(t["splits"][0]["category_id"] is None or t["payee"] == "Pay"
               for t in client.get("/api/transactions").json()["items"])


def test_single_account_ids_unchanged():
    """Files without an account column must keep their old ids, or re-imports would duplicate."""
    import hashlib
    from app import importer
    p = importer.parse("Date,Description,Amount\n2026-01-02,Coffee,-4.50\n")
    k = "2026-01-02|-450|coffee|1"
    assert p.rows[0].ext_id == "csv:" + hashlib.sha1(k.encode()).hexdigest()[:20]


def test_same_card_two_names_merged_and_types_from_rows(client):
    csv = ("Date,Account,Description,Category,Amount\n"
           "2026-01-02,Visa Card - Ending in 1111,Shell,Gas,-20\n"
           "2026-03-02,Visa Rewards - Ending in 1111,Shell,Gas,-25\n"
           "2026-01-03,Acme Plumbing - Ending in 2222,Finance Charge,Loans,30\n"
           "2026-02-03,Acme Plumbing - Ending in 2222,Payment,Loans,-30\n"
           "2026-01-04,Sapphire - Ending in 3333,Bar,Restaurants,-12\n")
    p = client.post("/api/import/preview", json={"content": csv}).json()
    plan = {a["name"]: a for a in p["accounts"]}
    assert plan["Visa Rewards - Ending in 1111"]["merge_into"] == "Visa Card - Ending in 1111"
    assert plan["Acme Plumbing - Ending in 2222"]["type"] == "loan" and plan["Sapphire - Ending in 3333"]["type"] == "credit"
    r = client.post("/api/import/commit", json={"content": csv}).json()
    assert r["added"] == 5 and sorted(r["accounts_created"]) == ["Acme Plumbing - Ending in 2222", "Sapphire - Ending in 3333",
                                                               "Visa Card - Ending in 1111"]
    # cancelling the suggested merge keeps them apart
    client2 = client.post("/api/import/preview", json={"content": csv, "accounts": {"Visa Rewards - Ending in 1111": {"merge_into": ""}}}).json()
    assert {a["name"]: a for a in client2["accounts"]}["Visa Rewards - Ending in 1111"]["merge_into"] is None
