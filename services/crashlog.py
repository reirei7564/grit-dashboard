"""크래시 로그에서 핵심(첫 오류와 Caused by)을 뽑고, 분석 결과와 해결 기록을 저장한다."""
import hashlib
import json
import re

from config import SERVER_DIR, SERVER_LOG_FILE
from services import db
from services.crashrules import is_rule_line, match_rule
from services.masking import mask
from services.plugins import find_suspects

MAX_INPUT_BYTES = 2_000_000
MAX_LINE = 1000
MAX_FRAMES = 12
MAX_CAUSE_FRAMES = 5
MAX_EXCERPT_LINES = 90

_LEVEL = re.compile(r"(?:/|\s|\[)(?:ERROR|FATAL|SEVERE)\]")
_EXCEPTION = re.compile(r"(?<![\w$])(?:[a-z_][\w$]*\.){2,}[A-Z][\w$]*(?:Exception|Error)\b")
_FRAME = re.compile(r"^\s*(?:at \S|\.\.\. \d+ more)")
_TIMESTAMP = re.compile(r"^\[\d{2}:\d{2}:\d{2}[^\]]*\]:?\s*|^\[\d{2}:\d{2}:\d{2} \w+\]:?\s*")
_REPORT_NAME = re.compile(r"(?:crash-[\w.-]+\.txt|hs_err_pid\d+\.log)")


class CrashLogError(ValueError):
    pass


# Reading sources

def _read_tail(path):
    with path.open("rb") as file:
        file.seek(0, 2)
        file.seek(max(0, file.tell() - MAX_INPUT_BYTES))
        return file.read().decode("utf-8", errors="replace")


def list_report_files():
    found = []
    for folder, pattern in ((SERVER_DIR / "crash-reports", "*.txt"), (SERVER_DIR, "hs_err_pid*.log")):
        try:
            found += [p for p in folder.glob(pattern) if _REPORT_NAME.fullmatch(p.name)]
        except OSError:
            continue
    return [p.name for p in sorted(found, key=lambda p: p.stat().st_mtime, reverse=True)[:20]]


def read_source(source: str) -> str:
    """source: 'latest' 또는 list_report_files()에 있는 파일 이름."""
    if source == "latest":
        path = SERVER_LOG_FILE
    elif source in list_report_files():
        path = SERVER_DIR / ("crash-reports" if source.startswith("crash-") else "") / source
    else:
        raise CrashLogError("분석할 수 없는 파일입니다.")
    try:
        return _read_tail(path)
    except OSError as exc:
        raise CrashLogError("로그 파일을 읽을 수 없습니다.") from exc


# Extraction

def extract(text: str) -> str:
    """첫 번째 오류 블록과 그 안의 Caused by 사슬만 남긴다."""
    lines = [line[:MAX_LINE].rstrip() for line in text[-MAX_INPUT_BYTES:].splitlines()]

    def is_primary(line):
        return not _FRAME.match(line) and bool(_LEVEL.search(line) or is_rule_line(line))

    def is_error(line):
        return not _FRAME.match(line) and bool(_LEVEL.search(line) or _EXCEPTION.search(line) or is_rule_line(line))

    # ERROR 이상이거나 알려진 오류를 우선한다. 경고 수준의 예외는 무해한 경우가 많아 그다음이다.
    start = next((i for i, line in enumerate(lines) if is_primary(line)), None)
    if start is None:
        start = next((i for i, line in enumerate(lines) if is_error(line)), None)
    if start is None:
        return ""
    # 바로 앞의 ERROR 줄(예: "Error occurred while enabling X")은 문맥이므로 포함한다.
    while start > 0 and _LEVEL.search(lines[start - 1]):
        start -= 1

    result, frames, limit, in_trace = [], 0, MAX_FRAMES, False
    for line in lines[start:]:
        if len(result) >= MAX_EXCERPT_LINES:
            break
        if _FRAME.match(line):
            in_trace = True
            frames += 1
            if frames <= limit:
                result.append(line)
            continue
        if line.lstrip().startswith(("Caused by:", "Suppressed:")):
            frames, limit, in_trace = 0, MAX_CAUSE_FRAMES, True
            result.append(line)
            continue
        if in_trace:
            break  # 스택트레이스가 끝났다.
        if not line.strip():
            continue
        if not is_error(line) and len(result) >= 6:
            break
        result.append(line)
    return "\n".join(result)


