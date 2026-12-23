"""Paper 서버 프로세스 제어: 시작/정상 종료/재시작, 크래시 감지와 자동 재시작."""
import collections
import os
import subprocess
import threading
import time

import psutil

from config import (
    AUTO_RESTART_DEFAULT,
    AUTO_START_SERVER,
    CRASH_RESTART_LIMIT,
    CRASH_RESTART_WINDOW_MINUTES,
    SERVER_CONSOLE_VISIBLE,
    SERVER_DIR,
    SERVER_JAR,
    SERVER_LOG_FILE,
    SERVER_STOP_TIMEOUT_SECONDS,
    START_BAT,
)
from services import crashwatch, db
from services.rcon import RconError, execute_rcon, reset_connection

# 백업 복원 중에는 서버 시작을 막는다 (services.backup에서 설정)
RESTORE_IN_PROGRESS = threading.Event()

START_GRACE_SECONDS = 120  # 시작 요청 후 이 시간 안에 프로세스가 안 보이면 실패로 기록

_state_lock = threading.Lock()
_operation_lock = threading.Lock()  # 시작/종료/재시작은 한 번에 하나만
_launcher = None  # GRIT이 띄운 cmd.exe (start.bat) 프로세스
_state = {
    "auto_restart_enabled": False,
    "desired_running": None,
    "operation": None,
    "last_action": "none",
    "last_error": None,
    "last_start_requested_at": 0.0,
    "start_pending": False,
    "was_running": False,
    "last_shutdown": None,
}
_crash_times = collections.deque()


class ServerBusyError(RuntimeError):
    pass


# Process discovery

_cached_proc = None  # cpu_percent()는 같은 Process 객체에서 연속 호출해야 값이 나온다.


def find_server_process():
    global _cached_proc
    cached = _cached_proc
    if cached is not None:
        try:
            if cached.is_running() and cached.status() != psutil.STATUS_ZOMBIE:
                return cached
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
        _cached_proc = None
    jar_token = SERVER_JAR.lower()
    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            cmdline = " ".join(proc.info.get("cmdline") or []).lower()
            name = (proc.info.get("name") or "").lower()
            if jar_token in cmdline and ("java" in name or "java" in cmdline):
                _cached_proc = proc
                return proc
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    return None


def is_server_running() -> bool:
    return find_server_process() is not None


def get_server_process_info():
    proc = find_server_process()
    if proc is None:
        return {"running": False, "pid": None, "memory_mb": 0.0, "cpu_percent": 0.0, "uptime_seconds": None}
    try:
        with proc.oneshot():
            memory_mb = round(proc.memory_info().rss / (1024 * 1024), 1)
            cpu_percent = round(proc.cpu_percent(interval=None) / max(1, psutil.cpu_count() or 1), 1)
            uptime = max(0, int(time.time() - proc.create_time()))
        return {"running": True, "pid": proc.pid, "memory_mb": memory_mb,
                "cpu_percent": cpu_percent, "uptime_seconds": uptime}
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return {"running": False, "pid": None, "memory_mb": 0.0, "cpu_percent": 0.0, "uptime_seconds": None}


def _set(**values):
    with _state_lock:
        _state.update(values)


def _get(key):
    with _state_lock:
        return _state[key]


# Launching / stopping

def _launch():
    """start.bat을 서버 폴더 기준으로 실행한다 (호출 전 _operation_lock 보유)."""
    global _launcher
    if os.name != "nt":
        raise RuntimeError("서버 시작 기능은 Windows 환경에서만 지원합니다.")
    if not SERVER_DIR.is_dir():
        raise RuntimeError(f"서버 폴더를 찾을 수 없습니다: {SERVER_DIR}")
    if not START_BAT.is_file():
        raise RuntimeError(f"실행 파일을 찾을 수 없습니다: {START_BAT}")
    if RESTORE_IN_PROGRESS.is_set():
        raise ServerBusyError("월드 복원이 진행 중이라 서버를 시작할 수 없습니다.")
    flags = subprocess.CREATE_NEW_CONSOLE if SERVER_CONSOLE_VISIBLE else subprocess.CREATE_NO_WINDOW
    # cwd를 서버 폴더로 지정해 start.bat 안의 상대 경로(paper.jar)가 올바르게 해석되게 한다.
    _launcher = subprocess.Popen(
        ["cmd.exe", "/c", str(START_BAT)],
        cwd=str(SERVER_DIR),
        creationflags=flags | subprocess.CREATE_NEW_PROCESS_GROUP,
        close_fds=True,
    )
    reset_connection()
    _set(desired_running=True, last_start_requested_at=time.monotonic(), start_pending=True, last_error=None)


