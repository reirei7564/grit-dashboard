import os
import shutil
import threading
import time
import zipfile
from datetime import datetime, timedelta

import pytest

import config
from services import backup, db


def world_file():
    return config.SERVER_DIR / "world" / "level.dat"


def test_create_backup_contents_and_skips_session_lock(auth_client):
    response = auth_client.post("/api/backups")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["kind"] == "manual" and set(data["worlds"]) == {"world", "world_nether"}
    with zipfile.ZipFile(config.BACKUP_DIR / data["filename"]) as zf:
        names = set(zf.namelist())
    assert "world/level.dat" in names and "world_nether/DIM-1/data.dat" in names
    assert "world/session.lock" not in names
    assert not list(config.BACKUP_DIR.glob("*.partial"))

    listing = auth_client.get("/api/backups").json()
    assert listing["backups"][0]["filename"] == data["filename"]
    assert listing["backups"][0]["kind"] == "manual"


def test_backup_while_running_uses_save_off_on(monkeypatch, auth_client):
    calls = []
    monkeypatch.setattr(backup, "execute_rcon", lambda cmd, use_cache=True: calls.append(cmd) or "ok")
    monkeypatch.setattr(backup, "is_server_running", lambda: True)
    monkeypatch.setattr(backup.time, "sleep", lambda s: None)
    assert auth_client.post("/api/backups").status_code == 200
    assert calls == ["save-off", "save-all flush", "save-on"]


def test_save_on_restored_even_if_archive_fails(monkeypatch):
    calls = []
    monkeypatch.setattr(backup, "execute_rcon", lambda cmd, use_cache=True: calls.append(cmd) or "ok")
    monkeypatch.setattr(backup, "is_server_running", lambda: True)
    monkeypatch.setattr(backup.time, "sleep", lambda s: None)
    monkeypatch.setattr(backup, "_write_archive", lambda *a: (_ for _ in ()).throw(OSError("disk full")))
    with pytest.raises(RuntimeError, match="disk full"):
        backup.create_backup()
    assert calls[-1] == "save-on"
    assert backup.get_status()["running"] is False


def test_download_and_invalid_names(auth_client):
    name = auth_client.post("/api/backups").json()["filename"]
    response = auth_client.get(f"/api/backups/{name}/download")
    assert response.status_code == 200 and response.content[:2] == b"PK"
    for bad in ("..%2F..%2Fserver.properties", "grit-world-x.zip", "evil.zip", "grit-world-20260101-000000.zip.exe"):
        assert auth_client.get(f"/api/backups/{bad}/download").status_code == 404, bad
        assert auth_client.delete(f"/api/backups/{bad}").status_code in (404, 405), bad


def _age(path, seconds):
    t = time.time() - seconds
    os.utime(path, (t, t))


def test_retention_policy_keeps_manual(monkeypatch):
    names = {}
    for i, kind in enumerate(["manual", "auto", "auto", "auto", "scheduled", "safety", "safety"]):
        result = backup.create_backup(kind=kind, prune_old=False)
        _age(config.BACKUP_DIR / result["filename"], 1000 - i * 10)
        names.setdefault(kind, []).append(result["filename"])
    removed = backup._prune_old_backups()
    remaining = {item["filename"]: item["kind"] for item in backup.list_backups()}
    assert names["manual"][0] in remaining  # 수동 백업은 지우지 않음
    rotating = [k for k in remaining.values() if k in ("auto", "scheduled")]
    assert len(rotating) == config.BACKUP_KEEP_COUNT == 2
    assert list(remaining.values()).count("safety") == config.SAFETY_BACKUP_KEEP_COUNT == 1
    assert names["auto"][0] in removed  # 가장 오래된 auto부터 삭제


def test_legacy_backup_names_still_listed():
    config.BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    legacy = config.BACKUP_DIR / "grit-world-20261223-120000-123456.zip"
    with zipfile.ZipFile(legacy, "w") as zf:
        zf.writestr("world/level.dat", b"legacy")
    items = backup.list_backups()
    assert items[0]["filename"] == legacy.name and items[0]["kind"] == "manual"


def test_restore_roundtrip_with_safety_backup(auth_client):
    name = auth_client.post("/api/backups").json()["filename"]
    world_file().write_bytes(b"changed-after-backup")
    (config.SERVER_DIR / "world" / "new_file.dat").write_bytes(b"new")

    response = auth_client.post(f"/api/backups/{name}/restore")
    assert response.status_code == 200, response.text
    data = response.json()
    assert world_file().read_bytes() == b"original-level"
    assert not (config.SERVER_DIR / "world" / "new_file.dat").exists()
    assert sorted(data["restored_worlds"]) == ["world", "world_nether"]
    safety = data["safety_backup"]["filename"]
    with zipfile.ZipFile(config.BACKUP_DIR / safety) as zf:
        assert zf.read("world/level.dat") == b"changed-after-backup"
    assert not (config.SERVER_DIR / ".grit-restore-tmp").exists()
    assert not (config.SERVER_DIR / ".grit-restore-old").exists()