def fingerprint(excerpt: str, rule) -> str:
    """같은 오류면 시각, 줄 번호, 값이 달라도 같은 지문이 나온다."""
    parts = [rule["id"]] if rule else []
    lines = excerpt.splitlines()
    parts += _EXCEPTION.findall(excerpt)[:4]
    parts += [re.sub(r"\(.*|\$\$Lambda.*|^\s*at (?:[\w.-]+//)?", "", line)
              for line in lines if line.lstrip().startswith("at ")][:5]
    if not parts and lines:
        parts.append(re.sub(r"\d+", "#", _TIMESTAMP.sub("", lines[0])))
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:16]


def _title(excerpt, rule):
    if rule:
        return rule["title"]
    names = _EXCEPTION.findall(excerpt)
    if names:
        return names[-1].rsplit(".", 1)[-1]
    return _TIMESTAMP.sub("", excerpt.splitlines()[0])[:120]


# Analysis and history

def analyze(text: str, source: str):
    """분석해 저장한다. 저장되는 내용은 모두 가린 뒤의 텍스트다."""
    raw = extract(text)
    if not raw:
        raise CrashLogError("오류를 찾지 못했습니다.")
    # 원인 플러그인과 지문은 가리기 전 원문으로 판단한다.
    rule = match_rule(raw)
    suspects = find_suspects(raw)
    key = fingerprint(raw, rule)
    advice = rule["advice"] if rule else None
    if advice is None and source in ("latest", "pasted") and not _LEVEL.search(raw):
        advice = "ERROR 수준의 기록은 없고 예외만 발견했습니다. 서버가 정상 동작 중이라면 무시해도 되는 경우가 많습니다."
    excerpt = mask(raw, context=text)
    title = mask(_title(raw, rule), context=text)
    now = db.utcnow_text()
    with db.connect() as conn:
        conn.execute(
            "INSERT INTO crash_reports(fingerprint,created_at,last_seen_at,seen_count,source,title,excerpt,"
            "rule_id,advice,suspects) VALUES(?,?,?,1,?,?,?,?,?,?) "
            "ON CONFLICT(fingerprint) DO UPDATE SET last_seen_at=excluded.last_seen_at, "
            "seen_count=seen_count+1, source=excluded.source, excerpt=excluded.excerpt, "
            "title=excluded.title, rule_id=excluded.rule_id, advice=excluded.advice, suspects=excluded.suspects",
            (key, now, now, source[:100], title, excerpt, rule["id"] if rule else None,
             advice, json.dumps(suspects, ensure_ascii=False)),
        )
    return get_report(key)


def _row(row, fixes):
    data = dict(row)
    data["suspects"] = json.loads(data["suspects"] or "[]")
    data["fixes"] = fixes
    return data


def get_report(key):
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM crash_reports WHERE fingerprint=?", (key,)).fetchone()
        if row is None:
            return None
        fixes = [dict(r) for r in conn.execute(
            "SELECT id, created_at, actor, note FROM crash_fixes WHERE fingerprint=? ORDER BY id DESC", (key,))]
    return _row(row, fixes)


def list_reports(limit=50):
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT r.fingerprint, r.title, r.last_seen_at, r.seen_count, r.source, "
            "(SELECT COUNT(*) FROM crash_fixes f WHERE f.fingerprint=r.fingerprint) AS fix_count "
            "FROM crash_reports r ORDER BY r.last_seen_at DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def add_fix(key, note, actor):
    note = mask(note.strip())
    if not note:
        raise CrashLogError("해결 방법을 입력해 주세요.")
    if get_report(key) is None:
        raise CrashLogError("없는 오류 기록입니다.")
    with db.connect() as conn:
        conn.execute("INSERT INTO crash_fixes(fingerprint,created_at,actor,note) VALUES(?,?,?,?)",
                     (key, db.utcnow_text(), actor, note[:2000]))
    return get_report(key)


def delete_report(key):
    with db.connect() as conn:
        conn.execute("DELETE FROM crash_fixes WHERE fingerprint=?", (key,))
        return conn.execute("DELETE FROM crash_reports WHERE fingerprint=?", (key,)).rowcount > 0


def save_ai_summary(key, text):
    with db.connect() as conn:
        conn.execute("UPDATE crash_reports SET ai_summary=? WHERE fingerprint=?", (mask(text), key))
