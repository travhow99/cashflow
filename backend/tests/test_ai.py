import datetime as dt

import pytest

from app import ai


def cats(c):
    return {x["name"]: x["id"] for x in c.get("/api/categories").json()}


def acct(c):
    return c.post("/api/accounts", json={"name": "Checking", "type": "checking", "opening_balance_cents": 0}).json()["id"]


def tx(c, a, d, amt, payee, cat=None):
    r = c.post("/api/transactions", json={"account_id": a, "date": str(d), "amount_cents": amt, "payee": payee, "category_id": cat})
    assert r.status_code == 201, r.text
    return r.json()["id"]


@pytest.fixture()
def fake_ai(monkeypatch):
    calls = []

    def complete(s, prompt, schema=None, **kw):
        calls.append(prompt)
        return fake_ai.reply(prompt) if callable(fake_ai.reply) else fake_ai.reply
    fake_ai.calls = calls
    monkeypatch.setattr(ai, "complete", complete)
    return fake_ai


def test_redact():
    assert ai.redact("SQ *COFFEE 4412987 REF#88213") == "SQ *COFFEE # REF#"
    assert ai.redact("Netflix") == "Netflix"


def test_settings_roundtrip(client):
    r = client.get("/api/ai/settings").json()
    assert r["provider"] == "claude" and r["redact"] is True and "available" in r
    client.put("/api/ai/settings", json={"provider": "ollama", "model": "llama3.1"})
    assert client.get("/api/ai/settings").json()["provider"] == "ollama"
    assert client.put("/api/ai/settings", json={"provider": "gpt"}).status_code == 422


def test_categorize_queue_accept_correct_reject(client, fake_ai):
    a = acct(client)
    k = cats(client)
    tx(client, a, "2026-11-01", -45_00, "Kroger #4412", k["Groceries"])        # an example habit
    t1 = tx(client, a, "2026-12-01", -12_50, "SHELL OIL 57442118")
    t2 = tx(client, a, "2026-12-05", -13_10, "SHELL OIL 57442119")
    t3 = tx(client, a, "2026-12-03", -60_00, "Venmo John")
    t4 = tx(client, a, "2026-12-04", -9_99, "Mystery LLC")
    fake_ai.reply = lambda p: {"items": [
        {"i": i, "category": {"SHELL": "Gas", "Venmo": None, "Mystery": "Dining Out"}[w], "confidence": 0.9, "reason": "r"}
        for i, line in enumerate([l for l in p.splitlines() if l[:1].isdigit() and " | " in l])
        for w in ["SHELL", "Venmo", "Mystery"] if w in line]}
    r = client.post("/api/ai/categorize").json()
    assert r == {"payees": 3, "suggested": 3, "unsure": 1, "remaining": 0}
    prompt = fake_ai.calls[0]
    assert "57442118" not in prompt and "Kroger # -> Groceries" in prompt     # redacted, learns habits
    q = client.get("/api/ai/categorize").json()
    assert q["uncategorized"] == 1                                              # Venmo left for you
    by_t = {x["transaction_id"]: x for x in q["queue"]}
    shell = [by_t[t1]["id"], by_t[t2]["id"]]
    assert client.post("/api/ai/suggestions/resolve", json={"ids": shell, "action": "accept", "make_rule": True}).json() == {"changed": 2}
    assert client.get(f"/api/transactions/{t1}").json()["splits"][0]["category_id"] == k["Gas"]
    assert any(r["pattern"] == "shell oil" and r["category_id"] == k["Gas"] for r in client.get("/api/rules").json())
    myst = by_t[t4]["id"]
    client.post("/api/ai/suggestions/resolve", json={"ids": [myst], "action": "correct", "category_id": k["Shopping"]})
    assert client.get(f"/api/transactions/{t4}").json()["splits"][0]["category_id"] == k["Shopping"]
    assert client.get("/api/ai/categorize").json()["queue"] == []
    # running again doesn't re-ask about anything queued/decided; only Venmo is left
    fake_ai.reply = {"items": []}
    assert client.post("/api/ai/categorize").json()["payees"] == 1


def test_income_category_not_applied_to_spending(client, fake_ai):
    a = acct(client)
    tx(client, a, "2026-12-01", -20_00, "Weird")
    fake_ai.reply = {"items": [{"i": 0, "category": "Paycheck", "confidence": 1, "reason": ""}]}
    assert client.post("/api/ai/categorize").json()["suggested"] == 0


def test_ai_error_is_reported(client, monkeypatch):
    a = acct(client)
    tx(client, a, "2026-12-01", -20_00, "X")

    def boom(*a, **k):
        raise ai.AIError("Failed to authenticate")
    monkeypatch.setattr(ai, "complete", boom)
    r = client.post("/api/ai/categorize")
    assert r.status_code == 502 and "authenticate" in r.json()["detail"]


def test_review_stats_and_report(client, fake_ai):
    a = acct(client)
    k = cats(client)
    today = dt.date(2026, 12, 12)
    for mo in range(6, 12):
        tx(client, a, dt.date(2026, mo, 1), 3000_00, "Employer", k["Paycheck"])
        tx(client, a, dt.date(2026, mo, 3), -(15_49 if mo < 10 else 17_99), "NETFLIX.COM")
        tx(client, a, dt.date(2026, mo, 10), -(200_00 if mo < 9 else 400_00), "Restaurant", k["Dining Out"])
        tx(client, a, dt.date(2026, mo, 20), -50_00, "Gym", k["Health"] if "Health" in k else None)
    tx(client, a, dt.date(2026, 11, 25), -400_00, "Gym")                       # unusual vs usual $50
    st = client.get("/api/ai/stats", params={"today": str(today)}).json()
    assert st["months"][0] == "2026-06" and st["months"][-1] == "2026-11"
    assert st["income_by_month_cents"]["2026-11"] == 3000_00
    dining = next(x for x in st["category_trends"] if x["category"] == "Dining Out")
    assert (dining["recent_avg_cents"], dining["prior_avg_cents"]) == (400_00, 200_00)
    assert any(x["payee"] == "NETFLIX.COM" for x in st["subscriptions"])
    assert any(x["payee"] == "NETFLIX.COM" and x["was_cents"] == 15_49 for x in st["price_increases"])  # $15.49 in Sep -> $17.99
    assert any(x["payee"] == "Gym" and x["usual_cents"] == 50_00 for x in st["unusual_charges"])
    fake_ai.reply = "## Headline\nAll good."
    r = client.post("/api/ai/reviews", params={"today": str(today)}).json()
    assert r["narrative"].startswith("## Headline") and r["stats"]["months"][-1] == "2026-11"
    assert "Checking" not in fake_ai.calls[0]                                   # no account names sent
    assert len(client.get("/api/ai/reviews").json()) == 1
