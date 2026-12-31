import json
import time

import pytest

from app import ai, chat



def stream(util5=0.08, util7=0.14, ctx=5000, reset=None):
    reset = reset or int(time.time()) + 3600
    ev = [
        {"type": "system", "subtype": "init"},
        {"type": "assistant", "message": {"usage": {"input_tokens": 10, "cache_read_input_tokens": 1000, "cache_creation_input_tokens": 500}}},
        {"type": "rate_limit_event", "rate_limit_info": {"status": "allowed", "unifiedWindows": {
            "five_hour": {"utilization": util5, "resetsAt": reset, "status": "allowed"},
            "seven_day": {"utilization": util7, "resetsAt": reset + 86400, "status": "allowed"}}}},
        {"type": "assistant", "message": {"usage": {"input_tokens": 20, "cache_read_input_tokens": ctx, "cache_creation_input_tokens": 80}}},
        {"type": "result", "result": "ok", "session_id": "11111111-1111-1111-1111-111111111111", "is_error": False},
    ]
    return "\n".join(json.dumps(e) for e in ev)


def patch_run(monkeypatch, **kw):
    out = stream(**kw)

    class R:
        stdout, stderr = out, ""
    monkeypatch.setattr(chat.subprocess, "run", lambda cmd, **k: R())
    monkeypatch.setattr(chat.ai, "which", lambda n: "/bin/claude")
    monkeypatch.setattr(chat, "WORKDIR", chat.Path(__import__("tempfile").mkdtemp()))


def test_parse_stream_reads_limits_and_context():
    p = ai.parse_stream(stream(ctx=7000))
    assert p["result"]["result"] == "ok"
    assert p["rate"]["unifiedWindows"]["five_hour"]["utilization"] == 0.08
    assert p["context_tokens"] == 20 + 7000 + 80          # last call's prompt size, not the sum
    assert ai.parse_stream(json.dumps({"result": "old style", "session_id": "x"}))["result"]["result"] == "old style"


def test_chat_records_usage_and_context(client, monkeypatch):
    patch_run(monkeypatch, util5=0.30, util7=0.50, ctx=9000)
    r = client.post("/api/chat", json={"message": "hi"}).json()
    assert r["context_tokens"] == 9100 and r["context_max"] == 150_000 and r["warn"] is False
    u = client.get("/api/chat/usage").json()
    assert u["windows"]["five_hour"]["utilization"] == 0.30 and u["guard_pct"] == 90


def test_blocks_when_five_hour_over_threshold_until_reset(client, monkeypatch):
    patch_run(monkeypatch, util5=0.93)
    assert client.post("/api/chat", json={"message": "first"}).status_code == 200   # the call that reveals 93%
    r = client.post("/api/chat", json={"message": "second"})
    assert r.status_code == 429 and r.json()["code"] == "limit" and "5-hour" in r.json()["detail"] and "93%" in r.json()["detail"]
    # other AI features share the guard
    from app.db import SessionLocal
    with SessionLocal() as s, pytest.raises(ai.LimitError):
        ai.check_limits(s)
    # raising the threshold, or turning the guard off, lets it through
    client.put("/api/ai/settings", json={"guard_pct": 0})
    assert client.post("/api/chat", json={"message": "third"}).status_code == 200
    client.put("/api/ai/settings", json={"guard_pct": 90})


def test_weekly_limit_blocks_too(client, monkeypatch):
    patch_run(monkeypatch, util5=0.1, util7=0.95)
    client.post("/api/chat", json={"message": "a"})
    r = client.post("/api/chat", json={"message": "b"})
    assert r.status_code == 429 and "weekly" in r.json()["detail"]


def test_reset_window_is_not_blocked(client, monkeypatch):
    patch_run(monkeypatch, util5=0.97, reset=int(time.time()) - 10, util7=0.1)   # window already reset
    client.post("/api/chat", json={"message": "a"})
    assert client.post("/api/chat", json={"message": "b"}).status_code == 200