def _orphan_launchers():
    """대시보드를 재시작해서 핸들을 잃어버린, GRIT이 띄운 start.bat 콘솔(pause 대기 중)을 찾는다.

    GRIT이 실행한 명령줄(cmd.exe /c <START_BAT>)과 정확히 같고 자식 프로세스가 없는 것만 대상으로 한다.
    사용자가 start.bat을 더블클릭해 연 창은 명령줄 형식이 달라 건드리지 않는다.
    """
    signature = ["cmd.exe", "/c", str(START_BAT)]
    found = []
    for proc in psutil.process_iter(["name", "cmdline"]):
        try:
            if (proc.info.get("name") or "").lower() == "cmd.exe" and proc.info.get("cmdline") == signature:
                # 자식 중 conhost.exe(콘솔 창)는 무시하고, java가 살아 있으면 건드리지 않는다.
                if not any("java" in (child.name() or "").lower() for child in proc.children(recursive=True)):
                    found.append(proc)
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    return found


def _cleanup_launcher():
    """서버가 종료된 뒤 start.bat의 pause에서 멈춰 있는 콘솔 창을 닫는다."""
    global _launcher
    if is_server_running():
        return
    proc = _launcher
    if proc is not None:
        if proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass
        _launcher = None
    if os.name == "nt":
        for orphan in _orphan_launchers():
            try:
                orphan.terminate()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass


def _announce(warn_seconds, verb):
    """종료/재시작 전 인게임 경고. 서버가 응답하지 않아도 진행한다."""
    if warn_seconds <= 0:
        return
    marks = [m for m in (600, 300, 120, 60, 30, 10, 5, 4, 3, 2, 1) if m <= warn_seconds]
    if not marks or marks[0] != warn_seconds:
        marks.insert(0, warn_seconds)
    remaining = warn_seconds
    for mark in marks:
        time.sleep(max(0, remaining - mark))
        remaining = mark
        try:
            execute_rcon(f"say [GRIT] Server {verb} in {mark} second{'s' if mark != 1 else ''}.")
        except RconError:
            pass
    time.sleep(remaining)


def _stop_and_wait(timeout=SERVER_STOP_TIMEOUT_SECONDS):
    """RCON stop으로 정상 종료하고 프로세스가 사라질 때까지 기다린다. 강제 종료는 하지 않는다."""
    if not is_server_running():
        return
    try:
        execute_rcon("stop", use_cache=False)
    except RconError:
        # stop 처리 중 서버가 연결을 끊는 경우가 있으므로 프로세스 상태로 최종 판단한다.
        time.sleep(2)
        if is_server_running() and not _wait_for_exit(8):
            raise
    if not _wait_for_exit(timeout):
        raise RuntimeError(f"{timeout}초 안에 서버가 종료되지 않았습니다. 강제 종료는 하지 않았습니다.")
    reset_connection()
    _cleanup_launcher()


