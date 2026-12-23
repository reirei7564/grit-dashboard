"""월드 백업/복원.

- 서버 실행 중에는 save-off -> save-all flush -> 압축 -> save-on 순서로 일관된 스냅샷을 만든다.
- 압축은 .partial 임시 파일에 쓰고 검증한 뒤 이름을 바꾸므로, 중간에 실패해도 깨진 백업이 목록에 남지 않는다.
- 복원은 기존 월드를 먼저 옆으로 옮겨두고, 실패하면 원래대로 되돌린다.
"""
import re
import shutil
import threading
import time
import zipfile
from datetime import datetime, timedelta
from pathlib import Path, PurePosixPath

from config import (
    BACKUP_DIR,
    BACKUP_INTERVAL_HOURS,
    BACKUP_KEEP_COUNT,
    SAFETY_BACKUP_KEEP_COUNT,
    SERVER_DIR,
    SERVER_PROPERTIES,
)
from services import db
from services.rcon import RconError, execute_rcon
from services.server import RESTORE_IN_PROGRESS, is_server_running

BACKUP_KINDS = ("manual", "auto", "scheduled", "safety")
# 예전 형식(grit-world-YYYYmmdd-HHMMSS-ffffff.zip)과 새 형식(...-kind.zip) 모두 허용
_NAME_RE = re.compile(r"^grit-world-\d{8}-\d{6}(?:-\d{6})?(?:-(manual|auto|scheduled|safety))?\.zip$")
_SKIP_FILES = {"session.lock"}  # 실행 중인 서버가 잠그고 있어 Windows에서 읽을 수 없다.

_backup_lock = threading.Lock()
_backup_stop = threading.Event()
_backup_thread = None
_status = {"running": False, "operation": None, "started_at": None, "last_error": None}


class BackupBusyError(RuntimeError):
    pass


def get_world_names():
    world_name = "world"
    if SERVER_PROPERTIES.is_file():
        for line in SERVER_PROPERTIES.read_text(encoding="utf-8", errors="replace").splitlines():
            stripped = line.strip()
            if stripped.startswith("level-name="):
                world_name = stripped.split("=", 1)[1].strip() or "world"
                break
    # 월드 이름 경로 탈출 방지
    candidate = Path(world_name)
    if candidate.is_absolute() or ".." in candidate.parts or len(candidate.parts) != 1:
        raise RuntimeError("server.properties의 level-name이 안전한 폴더명이 아닙니다.")
    return [world_name, f"{world_name}_nether", f"{world_name}_the_end"]


def existing_world_dirs():
    names = get_world_names()
    return [SERVER_DIR / name for name in names if (SERVER_DIR / name).is_dir()]


def backup_kind(filename):
    match = _NAME_RE.match(filename)
    if not match:
        return None
    return match.group(1) or "manual"


def _all_backups():
    if not BACKUP_DIR.is_dir():
        return []
    files = [p for p in BACKUP_DIR.glob("grit-world-*.zip") if p.is_file() and _NAME_RE.match(p.name)]
    return sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)


def _prune_old_backups(preserve=None):
    """auto/scheduled는 BACKUP_KEEP_COUNT개, safety는 SAFETY_BACKUP_KEEP_COUNT개만 유지.

    수동 백업은 사용자가 직접 만든 것이므로 자동으로 지우지 않는다.
    """
    preserve_path = preserve.resolve() if preserve else None
    counts = {"rotating": 0, "safety": 0}
    removed = []
    for path in _all_backups():
        kind = backup_kind(path.name)
        if kind == "manual" or (preserve_path and path.resolve() == preserve_path):
            continue
        group = "safety" if kind == "safety" else "rotating"
        limit = SAFETY_BACKUP_KEEP_COUNT if group == "safety" else BACKUP_KEEP_COUNT
        if counts[group] < limit:
            counts[group] += 1
            continue
        try:
            path.unlink()
            removed.append(path.name)
        except OSError:
            pass
    return removed


def get_status():
    return dict(_status)


def _begin(operation, blocking):
    if not _backup_lock.acquire(blocking=blocking, timeout=-1 if not blocking else 3600):
        raise BackupBusyError(f"다른 백업 작업({_status['operation']})이 진행 중입니다.")
    _status.update(running=True, operation=operation, started_at=datetime.now().isoformat(), last_error=None)


def _end(error=None):
    # 작업 중 기록된 경고(save-on 실패 등)는 성공해도 유지한다.
    _status.update(running=False, operation=None, started_at=None, last_error=error or _status.get("last_error"))
    _backup_lock.release()