def test_long_chat_must_start_over(client, monkeypatch):
    patch_run(monkeypatch, ctx=100_000)
    r = client.post("/api/chat", json={"message": "q1"}).json()
    assert r["warn"] is True                                   # past 60% of the limit: gentle nudge
    cid = r["conversation_id"]
    client.put("/api/ai/settings", json={"chat_context_max": 50_000})
    r = client.post("/api/chat", json={"message": "q2", "conversation_id": cid})
    assert r.status_code == 409 and r.json()["code"] == "context_full"
    assert client.post("/api/chat", json={"message": "new topic"}).status_code == 200       # a new chat is fine
    assert client.get(f"/api/chat/conversations/{cid}").json()["context_tokens"] == 100_100
    client.put("/api/ai/settings", json={"chat_context_max": 150_000})


def test_hourly_cap(client, monkeypatch):
    patch_run(monkeypatch)
    client.put("/api/ai/settings", json={"chat_hourly_cap": 2})
    for _ in range(2):
        assert client.post("/api/chat", json={"message": "q"}).status_code == 200
    r = client.post("/api/chat", json={"message": "q"})
    assert r.status_code == 429 and r.json()["code"] == "rate"
    client.put("/api/ai/settings", json={"chat_hourly_cap": 30})


def test_guard_settings_validated(client):
    assert client.put("/api/ai/settings", json={"guard_pct": 150}).status_code == 422
    assert client.put("/api/ai/settings", json={"chat_context_max": 5}).status_code == 422


def test_partner_is_paused_at_a_third_of_the_owners_level(client, monkeypatch):
    patch_run(monkeypatch, util5=0.40, util7=0.10)
    P2 = {"x-cashflow-viewer": "p2"}
    assert client.post("/api/chat", json={"message": "reveals 40%"}).status_code == 200          # owner: pauses at 90%
    assert client.post("/api/chat", json={"message": "again"}).status_code == 200
    r = client.post("/api/chat", json={"message": "hi"}, headers=P2)                              # partner: pauses at 30%
    assert r.status_code == 429 and r.json()["code"] == "limit"
    assert "40%" in r.json()["detail"] and "30%" in r.json()["detail"] and "Husband" in r.json()["detail"]
    assert client.get("/api/chat/usage", headers=P2).json()["guard_pct"] == 30
    assert client.get("/api/chat/usage").json()["guard_pct"] == 90
    client.put("/api/ai/settings", json={"partner_share": 50})                                    # half: 45% -> allowed at 40%
    assert client.post("/api/chat", json={"message": "hi"}, headers=P2).status_code == 200
    client.put("/api/ai/settings", json={"partner_share": 33})


def test_partner_ceiling_applies_to_other_ai_features(client, monkeypatch):
    from app.db import SessionLocal
    patch_run(monkeypatch, util5=0.50)
    client.post("/api/chat", json={"message": "reveals 50%"})
    with SessionLocal() as s:
        ai.check_limits(s, "p1")                       # fine for the owner
        with pytest.raises(ai.LimitError):
            ai.check_limits(s, "p2")
        with pytest.raises(ai.LimitError):
            ai.check_limits(s, "nobody")
    assert client.put("/api/ai/settings", json={"partner_share": 5}).status_code == 422


def _usage_rows(s, rows):
    from app import models as m
    for viewer, cost, u5, r5 in rows:
        s.add(m.AiUsage(viewer=viewer, source="chat", cost_usd=cost, u5=u5, r5=r5))
    s.commit()


def _meter(s, util, reset):
    ai.save_usage(s, {"unifiedWindows": {"five_hour": {"utilization": util, "resetsAt": reset, "status": "allowed"}}})


