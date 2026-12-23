from datetime import datetime, timedelta

import pytest

from services import scheduler


def test_validation_errors():
    base = {"name": "x", "action": "restart", "kind": "daily", "time_of_day": "04:00"}
    scheduler.validate_schedule(base)
    for bad in ({"action": "format-disk"}, {"kind": "weekly"}, {"time_of_day": "25:00"}, {"time_of_day": "4am"},
                {"weekdays": "78"}, {"name": ""}, {"warn_seconds": 9999}):
        with pytest.raises(ValueError):
            scheduler.validate_schedule({**base, **bad})
    with pytest.raises(ValueError):
        scheduler.validate_schedule({"name": "i", "action": "backup", "kind": "interval", "interval_minutes": 1})
    with pytest.raises(ValueError, match="허용되지 않은"):
        scheduler.validate_schedule({"name": "c", "action": "command", "kind": "interval", "interval_minutes": 60,
                                     "command": "stop"})
    with pytest.raises(ValueError):
        scheduler.validate_schedule({"name": "c", "action": "command", "kind": "interval", "interval_minutes": 60,
                                     "command": "say hi; stop"})


def test_next_run_daily_with_weekdays():
    sched = {"kind": "daily", "time_of_day": "04:00", "weekdays": "0123456"}
    wed_morning = datetime(2026, 12, 23, 3, 0)  # 수요일 03:00
    assert scheduler.compute_next_run(sched, wed_morning) == datetime(2026, 12, 23, 4, 0)
    assert scheduler.compute_next_run(sched, datetime(2026, 12, 23, 4, 0)) == datetime(2026, 12, 24, 4, 0)
    weekend = {**sched, "weekdays": "56"}  # 토, 일
    assert scheduler.compute_next_run(weekend, wed_morning) == datetime(2026, 12, 26, 4, 0)


def test_next_run_interval():
    now = datetime(2026, 12, 24, 10, 0)
    sched = {"kind": "interval", "interval_minutes": 30, "last_run_at": None}
    assert scheduler.compute_next_run(sched, now) == now + timedelta(minutes=30)
    sched["last_run_at"] = (now - timedelta(minutes=10)).isoformat()
    assert scheduler.compute_next_run(sched, now) == now + timedelta(minutes=20)
    sched["last_run_at"] = (now - timedelta(hours=5)).isoformat()  # 꺼져 있던 동안 놓친 실행은 몰아서 안 함
    assert scheduler.compute_next_run(sched, now) == now + timedelta(minutes=1)


def test_crud_via_api(auth_client):
    response = auth_client.post("/api/schedules", json={
        "name": "Nightly restart", "action": "restart", "kind": "daily", "time_of_day": "04:00",
        "weekdays": "0123456", "warn_seconds": 60})
    assert response.status_code == 200, response.text
    sched = response.json()["schedule"]
    assert sched["next_run_at"] and sched["enabled"] is True and sched["warn_seconds"] == 60

    bad = auth_client.post("/api/schedules", json={"name": "bad", "action": "command", "kind": "interval",
                                                   "interval_minutes": 60, "command": "stop"})
    assert bad.status_code == 400

    updated = auth_client.put(f"/api/schedules/{sched['id']}", json={"enabled": False}).json()["schedule"]
    assert updated["enabled"] is False and updated["next_run_at"] is None
    updated = auth_client.put(f"/api/schedules/{sched['id']}", json={"enabled": True, "time_of_day": "05:30"}).json()["schedule"]
    assert updated["time_of_day"] == "05:30" and updated["next_run_at"].endswith("05:30:00")

    assert len(auth_client.get("/api/schedules").json()["schedules"]) == 1
    assert auth_client.delete(f"/api/schedules/{sched['id']}").status_code == 200
    assert auth_client.delete(f"/api/schedules/{sched['id']}").status_code == 404
    assert auth_client.put("/api/schedules/999", json={"enabled": False}).status_code == 404


def _wait_idle(schedule_id, timeout=5):
    import time
    end = time.time() + timeout
    while time.time() < end:
        if not scheduler.get_schedule(schedule_id)["running"] and scheduler.get_schedule(schedule_id)["last_result"]:
            return scheduler.get_schedule(schedule_id)
        time.sleep(0.05)
    raise AssertionError("schedule did not finish")


