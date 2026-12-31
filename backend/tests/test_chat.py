import json

from app import chat


def test_command_is_read_only():
    cmd = chat.build_cmd("/bin/claude", None, "", 8000, "Saturday 2026-12-12")
    assert cmd[cmd.index("--tools") + 1] == ""  # no shell / files / web
    allowed = cmd[cmd.index("--allowedTools") + 1].split(",")
    assert allowed and all(t.startswith("mcp__cashflow__") for t in allowed)
    assert not {"set_category", "add_transaction", "import_file", "delete_transaction"} & {t.split("__")[-1] for t in allowed}
    cfg = json.loads(cmd[cmd.index("--mcp-config") + 1])["mcpServers"]["cashflow"]
    assert cfg["env"]["CASHFLOW_MCP_READONLY"] == "1"
    assert cmd[cmd.index("--effort") + 1] == "low"
    assert "{today}" not in cmd[cmd.index("--append-system-prompt") + 1] and "2026-12-12" in cmd[cmd.index("--append-system-prompt") + 1]
    assert "--strict-mcp-config" in cmd and "--resume" not in cmd


SID = "11111111-1111-1111-1111-111111111111"


def fake_claude(monkeypatch):
    seen = []

    class R:
        stdout = json.dumps({"result": "You spent $10.", "session_id": SID})
        stderr = ""

    def run(cmd, **kw):
        seen.append(cmd)
        return R()
    monkeypatch.setattr(chat.subprocess, "run", run)
    monkeypatch.setattr(chat.ai, "which", lambda n: "/bin/claude")
    monkeypatch.setattr(chat, "WORKDIR", chat.Path(__import__("tempfile").mkdtemp()))
    return seen


def test_history_saved_and_resumed(client, monkeypatch):
    seen = fake_claude(monkeypatch)
    r = client.post("/api/chat", json={"message": "How much did we spend?"}).json()
    assert r["answer"] == "You spent $10." and r["title"] == "How much did we spend?"
    assert "--resume" not in seen[0]
    cid = r["conversation_id"]
    client.post("/api/chat", json={"message": "and last month?", "conversation_id": cid})
    assert seen[1][seen[1].index("--resume") + 1] == SID  # follow-up continues the Claude session
    conv = client.get(f"/api/chat/conversations/{cid}").json()
    assert [x["role"] for x in conv["messages"]] == ["user", "assistant"] * 2
    assert [c["id"] for c in client.get("/api/chat/conversations").json()] == [cid]
    client.patch(f"/api/chat/conversations/{cid}", json={"title": "Spending"})
    assert client.get("/api/chat/conversations").json()[0]["title"] == "Spending"
    assert client.delete(f"/api/chat/conversations/{cid}").status_code == 204
    assert client.get("/api/chat/conversations").json() == []


def test_each_device_sees_only_its_own_chats(client, monkeypatch):
    fake_claude(monkeypatch)
    cid = client.post("/api/chat", json={"message": "mine"}).json()["conversation_id"]
    other = client.__class__(client.app)  # fresh cookie jar = another phone
    assert other.get("/api/chat/conversations").json() == []
    assert other.get(f"/api/chat/conversations/{cid}").status_code == 404
    assert other.delete(f"/api/chat/conversations/{cid}").status_code == 404
    assert other.post("/api/chat", json={"message": "x", "conversation_id": cid}).status_code == 404
    assert len(client.get("/api/chat/conversations").json()) == 1


def test_failed_question_leaves_no_empty_chat(client):
    client.put("/api/ai/settings", json={"provider": "ollama"})
    assert client.post("/api/chat", json={"message": "hi"}).status_code == 502
    assert client.get("/api/chat/conversations").json() == []
    client.put("/api/ai/settings", json={"provider": "claude"})


def test_requires_claude_provider(client):
    client.put("/api/ai/settings", json={"provider": "ollama"})
    assert client.post("/api/chat", json={"message": "hi"}).status_code == 502
