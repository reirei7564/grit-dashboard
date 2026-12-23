import subprocess
import threading

import pytest

import config
from services import db, server


class FakePopen:
    instances = []

    def __init__(self, args, **kwargs):
        self.args = args
        self.kwargs = kwargs
        self.terminated = False
        FakePopen.instances.append(self)

    def poll(self):
        return 0 if self.terminated else None

    def terminate(self):
        self.terminated = True


@pytest.fixture
def fake_launch(monkeypatch):
    FakePopen.instances = []
    monkeypatch.setattr(server.subprocess, "Popen", FakePopen)
    monkeypatch.setattr(server.os, "name", "nt")
    if not hasattr(subprocess, "CREATE_NEW_CONSOLE"):
        monkeypatch.setattr(server.subprocess, "CREATE_NEW_CONSOLE", 0x10, raising=False)
        monkeypatch.setattr(server.subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
        monkeypatch.setattr(server.subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200, raising=False)
    return FakePopen.instances


@pytest.fixture
def running(monkeypatch):
    state = {"running": False}
    monkeypatch.setattr(server, "is_server_running", lambda: state["running"])
    return state


def write_log(text):
    config.SERVER_LOG_FILE.write_text(text, encoding="utf-8")


def test_start_uses_start_bat_in_server_dir(auth_client, fake_launch, running):
    response = auth_client.post("/api/control/start")
    assert response.status_code == 200 and response.json()["started"] is True
    proc = fake_launch[0]
    assert proc.args == ["cmd.exe", "/c", str(config.START_BAT)]
    assert proc.kwargs["cwd"] == str(config.SERVER_DIR)
    state = auth_client.get("/api/control").json()
    assert state["desired_running"] is True and state["start_pending"] is True
    assert any(e["action"] == "start" for e in auth_client.get("/api/events?category=server").json()["events"])


def test_start_when_already_running(auth_client, fake_launch, running):
    running["running"] = True
    data = auth_client.post("/api/control/start").json()
    assert data["started"] is False and not fake_launch


def test_start_missing_start_bat(auth_client, fake_launch, running):
    config.START_BAT.unlink()
    response = auth_client.post("/api/control/start")
    assert response.status_code == 500 and "start.bat" in response.json()["detail"]


def test_stop_graceful_with_warning(monkeypatch, auth_client, running):
    running["running"] = True
    commands = []

    def fake_rcon(cmd, use_cache=True):
        commands.append(cmd)
        if cmd == "stop":
            running["running"] = False
        return "ok"

    monkeypatch.setattr(server, "execute_rcon", fake_rcon)
    monkeypatch.setattr(server.time, "sleep", lambda s: None)
    result = server.request_server_stop(actor="tester", warn_seconds=10, wait=True)
    assert result["stopped"] is True
    assert commands[0] == "say [GRIT] Server stopping in 10 seconds."
    assert "say [GRIT] Server stopping in 1 second." in commands
    assert commands[-1] == "stop"
    state = server.get_control_state()
    assert state["desired_running"] is False and state["operation"] is None


def test_stop_when_not_running(auth_client, running):
    data = auth_client.post("/api/control/stop").json()
    assert data["stopped"] is False


def test_stop_timeout_does_not_force_kill(monkeypatch, running):
    running["running"] = True
    monkeypatch.setattr(server, "execute_rcon", lambda cmd, use_cache=True: "ok")
    monkeypatch.setattr(server, "_wait_for_exit", lambda timeout: False)
    with pytest.raises(RuntimeError, match="강제 종료는 하지 않았습니다"):
        server.request_server_stop(wait=True)
    assert "stop failed" in server.get_control_state()["last_action"]


def test_restart_stops_then_launches(monkeypatch, fake_launch, running):
    running["running"] = True

    def fake_rcon(cmd, use_cache=True):
        if cmd == "stop":
            running["running"] = False
        return "ok"

    monkeypatch.setattr(server, "execute_rcon", fake_rcon)
    server.request_server_restart(actor="tester", wait=True)
    assert len(fake_launch) == 1
    assert server.get_control_state()["last_action"].startswith("restarted")


def test_concurrent_operations_rejected(monkeypatch, auth_client, running):
    running["running"] = True
    gate = threading.Event()
    monkeypatch.setattr(server, "_announce", lambda warn, verb: gate.wait(5))
    monkeypatch.setattr(server, "_stop_and_wait", lambda timeout=0: running.update(running=False))
    first = auth_client.post("/api/control/restart", json={"warn_seconds": 30})
    assert first.status_code == 200
    try:
        assert auth_client.post("/api/control/start").status_code == 409
        assert auth_client.post("/api/control/stop").status_code == 409
        assert auth_client.get("/api/control").json()["operation"] == "restarting"
    finally:
        monkeypatch.setattr(server.subprocess, "Popen", FakePopen)
        monkeypatch.setattr(server.os, "name", "nt")
        gate.set()
    for _ in range(50):
        if server.get_control_state()["operation"] is None:
            break
        threading.Event().wait(0.05)
    assert server.get_control_state()["operation"] is None


@pytest.mark.parametrize("log, expected", [
    ("[INFO]: Stopping the server\n[INFO]: Saving worlds\n", "graceful"),
    ("[INFO]: Stopping server\n", "graceful"),
    ("[INFO]: Done (5s)\n[INFO]: player joined\n", "crash"),
    ("[ERROR]: The server has stopped responding! This is (probably) not a Paper bug.\n[INFO]: Stopping server\n", "crash"),
    ("java.lang.OutOfMemoryError: Java heap space\n", "crash"),
])
def test_classify_last_shutdown(log, expected):
    write_log(log)
    assert server.classify_last_shutdown() == expected


def _simulate_exit(running, log):
    running["running"] = True
    server.auto_restart_watchdog()
    assert server._state["was_running"] is True
    running["running"] = False
    write_log(log)
    server.auto_restart_watchdog()


def test_watchdog_restarts_after_crash(fake_launch, running):
    server.set_auto_restart(True)
    _simulate_exit(running, "[INFO]: Done\n")
    assert len(fake_launch) == 1
    assert server.get_control_state()["last_action"] == "automatic restart requested"
    actions = [e["action"] for e in db.get_events(category="server")]
    assert "crash_detected" in actions and "start" in actions


def test_watchdog_does_not_restart_after_graceful_stop(fake_launch, running):
    server.set_auto_restart(True)
    _simulate_exit(running, "[INFO]: Stopping the server\n")
    assert not fake_launch
    state = server.get_control_state()
    assert state["desired_running"] is False and state["last_action"] == "stopped outside GRIT"


def test_watchdog_respects_auto_restart_off(fake_launch, running):
    server.set_auto_restart(False)
    server.set_desired_running(True)
    _simulate_exit(running, "[INFO]: Done\n")
    assert not fake_launch
    assert "crash detected" in server.get_control_state()["last_action"]


def test_watchdog_crash_loop_protection(fake_launch, running):
    server.set_auto_restart(True)
    for _ in range(config.CRASH_RESTART_LIMIT + 1):
        server.set_desired_running(True)
        _simulate_exit(running, "[INFO]: Done\n")
    assert len(fake_launch) == config.CRASH_RESTART_LIMIT
    state = server.get_control_state()
    assert state["last_action"] == "crash loop detected" and "자동 재시작을 멈췄습니다" in state["last_error"]


def test_watchdog_closes_lingering_pause_window(fake_launch, running):
    server.start_server()
    launcher = fake_launch[0]
    _simulate_exit(running, "[INFO]: Stopping the server\n")
    assert launcher.terminated is True


def test_start_failure_detected(monkeypatch, fake_launch, running):
    server.start_server()
    monkeypatch.setattr(server, "START_GRACE_SECONDS", -1)
    server.auto_restart_watchdog()
    assert "시작되지 않았습니다" in server.get_control_state()["last_error"]


def test_settings_persist_across_dashboard_restart(auth_client, running, fake_launch):
    assert auth_client.post("/api/control/auto-restart", json={"enabled": True}).json()["auto_restart_enabled"] is True
    assert auth_client.post("/api/control/auto-start", json={"enabled": True}).json()["auto_start_on_launch"] is True
    server._state["auto_restart_enabled"] = False  # 메모리 상태 초기화 = 대시보드 재시작
    server.init_control()
    assert server.get_control_state()["auto_restart_enabled"] is True
    assert len(fake_launch) == 1  # auto start 설정으로 서버도 시작됨


def test_process_cpu_uses_cached_process(monkeypatch):
    class Proc:
        pid = 42
        calls = 0

        def is_running(self):
            return True

        def status(self):
            return "running"

    proc = Proc()
    server._cached_proc = proc
    assert server.find_server_process() is proc
