import socket
import struct
import threading
import time
from contextlib import closing
from datetime import timedelta

import pytest

from services import db


def _set_session_times(name, joined, seen):
    with db.connect() as conn:
        conn.execute("UPDATE player_sessions SET joined_at=?, last_seen_at=? WHERE player_name=? AND left_at IS NULL",
                     (joined.isoformat(), seen.isoformat(), name))


def test_sessions_open_and_close():
    db.observe_players(["Steve", "Alex"])
    analytics = {p["player_name"]: p for p in db.get_player_analytics()}
    assert analytics["Steve"]["online"] and analytics["Alex"]["online"]
    db.observe_players(["Steve"])
    analytics = {p["player_name"]: p for p in db.get_player_analytics()}
    assert analytics["Alex"]["online"] is False and analytics["Alex"]["sessions"] == 1
    db.observe_players([], server_online=False)  # 서버 종료 시 모두 퇴장 처리
    assert db.get_player_totals()["online_now"] == 0


def test_stale_sessions_closed_at_last_seen():
    db.observe_players(["Steve"])
    now = db.utcnow()
    # 3시간 전 접속, 2시간 전에 마지막으로 확인된 뒤 대시보드가 꺼졌던 상황
    _set_session_times("Steve", now - timedelta(hours=3), now - timedelta(hours=2))
    assert db.close_stale_sessions() == 1
    steve = db.get_player_analytics()[0]
    assert steve["online"] is False
    assert 3590 <= steve["playtime_seconds"] <= 3610  # 1시간만 계산 (꺼져 있던 2시간은 제외)


def test_player_stats_details(auth_client):
    db.observe_players(["Steve"])
    now = db.utcnow()
    _set_session_times("Steve", now - timedelta(minutes=30), now)
    db.observe_players([])
    db.observe_players(["Steve"])
    data = auth_client.get("/api/players/analytics/history").json()
    steve = data["players"][0]
    assert steve["sessions"] == 2 and steve["online"] is True
    assert steve["longest_session_seconds"] >= 1790
    assert data["totals"]["unique_players"] == 1 and data["totals"]["online_now"] == 1
    sessions = auth_client.get("/api/players/Steve/sessions").json()["sessions"]
    assert len(sessions) == 2 and sessions[0]["left_at"] is None
    daily = auth_client.get("/api/players/analytics/daily?days=7&tz_offset_minutes=540").json()["days"]
    assert len(daily) == 7 and daily[-1]["unique_players"] == 1 and daily[-1]["sessions"] == 2


def test_metrics_retention_and_downsampling():
    db.record_metric(10, 20, 100, 20.0, 1.0, players_online=0, server_online=True)
    with db.connect() as conn:
        old = (db.utcnow() - timedelta(days=40)).isoformat()
        conn.execute("INSERT INTO metrics(recorded_at,cpu_percent,memory_percent,server_memory_mb) VALUES(?,1,1,1)", (old,))
        recent = db.utcnow() - timedelta(hours=1)
        rows = [((recent + timedelta(seconds=i)).isoformat(), i % 100, 50, 1000, 20.0, 2.0, i % 5, 1) for i in range(1500)]
        conn.executemany("INSERT INTO metrics(recorded_at,cpu_percent,memory_percent,server_memory_mb,tps,mspt,"
                         "players_online,server_online) VALUES(?,?,?,?,?,?,?,?)", rows)
    assert db.prune_metrics(30) == 1
    points = db.get_metrics_history(24)
    assert len(points) <= 720 and max(p["players_online"] for p in points) == 4
    summary = db.get_metrics_summary(24)
    assert summary["samples"] == 1501 and summary["peak_players"] == 4 and summary["uptime_percent"] == 100.0


def test_migration_from_old_schema(tmp_path, monkeypatch):
    import sqlite3
    path = tmp_path / "old.db"
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript("""
        CREATE TABLE metrics (id INTEGER PRIMARY KEY AUTOINCREMENT, recorded_at TEXT NOT NULL, cpu_percent REAL NOT NULL,
            memory_percent REAL NOT NULL, server_memory_mb REAL NOT NULL, tps REAL, mspt REAL);
        CREATE TABLE player_sessions (id INTEGER PRIMARY KEY AUTOINCREMENT, player_name TEXT NOT NULL,
            joined_at TEXT NOT NULL, left_at TEXT, duration_seconds REAL);
        INSERT INTO player_sessions(player_name, joined_at, left_at, duration_seconds)
            VALUES('Old', '2026-12-20T10:00:00+00:00', '2026-12-20T11:00:00+00:00', 3600);
        """)
        conn.commit()
    monkeypatch.setattr(db, "DATABASE_PATH", path)
    db.init_db()
    db.init_db()  # 두 번 실행해도 안전
    assert db.get_player_analytics()[0]["playtime_seconds"] == 3600