def _wait_for_exit(timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not is_server_running():
            return True
        time.sleep(1)
    return not is_server_running()


def _acquire_operation(name, blocking=False):
    if not _operation_lock.acquire(blocking=blocking, timeout=-1 if not blocking else 600):
        raise ServerBusyError(f"다른 서버 작업({_get('operation')})이 진행 중입니다. 잠시 후 다시 시도해 주세요.")
    _set(operation=name)


def _release_operation():
    _set(operation=None)
    _operation_lock.release()


# Public actions

def start_server(actor="system", reason="manual"):
    _acquire_operation("starting")
    try:
        if is_server_running():
            _set(desired_running=True, was_running=True)
            return {"started": False, "message": "서버가 이미 실행 중입니다."}
        _launch()
        _set(last_action=f"start requested ({reason})")
        db.log_event("server", "start", reason, actor=actor)
        return {"started": True, "message": "서버 시작을 요청했습니다. 완전히 켜지기까지 수십 초가 걸릴 수 있습니다."}
    except Exception as exc:
        _set(last_error=str(exc), last_action="start failed")
        raise
    finally:
        _release_operation()


def _stop_worker(actor, warn_seconds, reason, restart):
    verb = "restarting" if restart else "stopping"
    try:
        _set(desired_running=False)
        if is_server_running():
            _announce(warn_seconds, verb)
            _stop_and_wait()
        else:
            _cleanup_launcher()
        if restart:
            _launch()
            _set(last_action=f"restarted ({reason})", last_error=None)
            db.log_event("server", "restart", reason, actor=actor)
        else:
            _set(last_action=f"stopped ({reason})", last_error=None)
            db.log_event("server", "stop", reason, actor=actor)
        _set(was_running=False)
    except Exception as exc:
        _set(last_error=str(exc), last_action=f"{'restart' if restart else 'stop'} failed")
        db.log_event("server", "restart_failed" if restart else "stop_failed", str(exc), actor=actor)
        raise
    finally:
        _release_operation()


def request_server_stop(actor="system", warn_seconds=0, reason="manual", wait=False):
    _acquire_operation("stopping", blocking=wait)
    if not is_server_running():
        _set(desired_running=False)
        _set(desired_running=False, last_action="already stopped")
        _cleanup_launcher()
        _release_operation()
        return {"stopped": False, "message": "서버가 이미 종료되어 있습니다."}
    return _run_stop(actor, warn_seconds, reason, restart=False, wait=wait,
                     message="정상 종료를 요청했습니다." if not warn_seconds
                     else f"{warn_seconds}초 경고 후 정상 종료합니다.")


def request_server_restart(actor="system", warn_seconds=0, reason="manual", wait=False):
    _acquire_operation("restarting", blocking=wait)
    return _run_stop(actor, warn_seconds, reason, restart=True, wait=wait,
                     message="재시작 작업을 시작했습니다. 상태를 잠시 후 확인해 주세요." if not warn_seconds
                     else f"{warn_seconds}초 경고 후 재시작합니다.")


def _run_stop(actor, warn_seconds, reason, restart, wait, message):
    """_operation_lock을 보유한 상태로 호출된다. 워커가 끝나면 잠금을 해제한다."""
    _set(desired_running=False)
    if wait:
        _stop_worker(actor, warn_seconds, reason, restart)
        return {"stopped": not restart, "restarted": restart, "message": "완료되었습니다."}
    thread = threading.Thread(
        target=lambda: _swallow(_stop_worker, actor, warn_seconds, reason, restart),
        name="grit-server-restart" if restart else "grit-server-stop", daemon=True,
    )
    thread.start()
    return {"stopped": not restart, "restarted": restart, "message": message}


def _swallow(func, *args):
    try:
        func(*args)
    except Exception as exc:
        print(f"[GRIT] 서버 작업 실패: {exc}")


# State / settings

def get_control_state():
    with _state_lock:
        state = {k: v for k, v in _state.items() if k not in ("last_start_requested_at", "was_running")}
    now = time.time()
    window = CRASH_RESTART_WINDOW_MINUTES * 60
    state["recent_crash_restarts"] = sum(1 for t in _crash_times if now - t <= window)
    state["crash_restart_limit"] = CRASH_RESTART_LIMIT
    state["crash_restart_window_minutes"] = CRASH_RESTART_WINDOW_MINUTES
    state["auto_start_on_launch"] = bool(db.get_setting("auto_start_server", AUTO_START_SERVER))
    state["server"] = get_server_process_info()
    return state


def set_auto_restart(enabled: bool, actor="system"):
    running_now = is_server_running()
    with _state_lock:
        _state["auto_restart_enabled"] = bool(enabled)
        if enabled:
            _state["desired_running"] = running_now
    if enabled:
        _crash_times.clear()
    db.set_setting("auto_restart_enabled", bool(enabled))
    db.log_event("settings", "auto_restart", "enabled" if enabled else "disabled", actor=actor)
    return get_control_state()


def set_auto_start(enabled: bool, actor="system"):
    db.set_setting("auto_start_server", bool(enabled))
    db.log_event("settings", "auto_start_server", "enabled" if enabled else "disabled", actor=actor)
    return get_control_state()


def set_desired_running(value: bool):
    _set(desired_running=value)


def init_control():
    """대시보드 시작 시 호출: 저장된 설정을 불러오고, 필요하면 서버를 자동 시작한다."""
    running = is_server_running()
    _set(
        auto_restart_enabled=bool(db.get_setting("auto_restart_enabled", AUTO_RESTART_DEFAULT)),
        desired_running=running,
        was_running=running,
    )
    if not running and db.get_setting("auto_start_server", AUTO_START_SERVER):
        try:
            start_server(actor="system", reason="dashboard launch auto start")
        except Exception as exc:
            print(f"[GRIT] 서버 자동 시작 실패: {exc}")


# Crash detection

def classify_last_shutdown():
    """latest.log 끝부분으로 마지막 종료가 정상 종료인지 크래시인지 판단한다."""
    try:
        with SERVER_LOG_FILE.open("rb") as file:
            file.seek(0, 2)
            size = file.tell()
            file.seek(max(0, size - 65536))
            tail = file.read().decode("utf-8", errors="replace")
    except OSError:
        return "unknown"
    crash_markers = ("has stopped responding", "Encountered an unexpected exception",
                     "Crash report saved", "This crash report has been saved",
                     "java.lang.OutOfMemoryError")
    if any(marker in tail for marker in crash_markers):
        return "crash"
    if "Stopping server" in tail or "Stopping the server" in tail:
        return "graceful"
    # 종료 메시지 없이 프로세스가 사라졌다면 강제 종료/크래시로 본다.
    return "crash"


def auto_restart_watchdog():
    running = is_server_running()
    with _state_lock:
        was_running = _state["was_running"]
        busy = _state["operation"] is not None
        desired = _state["desired_running"]
        enabled = _state["auto_restart_enabled"]
        start_pending = _state["start_pending"]
        last_start = _state["last_start_requested_at"]

    if running:
        if not was_running:
            # GRIT 밖(start.bat 직접 실행 등)에서 켠 경우도 "켜져 있어야 하는 상태"로 본다.
            _set(was_running=True, start_pending=False, **({} if busy else {"desired_running": True}))
            db.log_event("server", "online", "process detected" if start_pending else "started outside GRIT")
        return

    if start_pending and not busy and time.monotonic() - last_start > START_GRACE_SECONDS:
        _set(start_pending=False, last_error="서버 프로세스가 시작되지 않았습니다. logs/latest.log를 확인해 주세요.")
        db.log_event("server", "start_failed", "process never appeared")

    if not was_running:
        if not busy:
            _cleanup_launcher()
        return

    # 실행 중 -> 종료 전환
    _set(was_running=False)
    if busy:
        return  # GRIT이 요청한 종료/재시작
    _cleanup_launcher()
    reset_connection()
    if desired is False:
        return
    kind = classify_last_shutdown()
    _set(last_shutdown=kind)
    if kind == "graceful":
        # 게임 안/콘솔에서 /stop 한 경우: 사용자의 의도이므로 다시 켜지 않는다.
        _set(desired_running=False, last_action="stopped outside GRIT")
        db.log_event("server", "stopped_externally", "graceful shutdown detected")
        return

    db.log_event("server", "crash_detected", "process exited without a clean shutdown")
    crashwatch.on_crash()  # 재시작 전에 로그를 읽어야 한다.
    if not enabled:
        _set(last_action="crash detected (auto restart off)", desired_running=False)
        return

    now = time.time()
    window = CRASH_RESTART_WINDOW_MINUTES * 60
    while _crash_times and now - _crash_times[0] > window:
        _crash_times.popleft()
    if len(_crash_times) >= CRASH_RESTART_LIMIT:
        message = (f"{CRASH_RESTART_WINDOW_MINUTES}분 안에 {CRASH_RESTART_LIMIT}번 크래시가 발생해 "
                   "자동 재시작을 멈췄습니다. 로그를 확인해 주세요.")
        _set(desired_running=False, last_error=message, last_action="crash loop detected")
        db.log_event("server", "crash_loop", message)
        crashwatch.on_crash_loop(message)
        return
    _crash_times.append(now)
    try:
        start_server(actor="system", reason="automatic restart after crash")
        _set(last_action="automatic restart requested")
    except Exception as exc:
        _set(last_error=str(exc))