def test_calibration_estimates_points_per_dollar(client):
    from app import usage
    from app.db import SessionLocal
    with SessionLocal() as s:
        assert usage.points_per_dollar(s, "five_hour") is None                       # nothing logged yet
        _usage_rows(s, [("p1", 2.0, 0.10, 1000), ("p1", 0.1, 0.20, 1000)])           # moved 10 pts on $2.00 -> 0.05/$
        assert usage.points_per_dollar(s, "five_hour") == pytest.approx(0.05)
        _usage_rows(s, [("p1", 1.0, 0.10, 2000), ("p1", 0.1, 0.12, 2000)])           # moved only 2 pts: too small to trust
        assert usage.points_per_dollar(s, "five_hour") == pytest.approx(0.05)


def test_metered_share_blocks_on_her_own_use_not_the_owners(client):
    from app.db import SessionLocal
    reset = int(time.time()) + 3600
    with SessionLocal() as s:
        _usage_rows(s, [("p1", 2.0, 0.10, 1000), ("p1", 0.1, 0.20, 1000)])           # calibrated: 5 pts per $
        _meter(s, 0.52, reset)                                                       # the owner already pushed the meter to 52%
        _usage_rows(s, [("p2", 1.0, 0.50, reset), ("p2", 0.5, 0.52, reset)])         # she has used $1.50 => ~7.5 pts
        ai.check_limits(s, "p1")
        ai.check_limits(s, "p2")                                                     # allowed: under her ~30-pt share, even though the meter is at 52%
        st = ai.share_status(s, "p2")["five_hour"]
        assert st["mode"] == "metered" and round(st["used_pts"], 1) == 7.5 and st["pct_of_share"] == 25
        _usage_rows(s, [("p2", 5.0, 0.58, reset)])                                   # $6.50 total => ~34 pts, over her ~29.7
        with pytest.raises(ai.LimitError) as e:
            ai.check_limits(s, "p2")
        assert "about 34%" in str(e.value)
        assert "Husband" in str(e.value)
        ai.check_limits(s, "p1")                                                     # owner unaffected


def test_uncalibrated_partner_falls_back_to_ceiling(client):
    from app.db import SessionLocal
    with SessionLocal() as s:
        _meter(s, 0.35, int(time.time()) + 3600)
        assert ai.share_status(s, "p2")["five_hour"]["mode"] == "ceiling"
        with pytest.raises(ai.LimitError):
            ai.check_limits(s, "p2")


def test_calls_are_logged_per_person(client, monkeypatch):
    from app import models as m
    from app.db import SessionLocal
    patch_run(monkeypatch)
    client.post("/api/chat", json={"message": "mine"})
    client.post("/api/chat", json={"message": "hers"}, headers={"x-cashflow-viewer": "p2"})
    with SessionLocal() as s:
        rows = list(s.scalars(m.select(m.AiUsage) if hasattr(m, "select") else __import__("sqlalchemy").select(m.AiUsage)))
    assert sorted(r.viewer for r in rows) == ["p1", "p2"] and all(r.u5 == 0.08 for r in rows)


def test_usage_log_per_person_per_day(client):
    import datetime as dt
    from app import models as m
    from app.db import SessionLocal
    now = dt.datetime.utcnow()
    with SessionLocal() as s:
        for viewer, src, cost, ago in (("p1", "chat", 0.5, 0), ("p1", "review", 0.25, 0), ("p2", "chat", 0.1, 0), ("p2", "chat", 0.2, 3), ("p1", "chat", 9.0, 90)):
            s.add(m.AiUsage(viewer=viewer, source=src, cost_usd=cost, ts=now - dt.timedelta(days=ago)))
        s.commit()
    r = client.get("/api/ai/usage-log", params={"days": 7}).json()
    assert len(r["days"]) == 7 and r["people"]["p2"] == "Wife"
    assert r["totals"]["p1"]["calls"] == 2 and round(r["totals"]["p1"]["cost_usd"], 2) == 0.75   # the 90-day-old call is outside the range
    assert r["totals"]["p2"]["calls"] == 2 and r["totals"]["p1"]["sources"] == {"chat": 1, "review": 1}
    assert sum(1 for d in r["days"] if d["usage"]) == 2
    assert client.get("/api/ai/usage-log", params={"days": 7}, headers={"x-cashflow-viewer": "p2"}).status_code == 200