def _write_archive(target, worlds):
    partial = target.with_name(target.name + ".partial")
    skipped = []
    try:
        with zipfile.ZipFile(partial, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            for world_dir in worlds:
                for file_path in world_dir.rglob("*"):
                    if not file_path.is_file() or file_path.name in _SKIP_FILES:
                        continue
                    arcname = file_path.relative_to(SERVER_DIR).as_posix()
                    try:
                        archive.write(file_path, arcname)
                    except PermissionError:
                        skipped.append(arcname)
        with zipfile.ZipFile(partial, "r") as archive:
            bad = archive.testzip()
            if bad:
                raise RuntimeError(f"압축 검증 실패: {bad}")
        partial.replace(target)
    except Exception:
        partial.unlink(missing_ok=True)
        raise
    return skipped


def _restore_autosave():
    """save-off 뒤에는 반드시 save-on을 되돌려야 한다. 실패를 조용히 넘기면 자동 저장이 꺼진 채로 남는다."""
    last_exc = None
    for attempt in range(4):
        try:
            execute_rcon("save-on", use_cache=False)
            return True
        except RconError as exc:
            last_exc = exc
            if not is_server_running():
                return False  # 백업 중 서버가 종료됨: 다음 시작 때 자동 저장은 기본값(켜짐)으로 돌아온다.
            time.sleep(1 + attempt)
    message = f"백업 후 자동 저장(save-on)을 다시 켜지 못했습니다. 콘솔에서 save-on을 실행해 주세요: {last_exc}"
    _status["last_error"] = message
    db.log_event("backup", "save_on_failed", message)
    print(f"[GRIT] {message}")
    return False


def _create_backup_locked(kind):
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    worlds = existing_world_dirs()
    if not worlds:
        raise RuntimeError("백업할 월드 폴더를 찾을 수 없습니다.")

    server_running = is_server_running()
    save_disabled = False
    try:
        if server_running:
            execute_rcon("save-off", use_cache=False)
            save_disabled = True
            execute_rcon("save-all flush", use_cache=False)
            time.sleep(1)

        filename = f"grit-world-{datetime.now().strftime('%Y%m%d-%H%M%S-%f')}-{kind}.zip"
        target = BACKUP_DIR / filename
        try:
            skipped = _write_archive(target, worlds)
        except Exception as exc:
            raise RuntimeError(f"백업 파일 처리 실패: {type(exc).__name__}: {exc}") from exc
    finally:
        if save_disabled:
            _restore_autosave()

    stat = target.stat()
    return {
        "filename": filename,
        "kind": kind,
        "size_bytes": stat.st_size,
        "created_at": datetime.fromtimestamp(stat.st_mtime).isoformat(),
        "worlds": [path.name for path in worlds],
        "server_was_running": server_running,
        "skipped_files": skipped,
    }


def create_backup(prune_old=True, kind="manual", actor="system", blocking=False):
    if kind not in BACKUP_KINDS:
        raise ValueError("알 수 없는 백업 종류입니다.")
    _begin(f"create {kind} backup", blocking)
    error = None
    try:
        result = _create_backup_locked(kind)
        if prune_old:
            result["pruned"] = _prune_old_backups(preserve=BACKUP_DIR / result["filename"])
        db.log_event("backup", "create", f"{result['filename']} ({result['size_bytes']} bytes)", actor=actor)
        return result
    except Exception as exc:
        error = str(exc)
        db.log_event("backup", "create_failed", error, actor=actor)
        raise
    finally:
        _end(error)


def list_backups():
    items = []
    for path in _all_backups():
        stat = path.stat()
        items.append({
            "filename": path.name,
            "kind": backup_kind(path.name),
            "size_bytes": stat.st_size,
            "size_mb": round(stat.st_size / (1024 * 1024), 2),
            "created_at": datetime.fromtimestamp(stat.st_mtime).isoformat(),
        })
    return items


def resolve_backup(filename: str) -> Path:
    if Path(filename).name != filename or not _NAME_RE.match(filename):
        raise FileNotFoundError("올바르지 않은 백업 파일 이름입니다.")
    path = BACKUP_DIR / filename
    if not path.is_file():
        raise FileNotFoundError("백업 파일을 찾을 수 없습니다.")
    return path


def _validate_archive(archive: zipfile.ZipFile):
    allowed = set(get_world_names())
    members = archive.infolist()
    if not members:
        raise RuntimeError("비어 있는 백업 파일입니다.")
    for info in members:
        member = PurePosixPath(info.filename)
        if member.is_absolute() or ".." in member.parts or not member.parts or ":" in info.filename \
                or "\\" in info.filename:
            raise RuntimeError("백업 파일 안에 안전하지 않은 경로가 있습니다.")
        if member.parts[0] not in allowed:
            raise RuntimeError(f"허용되지 않은 백업 경로입니다: {info.filename}")
    bad = archive.testzip()
    if bad:
        raise RuntimeError(f"손상된 백업 파일입니다: {bad}")
    return allowed


def restore_backup(filename: str, actor="system"):
    if is_server_running():
        raise RuntimeError("월드 복원 전 서버를 정상 종료해야 합니다.")
    archive_path = resolve_backup(filename)
    _begin("restore", blocking=False)
    RESTORE_IN_PROGRESS.set()
    error = None
    temp_dir = SERVER_DIR / ".grit-restore-tmp"
    old_dir = SERVER_DIR / ".grit-restore-old"
    try:
        if is_server_running():
            raise RuntimeError("월드 복원 전 서버를 정상 종료해야 합니다.")

        # 1) 압축 파일을 먼저 검증 (문제가 있으면 현재 월드는 건드리지 않음)
        with zipfile.ZipFile(archive_path, "r") as archive:
            allowed = _validate_archive(archive)

        # 2) 현재 월드를 안전 백업
        safety_backup = None
        if existing_world_dirs():
            safety_backup = _create_backup_locked("safety")

        # 3) 임시 폴더에 풀기
        for leftover in (temp_dir, old_dir):
            if leftover.exists():
                shutil.rmtree(leftover)
        temp_dir.mkdir(parents=True)
        with zipfile.ZipFile(archive_path, "r") as archive:
            archive.extractall(temp_dir)
        to_restore = [name for name in sorted(allowed) if (temp_dir / name).is_dir()]
        if not to_restore:
            raise RuntimeError("복원할 월드 폴더가 백업에 없습니다.")

        # 4) 기존 월드를 옆으로 옮기고 새 월드를 넣는다. 실패하면 되돌린다.
        old_dir.mkdir(parents=True)
        moved_old, placed_new = [], []
        try:
            for name in to_restore:
                destination = SERVER_DIR / name
                if destination.exists():
                    shutil.move(str(destination), str(old_dir / name))
                    moved_old.append(name)
            for name in to_restore:
                shutil.move(str(temp_dir / name), str(SERVER_DIR / name))
                placed_new.append(name)
        except Exception:
            for name in placed_new:
                shutil.rmtree(SERVER_DIR / name, ignore_errors=True)
            for name in moved_old:
                if not (SERVER_DIR / name).exists():
                    shutil.move(str(old_dir / name), str(SERVER_DIR / name))
            raise

        removed = _prune_old_backups(preserve=archive_path)
        db.log_event("backup", "restore", f"{filename} -> {', '.join(to_restore)}", actor=actor)
        return {"restored_worlds": to_restore, "safety_backup": safety_backup, "pruned": removed}
    except Exception as exc:
        error = str(exc)
        db.log_event("backup", "restore_failed", f"{filename}: {error}", actor=actor)
        raise
    finally:
        for leftover in (temp_dir, old_dir):
            if leftover.exists():
                shutil.rmtree(leftover, ignore_errors=True)
        RESTORE_IN_PROGRESS.clear()
        _end(error)


def delete_backup(filename: str, actor="system"):
    path = resolve_backup(filename)
    _begin("delete", blocking=False)
    try:
        path.unlink()
        db.log_event("backup", "delete", filename, actor=actor)
        return {"deleted": filename}
    finally:
        _end()


# Automatic backups

def get_auto_backup_interval_hours():
    value = db.get_setting("backup_interval_hours", BACKUP_INTERVAL_HOURS)
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return BACKUP_INTERVAL_HOURS


def set_auto_backup_interval_hours(hours, actor="system"):
    hours = int(hours)
    if hours < 0 or hours > 24 * 30:
        raise ValueError("자동 백업 주기는 0~720시간 사이여야 합니다.")
    db.set_setting("backup_interval_hours", hours)
    db.log_event("settings", "backup_interval_hours", str(hours), actor=actor)
    return hours


def last_auto_backup_time():
    for path in _all_backups():
        if backup_kind(path.name) == "auto":
            return datetime.fromtimestamp(path.stat().st_mtime)
    return None


def next_auto_backup_time():
    """마지막 자동 백업 파일 시각 기준으로 계산하므로 대시보드를 재시작해도 주기가 초기화되지 않는다."""
    hours = get_auto_backup_interval_hours()
    if hours <= 0:
        return None
    last = last_auto_backup_time()
    if last is None:
        due = _stored_time("auto_backup_first_due")
        if due is None:
            # 처음 켰을 때 바로 백업하지 않고 10분 뒤 첫 자동 백업
            due = datetime.now() + timedelta(minutes=10)
            db.set_setting("auto_backup_first_due", due.isoformat())
    else:
        due = last + timedelta(hours=hours)
    retry = _stored_time("auto_backup_retry_at")
    if retry and retry > due:
        due = retry
    return due


def _stored_time(key):
    value = db.get_setting(key)
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None


def auto_backup_tick():
    due = next_auto_backup_time()
    if due is None or datetime.now() < due:
        return None
    try:
        result = create_backup(kind="auto", actor="system", blocking=True)
        db.set_setting("auto_backup_first_due", None)
        db.set_setting("auto_backup_retry_at", None)
        return result
    except Exception as exc:
        print(f"[GRIT] 자동 백업 실패: {exc}")
        # 실패 시 30분 뒤 재시도
        db.set_setting("auto_backup_retry_at", (datetime.now() + timedelta(minutes=30)).isoformat())
        return None


def backup_scheduler_loop():
    while not _backup_stop.wait(60):
        try:
            auto_backup_tick()
        except Exception as exc:
            print(f"[GRIT] 자동 백업 스케줄러 오류: {exc}")


def start_backup_scheduler():
    global _backup_thread
    if _backup_thread and _backup_thread.is_alive():
        return
    _backup_stop.clear()
    _backup_thread = threading.Thread(target=backup_scheduler_loop, name="grit-backup-scheduler", daemon=True)
    _backup_thread.start()


def stop_backup_scheduler():
    _backup_stop.set()
