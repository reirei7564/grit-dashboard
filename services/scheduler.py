"""예약 작업: 매일 지정 시각(요일 선택) 또는 N분 간격으로 재시작/종료/시작/백업/명령/공지를 실행한다.

시각은 PC의 로컬 시간 기준이며 DB에는 로컬 ISO 문자열로 저장한다.
대시보드가 꺼져 있는 동안 지나간 일정은 몰아서 실행하지 않는다.
"""
import re
import threading
from datetime import datetime, timedelta

from services import db
from services.commands import clean_command, validate_command
from services.rcon import execute_rcon

ACTIONS = ("restart", "stop", "start", "backup", "command", "broadcast")
KINDS = ("daily", "interval")
MAX_WARN_SECONDS = 600

_stop = threading.Event()
_thread = None
_running_ids = set()
_running_lock = threading.Lock()


def _now():
    return datetime.now().replace(microsecond=0)


def _parse_local(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def validate_schedule(data: dict) -> dict:
    name = str(data.get("name") or "").strip()
    if not name or len(name) > 60:
        raise ValueError("이름은 1~60자여야 합니다.")
    action = data.get("action")
    if action not in ACTIONS:
        raise ValueError(f"작업 종류는 {', '.join(ACTIONS)} 중 하나여야 합니다.")
    kind = data.get("kind")
    if kind not in KINDS:
        raise ValueError("반복 방식은 daily 또는 interval이어야 합니다.")

    result = {"name": name, "action": action, "kind": kind, "time_of_day": None,
              "weekdays": None, "interval_minutes": None, "command": None,
              "warn_seconds": 0, "enabled": 1 if data.get("enabled", True) else 0}

    if kind == "daily":
        time_of_day = str(data.get("time_of_day") or "").strip()
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", time_of_day):
            raise ValueError("시각은 HH:MM (24시간) 형식이어야 합니다.")
        weekdays = "".join(sorted(set(str(data.get("weekdays") if data.get("weekdays") is not None else "0123456"))))
        if not weekdays or not re.fullmatch(r"[0-6]+", weekdays):
            raise ValueError("요일은 0(월)~6(일) 숫자로 하나 이상 선택해야 합니다.")
        result.update(time_of_day=time_of_day, weekdays=weekdays)
    else:
        try:
            interval = int(data.get("interval_minutes"))
        except (TypeError, ValueError):
            raise ValueError("간격(분)을 숫자로 입력해 주세요.") from None
        if interval < 5 or interval > 60 * 24 * 30:
            raise ValueError("간격은 5분 ~ 30일 사이여야 합니다.")
        result["interval_minutes"] = interval

    if action == "command":
        result["command"] = validate_command(str(data.get("command") or ""))
    elif action == "broadcast":
        message = clean_command(str(data.get("command") or ""))
        if len(message) > 200:
            raise ValueError("공지 메시지는 200자 이하여야 합니다.")
        result["command"] = message

    if action in ("restart", "stop"):
        try:
            warn = int(data.get("warn_seconds") or 0)
        except (TypeError, ValueError):
            raise ValueError("경고 시간(초)을 숫자로 입력해 주세요.") from None
        if warn < 0 or warn > MAX_WARN_SECONDS:
            raise ValueError(f"경고 시간은 0~{MAX_WARN_SECONDS}초 사이여야 합니다.")
        result["warn_seconds"] = warn
    return result


def compute_next_run(schedule, after=None):
    after = (after or _now()).replace(microsecond=0)
    if schedule["kind"] == "daily":
        hour, minute = map(int, schedule["time_of_day"].split(":"))
        weekdays = {int(ch) for ch in (schedule["weekdays"] or "0123456")}
        candidate = after.replace(hour=hour, minute=minute, second=0)
        if candidate <= after:
            candidate += timedelta(days=1)
        for _ in range(8):
            if candidate.weekday() in weekdays:
                return candidate
            candidate += timedelta(days=1)
        return None
    interval = timedelta(minutes=int(schedule["interval_minutes"]))
    last = _parse_local(schedule.get("last_run_at"))
    candidate = (last + interval) if last else (after + interval)
    if candidate <= after:
        candidate = after + timedelta(minutes=1)
    return candidate


def _row_to_dict(row):
    item = dict(row)
    item["enabled"] = bool(item["enabled"])
    with _running_lock:
        item["running"] = item["id"] in _running_ids
    return item


def list_schedules():
    with db.connect() as conn:
        rows = conn.execute("SELECT * FROM schedules ORDER BY id").fetchall()
    return [_row_to_dict(row) for row in rows]


def get_schedule(schedule_id):
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM schedules WHERE id=?", (schedule_id,)).fetchone()
    if row is None:
        raise KeyError("예약 작업을 찾을 수 없습니다.")
    return _row_to_dict(row)


def create_schedule(data, actor="system"):
    values = validate_schedule(data)
    values["next_run_at"] = compute_next_run(values).isoformat() if values["enabled"] else None
    with db.connect() as conn:
        cur = conn.execute(
            "INSERT INTO schedules(name,action,kind,time_of_day,weekdays,interval_minutes,command,"
            "warn_seconds,enabled,created_at,next_run_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (values["name"], values["action"], values["kind"], values["time_of_day"], values["weekdays"],
             values["interval_minutes"], values["command"], values["warn_seconds"], values["enabled"],
             _now().isoformat(), values["next_run_at"]),
        )
        schedule_id = cur.lastrowid
    db.log_event("schedule", "create", f"#{schedule_id} {values['name']} ({values['action']})", actor=actor)
    return get_schedule(schedule_id)