# RCON client against a fake server

class FakeRconServer(threading.Thread):
    def __init__(self, password="secret"):
        super().__init__(daemon=True)
        self.password = password
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen()
        self.port = self.sock.getsockname()[1]
        self.connections = 0
        self.dropped = 0

    def _send(self, conn, req_id, req_type, body):
        payload = struct.pack("<ii", req_id, req_type) + body.encode() + b"\x00\x00"
        conn.sendall(struct.pack("<i", len(payload)) + payload)

    def run(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            self.connections += 1
            threading.Thread(target=self.handle, args=(conn,), daemon=True).start()

    def handle(self, conn):
        # 바닐라 RconClient처럼 동작: read 한 번(최대 1460바이트)에 패킷이 정확히 하나여야 하고,
        # 두 패킷이 붙어 오면 연결을 끊는다.
        with conn:
            while True:
                time.sleep(0.05)  # 클라이언트가 연달아 보낸 패킷이 한 번에 읽히도록
                data = conn.recv(1460)
                if len(data) < 14:
                    return
                (length,) = struct.unpack("<i", data[:4])
                if length != len(data) - 4:
                    self.dropped += 1
                    return
                data = data[4:]
                req_id, req_type = struct.unpack("<ii", data[:8])
                body = data[8:-2].decode()
                if req_type == 3:
                    self._send(conn, req_id if body == self.password else -1, 2, "")
                elif req_type == 2:
                    if body == "big":
                        for chunk in ("A" * 4096, "B" * 4096, "C" * 10):  # 다중 패킷 응답
                            self._send(conn, req_id, 0, chunk)
                    elif body == "list":
                        self._send(conn, req_id, 0, "There are 1 of a max of 20 players online: \u00a7aSteve")
                    else:
                        self._send(conn, req_id, 0, f"echo:{body}")
                else:
                    self._send(conn, req_id, 0, f"Unknown request {req_type:x}")


@pytest.fixture
def fake_rcon_server(monkeypatch):
    import services.rcon as rcon
    srv = FakeRconServer()
    srv.start()
    monkeypatch.setattr(rcon, "RCON_PORT", srv.port)
    monkeypatch.setattr(rcon, "RCON_PASSWORD", "secret")
    rcon.reset_connection()
    yield srv
    rcon.reset_connection()
    srv.sock.close()


def test_rcon_client_reuses_connection_and_handles_multipacket(fake_rcon_server):
    import services.rcon as rcon
    assert rcon.execute_rcon("say hi") == "echo:say hi"
    assert rcon.execute_rcon("big") == "A" * 4096 + "B" * 4096 + "C" * 10
    assert rcon.get_player_data() == {"online": 1, "max": 20, "names": ["Steve"]}  # 색상 코드 제거
    for _ in range(10):
        rcon.execute_rcon("list", use_cache=False)
    assert fake_rcon_server.connections == 1
    assert fake_rcon_server.dropped == 0  # 패킷을 붙여 보내서 서버가 연결을 끊은 적이 없어야 함


def test_backup_retries_save_on_and_reports_failure(monkeypatch):
    from services import backup
    calls = []

    def flaky(cmd, use_cache=True):
        calls.append(cmd)
        if cmd == "save-on":
            raise backup.RconError("connection closed")
        return "ok"

    monkeypatch.setattr(backup, "execute_rcon", flaky)
    monkeypatch.setattr(backup, "is_server_running", lambda: True)
    monkeypatch.setattr(backup.time, "sleep", lambda s: None)
    backup.create_backup()
    assert calls.count("save-on") == 4
    assert "save-on" in backup.get_status()["last_error"]
    assert db.get_events(category="backup")[-1]["action"] in ("save_on_failed", "create")
    assert any(e["action"] == "save_on_failed" for e in db.get_events(category="backup"))


def test_rcon_wrong_password(fake_rcon_server, monkeypatch):
    import services.rcon as rcon
    monkeypatch.setattr(rcon, "RCON_PASSWORD", "wrong")
    with pytest.raises(rcon.RconError, match="인증 실패"):
        rcon.execute_rcon("list")


def test_rcon_unreachable_fails_fast(monkeypatch):
    import time

    import services.rcon as rcon
    monkeypatch.setattr(rcon, "RCON_PORT", 1)
    start = time.time()
    with pytest.raises(rcon.RconError):
        rcon.execute_rcon("list")
    assert time.time() - start < 15
