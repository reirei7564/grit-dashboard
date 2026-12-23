import threading
import time

import psutil

from config import METRICS_RETENTION_DAYS
from services.db import close_stale_sessions, init_db, observe_players, prune_metrics, record_metric
from services.rcon import execute_rcon, get_player_data, parse_first_number
from services.server import auto_restart_watchdog, get_server_process_info, is_server_running

TICK_SECONDS = 5          # 크래시 감지 주기
PLAYER_POLL_SECONDS = 15  # 플레이어 세션 기록 주기
METRIC_SECONDS = 60       # 성능 기록 주기
PRUNE_SECONDS = 6 * 3600  # 오래된 기록 정리 주기

_monitor_stop = threading.Event()
_monitor_thread = None


def collect_snapshot():
    cpu = psutil.cpu_percent(interval=0.15)
    memory = psutil.virtual_memory()
    process = get_server_process_info()
    tps_raw = None
    mspt_raw = None
    tps = None
    mspt = None
    players_online = None

    if process["running"]:
        try:
            tps_raw = execute_rcon("tps")
            tps = parse_first_number(tps_raw)
        except Exception:
            pass
        try:
            mspt_raw = execute_rcon("mspt")
            mspt = parse_first_number(mspt_raw)
        except Exception:
            pass
        try:
            players_online = get_player_data()["online"]
        except Exception:
            pass
    else:
        players_online = 0

    return {
        "cpu_percent": round(cpu, 1),
        "memory_percent": round(memory.percent, 1),
        "memory_used_gb": round(memory.used / (1024 ** 3), 2),
        "memory_total_gb": round(memory.total / (1024 ** 3), 2),
        "server_memory_mb": process["memory_mb"],
        "server_cpu_percent": process["cpu_percent"],
        "server_uptime_seconds": process.get("uptime_seconds"),
        "tps": tps,
        "mspt": mspt,
        "tps_raw": tps_raw or "Unavailable",
        "mspt_raw": mspt_raw or "Unavailable",
        "players_online": players_online,
        "server_running": process["running"],
        "server_pid": process["pid"],
    }


def monitoring_tick(state):
    now = time.monotonic()
    auto_restart_watchdog()

    if now - state["players"] >= PLAYER_POLL_SECONDS:
        state["players"] = now
        running = is_server_running()
        try:
            players = get_player_data() if running else {"names": []}
            observe_players(players["names"], server_online=running)
        except Exception:
            # RCON 오류만으로 플레이어 세션을 종료 처리하지 않는다.
            pass

    if now - state["metric"] >= METRIC_SECONDS:
        state["metric"] = now
        snapshot = collect_snapshot()
        record_metric(
            snapshot["cpu_percent"], snapshot["memory_percent"], snapshot["server_memory_mb"],
            snapshot["tps"], snapshot["mspt"],
            players_online=snapshot["players_online"], server_online=snapshot["server_running"],
            server_cpu=snapshot["server_cpu_percent"],
        )

    if now - state["prune"] >= PRUNE_SECONDS:
        state["prune"] = now
        prune_metrics(METRICS_RETENTION_DAYS)


def monitoring_loop():
    init_db()
    closed = close_stale_sessions()
    if closed:
        print(f"[GRIT] 이전 실행에서 열린 채 남은 플레이어 세션 {closed}개를 정리했습니다.")
    # 첫 성능 기록은 약 10초 뒤 (시작 직후 CPU 값 튐 방지)
    start = time.monotonic()
    state = {"players": 0.0, "metric": start - METRIC_SECONDS + 10, "prune": 0.0}
    while not _monitor_stop.is_set():
        try:
            monitoring_tick(state)
        except Exception as exc:
            print(f"[GRIT] 모니터링 작업 오류: {exc}")
        _monitor_stop.wait(TICK_SECONDS)


def start_monitoring():
    global _monitor_thread
    if _monitor_thread and _monitor_thread.is_alive():
        return
    _monitor_stop.clear()
    _monitor_thread = threading.Thread(target=monitoring_loop, name="grit-monitor", daemon=True)
    _monitor_thread.start()


def stop_monitoring():
    _monitor_stop.set()