def test_tick_runs_due_schedule_once(monkeypatch):
    executed = []
    monkeypatch.setattr(scheduler, "execute_action", lambda s, actor: executed.append((s["id"], actor)) or "done")
    sched = scheduler.create_schedule({"name": "Hourly backup", "action": "backup", "kind": "interval",
                                       "interval_minutes": 60})
    future = datetime.now() + timedelta(minutes=61)
    assert scheduler.scheduler_tick(future) == [sched["id"]]
    result = _wait_idle(sched["id"])
    assert executed == [(sched["id"], "schedule:Hourly backup")]
    assert result["last_result"] == "ok: done"
    assert datetime.fromisoformat(result["next_run_at"]) > future
    assert scheduler.scheduler_tick(future) == []  # 같은 시각에 다시 실행되지 않음


def test_disabled_schedule_not_run(monkeypatch):
    monkeypatch.setattr(scheduler, "execute_action", lambda s, a: pytest.fail("should not run"))
    scheduler.create_schedule({"name": "off", "action": "backup", "kind": "interval", "interval_minutes": 5,
                               "enabled": False})
    assert scheduler.scheduler_tick(datetime.now() + timedelta(days=1)) == []


def test_failure_recorded(monkeypatch):
    monkeypatch.setattr(scheduler, "execute_action", lambda s, a: (_ for _ in ()).throw(RuntimeError("rcon down")))
    sched = scheduler.create_schedule({"name": "msg", "action": "broadcast", "kind": "interval",
                                       "interval_minutes": 30, "command": "hello"})
    assert scheduler.run_now(sched["id"], wait=True) == "error: rcon down"
    from services import db
    assert db.get_events(category="schedule")[0]["action"] == "run_failed"


def test_real_actions(monkeypatch):
    from services import backup, server
    sent = []
    monkeypatch.setattr(scheduler, "execute_rcon", lambda cmd, use_cache=True: sent.append(cmd) or "ok")
    monkeypatch.setattr(server, "is_server_running", lambda: False)

    restart = scheduler.create_schedule({"name": "r", "action": "restart", "kind": "daily", "time_of_day": "04:00"})
    assert scheduler.run_now(restart["id"], wait=True) == "ok: skipped: server is not running"

    msg = scheduler.create_schedule({"name": "m", "action": "broadcast", "kind": "interval", "interval_minutes": 30,
                                     "command": "Restart at 4AM"})
    scheduler.run_now(msg["id"], wait=True)
    cmd = scheduler.create_schedule({"name": "c", "action": "command", "kind": "interval", "interval_minutes": 30,
                                     "command": "save-all"})
    scheduler.run_now(cmd["id"], wait=True)
    assert sent == ["say Restart at 4AM", "save-all"]

    bk = scheduler.create_schedule({"name": "b", "action": "backup", "kind": "interval", "interval_minutes": 60})
    assert scheduler.run_now(bk["id"], wait=True).startswith("ok: backup created")
    assert backup.list_backups()[0]["kind"] == "scheduled"


def test_run_now_api_and_double_run_guard(monkeypatch, auth_client):
    import threading
    gate = threading.Event()
    monkeypatch.setattr(scheduler, "execute_action", lambda s, a: gate.wait(5) and "ok")
    sched = auth_client.post("/api/schedules", json={"name": "slow", "action": "backup", "kind": "interval",
                                                     "interval_minutes": 60}).json()["schedule"]
    assert auth_client.post(f"/api/schedules/{sched['id']}/run").status_code == 200
    assert auth_client.post(f"/api/schedules/{sched['id']}/run").status_code == 409
    gate.set()
    _wait_idle(sched["id"])


def test_refresh_next_runs_skips_missed():
    sched = scheduler.create_schedule({"name": "d", "action": "backup", "kind": "daily", "time_of_day": "04:00"})
    from services import db
    with db.connect() as conn:
        conn.execute("UPDATE schedules SET next_run_at=? WHERE id=?", ("2020-01-01T04:00:00", sched["id"]))
    scheduler.refresh_next_runs()
    assert datetime.fromisoformat(scheduler.get_schedule(sched["id"])["next_run_at"]) > datetime.now()
