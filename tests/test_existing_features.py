"""기존 기능(상태, 플레이어, 콘솔, 로그, 통계)이 그대로 동작하는지 확인하는 회귀 테스트."""
import pytest

import config


@pytest.fixture
def fake_rcon(monkeypatch):
    calls = []

    def fake(command, use_cache=True):
        calls.append(command)
        if command == "list":
            return "There are 2 of a max of 20 players online: Steve, Alex"
        if command == "tps":
            return "TPS from last 1m, 5m, 15m: 19.8, 20.0, 20.0"
        if command == "mspt":
            return "Server tick times (avg/min/max) from last 5s, 10s, 1m:\n◴ 3.2/1.0/9.0, 3.0/1.0/9.0, 3.1/1.0/9.0"
        if command == "version":
            return "This server is running Paper version 26.4.1"
        return f"ok: {command}"

    import services.rcon as rcon_module
    for module_name in ("services.rcon", "routers.world", "routers.players", "routers.console",
                        "services.monitoring", "services.backup"):
        module = __import__(module_name, fromlist=["x"])
        if hasattr(module, "execute_rcon"):
            monkeypatch.setattr(module, "execute_rcon", fake)
    monkeypatch.setattr(rcon_module, "execute_rcon", fake)
    return calls


@pytest.fixture
def server_running(monkeypatch):
    import services.server as server
    info = {"running": True, "pid": 1234, "memory_mb": 1500.0, "cpu_percent": 12.0, "uptime_seconds": 60}
    monkeypatch.setattr(server, "get_server_process_info", lambda: dict(info))
    monkeypatch.setattr(server, "is_server_running", lambda: True)
    for module_name in ("routers.world", "services.monitoring", "routers.backups", "services.backup"):
        module = __import__(module_name, fromlist=["x"])
        if hasattr(module, "get_server_process_info"):
            monkeypatch.setattr(module, "get_server_process_info", lambda: dict(info))
        if hasattr(module, "is_server_running"):
            monkeypatch.setattr(module, "is_server_running", lambda: True)


def test_health_offline(auth_client):
    data = auth_client.get("/api/health").json()
    assert data["api_status"] == "running"
    assert data["minecraft_status"] == "offline"
    assert data["players"] == {"online": 0, "max": 0, "names": []}


def test_health_online_with_players(auth_client, fake_rcon, server_running):
    data = auth_client.get("/api/health").json()
    assert data["minecraft_status"] == "online"
    assert data["rcon_status"] == "connected"
    assert data["players"]["names"] == ["Steve", "Alex"]
    assert auth_client.get("/api/status").json()["status"] == "online"
    assert auth_client.get("/api/players").json()["online"] == 2


def test_world_info(auth_client, fake_rcon, server_running):
    data = auth_client.get("/api/world").json()
    assert data["world_name"] == "world" and data["world_exists"] is True
    assert data["properties"]["max-players"] == "20"
    assert "Paper" in data["server_version"]


def test_player_actions(auth_client, fake_rcon, server_running):
    assert auth_client.post("/api/players/Steve/kick").json()["success"] is True
    assert "kick Steve Removed by server admin" in fake_rcon
    assert auth_client.post("/api/players/Nobody/kick").status_code == 404
    assert auth_client.post("/api/players/bad name!/op").status_code in (400, 404)
    for method, action, expected in (("post", "whitelist", "whitelist add Alex"), ("delete", "whitelist", "whitelist remove Alex"),
                                     ("post", "op", "op Alex"), ("delete", "op", "deop Alex")):
        response = getattr(auth_client, method)(f"/api/players/Alex/{action}")
        assert response.status_code == 200 and expected in fake_rcon


def test_console_allowlist(auth_client, fake_rcon):
    response = auth_client.post("/api/console", json={"command": "/say hello"})
    assert response.status_code == 200 and response.json()["command"] == "say hello"
    assert auth_client.post("/api/console", json={"command": "stop"}).status_code == 403
    assert auth_client.post("/api/console", json={"command": "op Steve"}).status_code == 403
    assert auth_client.post("/api/console", json={"command": "say a; stop"}).status_code == 422
    events = auth_client.get("/api/events?category=console").json()["events"]
    assert events[0]["detail"] == "say hello"


def test_logs_tail_and_offset(auth_client):
    log = config.SERVER_LOG_FILE
    data = auth_client.get("/api/logs").json()
    assert data["logs"] and data["offset"] > 0
    with log.open("a", encoding="utf-8") as f:
        f.write("[00:00:01] new line\n")
    newer = auth_client.get(f"/api/logs?offset={data['offset']}").json()
    assert newer["logs"] == ["[00:00:01] new line"]


def test_stats_snapshot_and_history(auth_client, fake_rcon, server_running):
    data = auth_client.get("/api/stats").json()
    assert data["tps"] == 19.8 and data["mspt"] == 3.2 and data["players_online"] == 2
    from services import db
    db.record_metric(10, 50, 1000, 20.0, 2.0, players_online=1, server_online=True)
    history = auth_client.get("/api/stats/history?hours=24").json()
    assert len(history["points"]) == 1 and history["points"][0]["players_online"] == 1
    summary = auth_client.get("/api/stats/summary?hours=24").json()
    assert summary["uptime_percent"] == 100.0 and summary["peak_players"] == 1
