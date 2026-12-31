import pytest

from app import auth

R = {"x-test-remote": "1"}  # pretend the request comes from a phone on the LAN


@pytest.fixture(autouse=True)
def _reset():
    auth._fails.clear()
    yield
    auth._fails.clear()


def test_local_needs_nothing(client):
    assert client.get("/api/accounts").status_code == 200
    r = client.get("/api/auth/status").json()
    assert r["authed"] is True and r["local"] and not r["passcode_set"] and r["who"] == "p1"


def test_lan_blocked_until_passcode_set(client):
    r = client.get("/api/accounts", headers=R)
    assert r.status_code == 401 and r.json()["auth"] == "setup"
    assert client.put("/api/auth/passcode", json={"passcode": "1234"}, headers=R).status_code == 403  # phone can't set it


def test_login_flow(client):
    assert client.put("/api/auth/passcode", json={"passcode": "4821"}).status_code == 204
    assert client.get("/api/accounts", headers=R).json()["auth"] == "login"
    assert client.post("/api/auth/login", json={"passcode": "nope"}, headers=R).status_code == 401
    r = client.post("/api/auth/login", json={"passcode": "4821"}, headers=R)
    assert r.status_code == 204 and "httponly" in r.headers["set-cookie"].lower()
    assert client.get("/api/accounts", headers=R).status_code == 200            # cookie kept by the client
    assert client.get("/api/auth/status", headers=R).json()["authed"] is True
    # changing the passcode signs every device out
    client.put("/api/auth/passcode", json={"passcode": "9999"})
    assert client.get("/api/accounts", headers=R).status_code == 401
    # a forged cookie doesn't work
    client.cookies.set(auth.COOKIE, "0" * 64)
    assert client.get("/api/accounts", headers=R).status_code == 401


def test_lockout_after_5_wrong(client):
    client.put("/api/auth/passcode", json={"passcode": "4821"})
    for _ in range(5):
        client.post("/api/auth/login", json={"passcode": "0000"}, headers=R)
    r = client.post("/api/auth/login", json={"passcode": "4821"}, headers=R)
    assert r.status_code == 429


def test_only_mac_can_remove(client):
    client.put("/api/auth/passcode", json={"passcode": "4821"})
    client.post("/api/auth/login", json={"passcode": "4821"}, headers=R)
    assert client.put("/api/auth/passcode", json={"passcode": None}, headers=R).status_code == 403
    assert client.put("/api/auth/passcode", json={"passcode": None}).status_code == 204
    assert client.put("/api/auth/passcode", json={"passcode": "12"}).status_code == 422  # too short