def test_restore_refused_while_server_running(monkeypatch, auth_client):
    name = auth_client.post("/api/backups").json()["filename"]
    import routers.backups as router_module
    monkeypatch.setattr(router_module, "is_server_running", lambda: True)
    monkeypatch.setattr(backup, "is_server_running", lambda: True)
    assert auth_client.post(f"/api/backups/{name}/restore").status_code == 409
    assert world_file().read_bytes() == b"original-level"


def test_restore_rolls_back_on_failure(monkeypatch):
    name = backup.create_backup()["filename"]
    world_file().write_bytes(b"current-world")
    real_move = shutil.move
    moved_new = []

    def flaky_move(src, dst):
        if ".grit-restore-tmp" in str(src):
            moved_new.append(src)
            if len(moved_new) == 2:
                raise OSError("simulated failure while placing second world")
        return real_move(src, dst)

    monkeypatch.setattr(backup.shutil, "move", flaky_move)
    with pytest.raises(OSError, match="simulated"):
        backup.restore_backup(name)
    assert world_file().read_bytes() == b"current-world"
    assert (config.SERVER_DIR / "world_nether" / "DIM-1" / "data.dat").read_bytes() == b"nether"
    assert not backup.RESTORE_IN_PROGRESS.is_set()


def test_malicious_archive_rejected_without_touching_world():
    config.BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    evil = config.BACKUP_DIR / "grit-world-20261224-000000-000000-manual.zip"
    with zipfile.ZipFile(evil, "w") as zf:
        zf.writestr("world/level.dat", b"evil")
        zf.writestr("../../escape.txt", b"escape")
    with pytest.raises(RuntimeError, match="안전하지 않은 경로"):
        backup.restore_backup(evil.name)
    assert world_file().read_bytes() == b"original-level"
    assert not (config.SERVER_DIR.parent / "escape.txt").exists()

    other = config.BACKUP_DIR / "grit-world-20261224-000001-000000-manual.zip"
    with zipfile.ZipFile(other, "w") as zf:
        zf.writestr("plugins/evil.jar", b"x")
    with pytest.raises(RuntimeError, match="허용되지 않은"):
        backup.restore_backup(other.name)


def test_concurrent_backup_rejected(monkeypatch, auth_client):
    started = threading.Event()
    release = threading.Event()
    real_write = backup._write_archive

    def slow_write(target, worlds):
        started.set()
        release.wait(5)
        return real_write(target, worlds)

    monkeypatch.setattr(backup, "_write_archive", slow_write)
    worker = threading.Thread(target=backup.create_backup)
    worker.start()
    assert started.wait(5)
    try:
        response = auth_client.post("/api/backups")
        assert response.status_code == 409
        assert auth_client.get("/api/backups").json()["status"]["running"] is True
    finally:
        release.set()
        worker.join()


def test_server_start_blocked_during_restore():
    from services import server
    server.RESTORE_IN_PROGRESS.set()
    try:
        with pytest.raises(server.ServerBusyError):
            server._launch()
    finally:
        server.RESTORE_IN_PROGRESS.clear()


def test_auto_backup_schedule_survives_restart(monkeypatch, auth_client):
    assert auth_client.put("/api/backups/settings", json={"interval_hours": 6}).json()["automatic_interval_hours"] == 6
    assert db.get_setting("backup_interval_hours") == 6
    # 자동 백업이 없으면 첫 백업은 약 10분 뒤로 잡히고, 다시 계산해도 같은 시각이다.
    first = backup.next_auto_backup_time()
    assert timedelta(minutes=9) < first - datetime.now() <= timedelta(minutes=10)
    assert backup.next_auto_backup_time() == first

    result = backup.create_backup(kind="auto")
    created = datetime.fromtimestamp((config.BACKUP_DIR / result["filename"]).stat().st_mtime)
    assert abs((backup.next_auto_backup_time() - created) - timedelta(hours=6)) < timedelta(seconds=1)


def test_auto_backup_tick_runs_when_due_and_retries_later(monkeypatch):
    db.set_setting("auto_backup_first_due", (datetime.now() - timedelta(minutes=1)).isoformat())
    result = backup.auto_backup_tick()
    assert result and result["kind"] == "auto"
    assert backup.auto_backup_tick() is None  # 다음 주기 전에는 실행 안 함

    db.set_setting("backup_interval_hours", 1)
    _age(config.BACKUP_DIR / result["filename"], 7200)
    monkeypatch.setattr(backup, "_create_backup_locked", lambda kind: (_ for _ in ()).throw(RuntimeError("boom")))
    assert backup.auto_backup_tick() is None
    assert backup.next_auto_backup_time() > datetime.now() + timedelta(minutes=29)


def test_auto_backup_off():
    backup.set_auto_backup_interval_hours(0)
    assert backup.next_auto_backup_time() is None
    assert backup.auto_backup_tick() is None