def update_schedule(schedule_id, data, actor="system"):
    current = get_schedule(schedule_id)
    merged = {**current, **data}
    values = validate_schedule(merged)
    values["last_run_at"] = current.get("last_run_at")
    values["next_run_at"] = compute_next_run(values).isoformat() if values["enabled"] else None
    with db.connect() as conn:
        conn.execute(
            "UPDATE schedules SET name=?,action=?,kind=?,time_of_day=?,weekdays=?,interval_minutes=?,"
            "command=?,warn_seconds=?,enabled=?,next_run_at=? WHERE id=?",
            (values["name"], values["action"], values["kind"], values["time_of_day"], values["weekdays"],
             values["interval_minutes"], values["command"], values["warn_seconds"], values["enabled"],
             values["next_run_at"], schedule_id),
        )
    db.log_event("schedule", "update", f"#{schedule_id} {values['name']}", actor=actor)
    return get_schedule(schedule_id)


def delete_schedule(schedule_id, actor="system"):
    current = get_schedule(schedule_id)
    with db.connect() as conn:
        conn.execute("DELETE FROM schedules WHERE id=?", (schedule_id,))
    db.log_event("schedule", "delete", f"#{schedule_id} {current['name']}", actor=actor)
    return {"deleted": schedule_id}


def execute_action(schedule, actor):
    """예약 작업 하나를 실제로 실행하고 결과 메시지를 돌려준다."""
    from services import backup, server  # 순환 import 방지
    action = schedule["action"]
    reason = f"schedule: {schedule['name']}"
    if action == "restart":
        if not server.is_server_running():
            return "skipped: server is not running"
        server.request_server_restart(actor=actor, warn_seconds=schedule["warn_seconds"], reason=reason, wait=True)
        return "restarted"
    if action == "stop":
        result = server.request_server_stop(actor=actor, warn_seconds=schedule["warn_seconds"], reason=reason, wait=True)
        return result["message"]
    if action == "start":
        return server.start_server(actor=actor, reason=reason)["message"]
    if action == "backup":
        result = backup.create_backup(kind="scheduled", actor=actor, blocking=True)
        return f"backup created: {result['filename']}"
    if action == "command":
        return (execute_rcon(validate_command(schedule["command"]), use_cache=False) or "(no response)")[:500]
    if action == "broadcast":
        return (execute_rcon(f"say {clean_command(schedule['command'])}", use_cache=False) or "sent")[:500]
    raise ValueError(f"알 수 없는 작업: {action}")


def _run(schedule, actor):
    schedule_id = schedule["id"]
    started = _now()
    try:
        result = f"ok: {execute_action(schedule, actor)}"
        db.log_event("schedule", "run", f"#{schedule_id} {schedule['name']}: {result}", actor=actor)
    except Exception as exc:
        result = f"error: {exc}"
        db.log_event("schedule", "run_failed", f"#{schedule_id} {schedule['name']}: {exc}", actor=actor)
    finally:
        with _running_lock:
            _running_ids.discard(schedule_id)
    with db.connect() as conn:
        conn.execute("UPDATE schedules SET last_run_at=?, last_result=? WHERE id=?",
                     (started.isoformat(), result[:500], schedule_id))
    return result


def _claim(schedule_id):
    with _running_lock:
        if schedule_id in _running_ids:
            return False
        _running_ids.add(schedule_id)
        return True


def run_now(schedule_id, actor="system", wait=False):
    schedule = get_schedule(schedule_id)
    if not _claim(schedule_id):
        raise RuntimeError("이 예약 작업은 이미 실행 중입니다.")
    if wait:
        return _run(schedule, actor)
    threading.Thread(target=_run, args=(schedule, actor), name=f"grit-schedule-{schedule_id}", daemon=True).start()
    return "started"


def refresh_next_runs():
    """대시보드 시작 시: 지나간 일정은 건너뛰고 다음 실행 시각을 다시 계산한다."""
    now = _now()
    with db.connect() as conn:
        rows = conn.execute("SELECT * FROM schedules").fetchall()
        for row in rows:
            item = dict(row)
            next_run = compute_next_run(item, now).isoformat() if item["enabled"] else None
            conn.execute("UPDATE schedules SET next_run_at=? WHERE id=?", (next_run, item["id"]))


def scheduler_tick(now=None):
    now = (now or _now()).replace(microsecond=0)
    started = []
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT * FROM schedules WHERE enabled=1 AND next_run_at IS NOT NULL AND next_run_at <= ?",
            (now.isoformat(),),
        ).fetchall()
        for row in rows:
            item = dict(row)
            # 실행 전에 다음 시각을 먼저 기록해서 중복 실행을 막는다.
            after = {**item, "last_run_at": now.isoformat()}
            next_run = compute_next_run(after, now)
            conn.execute("UPDATE schedules SET next_run_at=? WHERE id=?",
                         (next_run.isoformat() if next_run else None, item["id"]))
            started.append(item)
    for item in started:
        if _claim(item["id"]):
            threading.Thread(target=_run, args=(item, f"schedule:{item['name']}"),
                             name=f"grit-schedule-{item['id']}", daemon=True).start()
    return [item["id"] for item in started]


def _loop():
    while not _stop.wait(15):
        try:
            scheduler_tick()
        except Exception as exc:
            print(f"[GRIT] 예약 작업 스케줄러 오류: {exc}")


def start_scheduler():
    global _thread
    if _thread and _thread.is_alive():
        return
    refresh_next_runs()
    _stop.clear()
    _thread = threading.Thread(target=_loop, name="grit-scheduler", daemon=True)
    _thread.start()


def stop_scheduler():
    _stop.set()
