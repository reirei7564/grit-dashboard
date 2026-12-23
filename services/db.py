import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from config import DATABASE_PATH


def utcnow():
    return datetime.now(timezone.utc)


def utcnow_text():
    return utcnow().isoformat()


def parse_time(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


@contextmanager
def connect():
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DATABASE_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _columns(conn, table):
    return {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}


def init_db():
    with connect() as conn:
        conn.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS metrics (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            recorded_at TEXT NOT NULL,
            cpu_percent REAL NOT NULL,
            memory_percent REAL NOT NULL,
            server_memory_mb REAL NOT NULL,
            tps REAL,
            mspt REAL
        );
        CREATE INDEX IF NOT EXISTS idx_metrics_recorded_at ON metrics(recorded_at);

        CREATE TABLE IF NOT EXISTS player_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            player_name TEXT NOT NULL,
            joined_at TEXT NOT NULL,
            left_at TEXT,
            duration_seconds REAL
        );
        CREATE INDEX IF NOT EXISTS idx_sessions_player ON player_sessions(player_name);

        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            actor TEXT NOT NULL,
            category TEXT NOT NULL,
            action TEXT NOT NULL,
            detail TEXT,
            ip TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_events_created ON events(created_at);

        CREATE TABLE IF NOT EXISTS schedules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            action TEXT NOT NULL,
            kind TEXT NOT NULL,
            time_of_day TEXT,
            weekdays TEXT,
            interval_minutes INTEGER,
            command TEXT,
            warn_seconds INTEGER NOT NULL DEFAULT 0,
            enabled INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            last_run_at TEXT,
            last_result TEXT,
            next_run_at TEXT
        );

        CREATE TABLE IF NOT EXISTS users (
            username TEXT PRIMARY KEY,
            password_hash TEXT NOT NULL,
            created_at TEXT NOT NULL,
            password_changed_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS auth_sessions (
            token_hash TEXT PRIMARY KEY,
            username TEXT NOT NULL REFERENCES users(username) ON DELETE CASCADE,
            csrf_token TEXT NOT NULL,
            created_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            last_seen_at TEXT NOT NULL,
            ip TEXT,
            user_agent TEXT
        );

        CREATE TABLE IF NOT EXISTS crash_reports (
            fingerprint TEXT PRIMARY KEY,
            created_at TEXT NOT NULL,
            last_seen_at TEXT NOT NULL,
            seen_count INTEGER NOT NULL,
            source TEXT NOT NULL,
            title TEXT NOT NULL,
            excerpt TEXT NOT NULL,
            rule_id TEXT,
            advice TEXT,
            suspects TEXT,
            ai_summary TEXT
        );

        CREATE TABLE IF NOT EXISTS crash_fixes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            fingerprint TEXT NOT NULL,
            created_at TEXT NOT NULL,
            actor TEXT NOT NULL,
            note TEXT NOT NULL
        );
        """)
        # 기존 DB 마이그레이션 (열 추가만 하므로 데이터 손실 없음)
        metric_cols = _columns(conn, "metrics")
        if "players_online" not in metric_cols:
            conn.execute("ALTER TABLE metrics ADD COLUMN players_online INTEGER")
        if "server_online" not in metric_cols:
            conn.execute("ALTER TABLE metrics ADD COLUMN server_online INTEGER")
        if "server_cpu_percent" not in metric_cols:
            conn.execute("ALTER TABLE metrics ADD COLUMN server_cpu_percent REAL")
        if "last_seen_at" not in _columns(conn, "player_sessions"):
            conn.execute("ALTER TABLE player_sessions ADD COLUMN last_seen_at TEXT")
            conn.execute("UPDATE player_sessions SET last_seen_at = COALESCE(left_at, joined_at)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_sessions_joined ON player_sessions(joined_at)")


# Settings

def get_setting(key, default=None):
    with connect() as conn:
        row = conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    if row is None:
        return default
    try:
        return json.loads(row["value"])
    except ValueError:
        return default


def set_setting(key, value):
    with connect() as conn:
        conn.execute(
            "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(value)),
        )


# Events / audit

def log_event(category, action, detail=None, actor="system", ip=None):
    try:
        with connect() as conn:
            conn.execute(
                "INSERT INTO events(created_at,actor,category,action,detail,ip) VALUES(?,?,?,?,?,?)",
                (utcnow_text(), actor, category, action, (detail or "")[:1000], ip),
            )
    except sqlite3.Error as exc:
        print(f"[GRIT] 이벤트 기록 실패: {exc}")


def get_events(limit=100, category=None):
    limit = max(1, min(int(limit), 500))
    with connect() as conn:
        if category:
            rows = conn.execute(
                "SELECT * FROM events WHERE category=? ORDER BY id DESC LIMIT ?", (category, limit)
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(row) for row in rows]


# Metrics

def record_metric(cpu, memory, server_memory, tps=None, mspt=None,
                  players_online=None, server_online=None, server_cpu=None):
    with connect() as conn:
        conn.execute(
            "INSERT INTO metrics(recorded_at,cpu_percent,memory_percent,server_memory_mb,tps,mspt,"
            "players_online,server_online,server_cpu_percent) VALUES(?,?,?,?,?,?,?,?,?)",
            (utcnow_text(), cpu, memory, server_memory, tps, mspt,
             players_online, None if server_online is None else int(bool(server_online)), server_cpu),
        )


def prune_metrics(retention_days):
    cutoff = (utcnow() - timedelta(days=retention_days)).isoformat()
    with connect() as conn:
        cur = conn.execute("DELETE FROM metrics WHERE recorded_at < ?", (cutoff,))
        conn.execute("DELETE FROM events WHERE created_at < ?",
                     ((utcnow() - timedelta(days=max(retention_days, 90))).isoformat(),))
        return cur.rowcount


def get_metrics_history(hours=24):
    hours = max(1, min(int(hours), 24 * 31))
    cutoff = (utcnow() - timedelta(hours=hours)).isoformat()
    with connect() as conn:
        rows = conn.execute(
            "SELECT recorded_at,cpu_percent,memory_percent,server_memory_mb,tps,mspt,"
            "players_online,server_online,server_cpu_percent "
            "FROM metrics WHERE recorded_at >= ? ORDER BY recorded_at ASC",
            (cutoff,),
        ).fetchall()
    points = [dict(row) for row in rows]
    # 그래프가 너무 무거워지지 않도록 최대 ~720개로 평균 다운샘플링
    max_points = 720
    if len(points) > max_points:
        step = len(points) / max_points
        sampled = []
        for i in range(max_points):
            chunk = points[int(i * step):int((i + 1) * step)] or [points[min(len(points) - 1, int(i * step))]]
            merged = dict(chunk[-1])
            for key in ("cpu_percent", "memory_percent", "server_memory_mb", "tps", "mspt", "server_cpu_percent"):
                values = [p[key] for p in chunk if p[key] is not None]
                merged[key] = round(sum(values) / len(values), 2) if values else None
            values = [p["players_online"] for p in chunk if p["players_online"] is not None]
            merged["players_online"] = max(values) if values else None
            sampled.append(merged)
        points = sampled
    return points


def get_metrics_summary(hours=24):
    hours = max(1, min(int(hours), 24 * 31))
    cutoff = (utcnow() - timedelta(hours=hours)).isoformat()
    with connect() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS samples, AVG(cpu_percent) AS avg_cpu, MAX(cpu_percent) AS max_cpu, "
            "AVG(memory_percent) AS avg_memory, MAX(memory_percent) AS max_memory, "
            "AVG(tps) AS avg_tps, MIN(tps) AS min_tps, AVG(mspt) AS avg_mspt, MAX(mspt) AS max_mspt, "
            "MAX(players_online) AS peak_players, MAX(server_memory_mb) AS max_server_memory, "
            "SUM(CASE WHEN server_online=1 THEN 1 ELSE 0 END) AS online_samples, "
            "SUM(CASE WHEN server_online IS NOT NULL THEN 1 ELSE 0 END) AS known_samples "
            "FROM metrics WHERE recorded_at >= ?",
            (cutoff,),
        ).fetchone()
    data = dict(row)
    known = data.pop("known_samples") or 0
    online = data.pop("online_samples") or 0
    data["uptime_percent"] = round(online * 100 / known, 1) if known else None
    for key, value in list(data.items()):
        if isinstance(value, float):
            data[key] = round(value, 2)
    data["hours"] = hours
    return data


# Player sessions

def observe_players(names, server_online=True):
    now = utcnow()
    now_text = now.isoformat()
    current_names = set(names if server_online else [])
    with connect() as conn:
        active_rows = conn.execute(
            "SELECT id, player_name, joined_at FROM player_sessions WHERE left_at IS NULL"
        ).fetchall()
        active = {row["player_name"]: row for row in active_rows}

        for name in current_names - set(active):
            conn.execute(
                "INSERT INTO player_sessions(player_name,joined_at,last_seen_at) VALUES(?,?,?)",
                (name, now_text, now_text),
            )

        for name in current_names & set(active):
            conn.execute("UPDATE player_sessions SET last_seen_at=? WHERE id=?", (now_text, active[name]["id"]))

        for name in set(active) - current_names:
            row = active[name]
            joined = parse_time(row["joined_at"])
            duration = max(0.0, (now - joined).total_seconds()) if joined else 0.0
            conn.execute(
                "UPDATE player_sessions SET left_at=?, last_seen_at=?, duration_seconds=? WHERE id=?",
                (now_text, now_text, duration, row["id"]),
            )


def close_stale_sessions():
    """대시보드가 꺼져 있던 동안 열린 채 남은 세션을 마지막으로 확인된 시각에 닫는다.

    이렇게 하지 않으면 다음 실행 때 꺼져 있던 시간 전체가 플레이 시간으로 계산된다.
    """
    with connect() as conn:
        rows = conn.execute(
            "SELECT id, joined_at, COALESCE(last_seen_at, joined_at) AS seen FROM player_sessions WHERE left_at IS NULL"
        ).fetchall()
        for row in rows:
            joined = parse_time(row["joined_at"])
            seen = parse_time(row["seen"]) or joined
            duration = max(0.0, (seen - joined).total_seconds()) if joined and seen else 0.0
            conn.execute(
                "UPDATE player_sessions SET left_at=?, duration_seconds=? WHERE id=?",
                (row["seen"], duration, row["id"]),
            )
        return len(rows)


def _live_seconds(joined_text, now):
    joined = parse_time(joined_text)
    return max(0.0, (now - joined).total_seconds()) if joined else 0.0


def get_player_analytics(limit=50):
    with connect() as conn:
        rows = conn.execute(
            "SELECT player_name, COUNT(*) AS sessions, "
            "COALESCE(SUM(duration_seconds),0) AS completed_seconds, "
            "MIN(joined_at) AS first_seen, "
            "MAX(COALESCE(last_seen_at, left_at, joined_at)) AS last_seen, "
            "MAX(duration_seconds) AS longest_session "
            "FROM player_sessions GROUP BY player_name ORDER BY last_seen DESC LIMIT ?",
            (limit,),
        ).fetchall()
        active_rows = conn.execute(
            "SELECT player_name, joined_at FROM player_sessions WHERE left_at IS NULL"
        ).fetchall()

    active_by_name = {row["player_name"]: row["joined_at"] for row in active_rows}
    result = []
    now = utcnow()
    for row in rows:
        name = row["player_name"]
        seconds = float(row["completed_seconds"] or 0)
        longest = float(row["longest_session"] or 0)
        if name in active_by_name:
            live = _live_seconds(active_by_name[name], now)
            seconds += live
            longest = max(longest, live)
        sessions = int(row["sessions"])
        result.append({
            "player_name": name,
            "sessions": sessions,
            "playtime_seconds": round(seconds),
            "average_session_seconds": round(seconds / sessions) if sessions else 0,
            "longest_session_seconds": round(longest),
            "first_seen": row["first_seen"],
            "last_seen": row["last_seen"],
            "online": name in active_by_name,
        })
    return result


def get_player_sessions(player_name, limit=50):
    with connect() as conn:
        rows = conn.execute(
            "SELECT joined_at, left_at, duration_seconds FROM player_sessions "
            "WHERE player_name=? ORDER BY joined_at DESC LIMIT ?",
            (player_name, max(1, min(int(limit), 500))),
        ).fetchall()
    now = utcnow()
    out = []
    for row in rows:
        item = dict(row)
        if item["left_at"] is None:
            item["duration_seconds"] = _live_seconds(item["joined_at"], now)
        item["duration_seconds"] = round(item["duration_seconds"] or 0)
        out.append(item)
    return out


def get_daily_activity(days=14, tz_offset_minutes=0):
    """일별 고유 플레이어 수, 세션 수, 총 플레이 시간 (세션 시작일 기준, 로컬 시간대)."""
    days = max(1, min(int(days), 365))
    offset = timedelta(minutes=int(tz_offset_minutes))
    now = utcnow()
    start_local = (now + offset).date() - timedelta(days=days - 1)
    buckets = {}
    for i in range(days):
        d = start_local + timedelta(days=i)
        buckets[d.isoformat()] = {"date": d.isoformat(), "unique_players": set(), "sessions": 0, "playtime_seconds": 0.0}
    cutoff = (datetime.combine(start_local, datetime.min.time(), tzinfo=timezone.utc) - offset - timedelta(days=1)).isoformat()
    with connect() as conn:
        rows = conn.execute(
            "SELECT player_name, joined_at, left_at, duration_seconds FROM player_sessions WHERE joined_at >= ?",
            (cutoff,),
        ).fetchall()
    for row in rows:
        joined = parse_time(row["joined_at"])
        if not joined:
            continue
        key = (joined + offset).date().isoformat()
        bucket = buckets.get(key)
        if bucket is None:
            continue
        bucket["unique_players"].add(row["player_name"])
        bucket["sessions"] += 1
        seconds = row["duration_seconds"] if row["left_at"] else _live_seconds(row["joined_at"], now)
        bucket["playtime_seconds"] += float(seconds or 0)
    out = []
    for bucket in buckets.values():
        out.append({
            "date": bucket["date"],
            "unique_players": len(bucket["unique_players"]),
            "sessions": bucket["sessions"],
            "playtime_seconds": round(bucket["playtime_seconds"]),
        })
    return out


def get_player_totals():
    with connect() as conn:
        row = conn.execute(
            "SELECT COUNT(DISTINCT player_name) AS unique_players, COUNT(*) AS sessions, "
            "COALESCE(SUM(duration_seconds),0) AS completed_seconds FROM player_sessions"
        ).fetchone()
        active = conn.execute("SELECT joined_at FROM player_sessions WHERE left_at IS NULL").fetchall()
    now = utcnow()
    seconds = float(row["completed_seconds"] or 0) + sum(_live_seconds(r["joined_at"], now) for r in active)
    return {
        "unique_players": row["unique_players"] or 0,
        "sessions": row["sessions"] or 0,
        "playtime_seconds": round(seconds),
        "online_now": len(active),
    }
