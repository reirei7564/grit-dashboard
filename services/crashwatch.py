"""크래시 감지 시 자동 분석과 알림."""
import threading

from services import crashlog, db, discord


def build_message(report, heading):
    lines = [f"**[GRIT] {heading}**", report["title"]]
    if report["suspects"]:
        lines.append("원인 후보: " + ", ".join(s["name"] for s in report["suspects"][:3]))
    if report["fixes"]:
        lines.append("지난번 해결 방법: " + report["fixes"][0]["note"][:500])
    elif report["advice"]:
        lines.append("권장 조치: " + report["advice"])
    lines.append(f"발생 횟수: {report['seen_count']}")
    return "\n".join(lines)


def _process(text):
    try:
        try:
            report = crashlog.analyze(text, "auto")
        except crashlog.CrashLogError:
            discord.notify("crash-unknown", "**[GRIT] 서버가 비정상 종료되었습니다.**\n로그에서 원인을 찾지 못했습니다.")
            return
        db.log_event("crash", "analyzed", report["title"])
        discord.notify(report["fingerprint"], build_message(report, "서버가 비정상 종료되었습니다"))
    except Exception as exc:
        db.log_event("crash", "analysis_failed", type(exc).__name__)


def on_crash():
    """감시 스레드에서 호출한다. 재시작하면 latest.log가 새로 쓰이므로 내용은 여기서 바로 읽는다."""
    try:
        text = crashlog.read_source("latest")
    except crashlog.CrashLogError:
        text = ""
    thread = threading.Thread(target=_process, args=(text,), name="grit-crash", daemon=True)
    thread.start()
    return thread


def on_crash_loop(message):
    threading.Thread(target=discord.notify, args=("crash-loop", f"**[GRIT] 자동 재시작 중단**\n{message}"),
                     daemon=True).start()
