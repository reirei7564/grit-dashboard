import sqlite3
from contextlib import closing

from conftest import ADMIN_PASSWORD, ADMIN_USER, make_client

import config


def test_unauthenticated_api_is_blocked(client):
    assert client.get("/api/health").status_code == 401
    assert client.post("/api/control/start").status_code == 401
    assert client.get("/api/backups").status_code == 401


def test_root_redirects_to_login_and_login_page_is_public(client):
    response = client.get("/", follow_redirects=False)
    assert response.status_code == 303 and response.headers["location"] == "/login"
    assert client.get("/login").status_code == 200
    assert client.get("/static/app.js").status_code == 200


def test_status_reports_setup_required(client):
    data = client.get("/api/auth/status").json()
    assert data == {**data, "authenticated": False, "setup_required": True, "setup_allowed": True}


def test_setup_only_from_localhost():
    with make_client(ip="192.168.0.50") as remote:
        assert remote.get("/api/auth/status").json()["setup_allowed"] is False
        response = remote.post("/api/auth/setup", json={"username": "admin", "password": ADMIN_PASSWORD})
        assert response.status_code == 403


def test_setup_rejects_weak_password(client):
    for bad in ("short", "aaaaaaaaaaaa", "admin-password-1"):
        response = client.post("/api/auth/setup", json={"username": "admin", "password": bad})
        assert response.status_code == 400, bad


def test_setup_creates_admin_once(auth_client):
    response = auth_client.post("/api/auth/setup", json={"username": "other", "password": "Another-Pass-999"})
    assert response.status_code == 400
    assert auth_client.get("/api/health").status_code == 200


def test_password_stored_hashed_and_session_token_hashed(auth_client):
    with closing(sqlite3.connect(config.DATABASE_PATH)) as conn:
        stored = conn.execute("SELECT password_hash FROM users").fetchone()[0]
        token_hashes = [row[0] for row in conn.execute("SELECT token_hash FROM auth_sessions")]
    assert stored.startswith("scrypt$") and ADMIN_PASSWORD not in stored
    raw_token = auth_client.cookies.get("grit_session")
    assert raw_token and raw_token not in token_hashes


def test_login_logout_flow(auth_client):
    with make_client() as fresh:
        assert fresh.post("/api/auth/login", json={"username": ADMIN_USER, "password": "wrong-password"}).status_code == 401
        response = fresh.post("/api/auth/login", json={"username": ADMIN_USER, "password": ADMIN_PASSWORD})
        assert response.status_code == 200
        cookie = response.headers["set-cookie"].lower()
        assert "httponly" in cookie and "samesite=strict" in cookie
        fresh.headers["X-CSRF-Token"] = response.json()["csrf_token"]
        assert fresh.get("/api/health").status_code == 200
        assert fresh.post("/api/auth/logout").status_code == 200
        assert fresh.get("/api/health").status_code == 401


def test_login_lockout_after_repeated_failures(auth_client):
    with make_client(ip="10.0.0.9") as attacker:
        for _ in range(3):
            assert attacker.post("/api/auth/login", json={"username": ADMIN_USER, "password": "nope-nope-1"}).status_code == 401
        response = attacker.post("/api/auth/login", json={"username": ADMIN_USER, "password": ADMIN_PASSWORD})
        assert response.status_code == 429
        assert "Retry-After" in response.headers


def test_unknown_user_gets_same_error(auth_client):
    with make_client() as fresh:
        response = fresh.post("/api/auth/login", json={"username": "ghost", "password": ADMIN_PASSWORD})
        assert response.status_code == 401
        assert response.json()["detail"] == "아이디 또는 비밀번호가 올바르지 않습니다."


def test_csrf_token_required_for_state_changes(auth_client):
    token = auth_client.headers.pop("X-CSRF-Token")
    assert auth_client.put("/api/backups/settings", json={"interval_hours": 6}).status_code == 403
    auth_client.headers["X-CSRF-Token"] = "forged"
    assert auth_client.put("/api/backups/settings", json={"interval_hours": 6}).status_code == 403
    auth_client.headers["X-CSRF-Token"] = token
    assert auth_client.put("/api/backups/settings", json={"interval_hours": 6}).status_code == 200


def test_cross_origin_requests_rejected(auth_client):
    response = auth_client.put("/api/backups/settings", json={"interval_hours": 6},
                               headers={"Origin": "http://evil.example"})
    assert response.status_code == 403
    response = auth_client.put("/api/backups/settings", json={"interval_hours": 6},
                               headers={"Origin": "http://127.0.0.1:8000"})
    assert response.status_code == 200


def test_untrusted_host_header_rejected(client):
    response = client.get("/api/auth/status", headers={"Host": "attacker.example"})
    assert response.status_code == 400


def test_security_headers(client):
    response = client.get("/login")
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "script-src 'self'" in response.headers["content-security-policy"]


def test_api_docs_disabled_by_default(auth_client):
    assert auth_client.get("/docs").status_code == 404
    assert auth_client.get("/openapi.json").status_code == 404


def test_password_change_revokes_other_sessions(auth_client):
    with make_client() as other:
        login = other.post("/api/auth/login", json={"username": ADMIN_USER, "password": ADMIN_PASSWORD})
        assert login.status_code == 200
        assert other.get("/api/health").status_code == 200

        bad = auth_client.post("/api/auth/password", json={"current_password": "wrong-one-12", "new_password": "Brand-New-Pass-42"})
        assert bad.status_code == 401
        response = auth_client.post("/api/auth/password",
                                    json={"current_password": ADMIN_PASSWORD, "new_password": "Brand-New-Pass-42"})
        assert response.status_code == 200
        auth_client.headers["X-CSRF-Token"] = response.json()["csrf_token"]

        assert other.get("/api/health").status_code == 401
        assert auth_client.get("/api/health").status_code == 200
        relog = other.post("/api/auth/login", json={"username": ADMIN_USER, "password": "Brand-New-Pass-42"})
        assert relog.status_code == 200


def test_audit_log_records_actions(auth_client):
    auth_client.put("/api/backups/settings", json={"interval_hours": 12})
    events = auth_client.get("/api/events?category=audit").json()["events"]
    assert any(e["action"] == "PUT /api/backups/settings" and e["actor"] == ADMIN_USER for e in events)
    auth_events = auth_client.get("/api/events?category=auth").json()["events"]
    assert any(e["action"] == "setup" for e in auth_events)


def test_non_ascii_csrf_token_is_rejected_not_crash():
    from services import auth
    # 서버는 헤더를 latin-1로 디코딩하므로 비ASCII 문자가 그대로 들어올 수 있다.
    assert auth.csrf_matches({"csrf_token": "abc"}, "í\x80") is False
    assert auth.csrf_matches({"csrf_token": "abc"}, "abc") is True


def test_failed_login_tracking_does_not_grow_forever(monkeypatch):
    from services import auth
    auth.reset_rate_limits()
    monkeypatch.setattr(auth.time, "time", lambda: 1_000_000.0)
    for i in range(1500):
        auth._record_failure(f"10.0.{i // 250}.{i % 250}", f"user{i}")
    monkeypatch.setattr(auth.time, "time", lambda: 1_000_000.0 + auth.LOGIN_LOCK_MINUTES * 60 + 1)
    auth._record_failure("10.9.9.9", "late")
    assert len(auth._failures) <= 2
    auth.reset_rate_limits()
