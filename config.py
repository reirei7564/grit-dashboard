import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
# 이미 설정된 환경 변수(테스트 등)는 덮어쓰지 않는다.
load_dotenv(BASE_DIR / ".env")


def _bool(name, default):
    return os.getenv(name, str(default)).strip().lower() in ("1", "true", "yes", "on")


def _int(name, default, minimum=None, maximum=None):
    try:
        value = int(os.getenv(name, str(default)))
    except ValueError:
        value = default
    if minimum is not None:
        value = max(minimum, value)
    if maximum is not None:
        value = min(maximum, value)
    return value


def _path(name, default):
    value = Path(os.getenv(name, default)).expanduser()
    if not value.is_absolute():
        value = (BASE_DIR / value).resolve()
    return value


SERVER_DIR = _path("SERVER_DIR", r"C:\MinecraftDev\server")
START_BAT = SERVER_DIR / os.getenv("START_BAT", "start.bat")
SERVER_JAR = os.getenv("SERVER_JAR", "paper.jar")
SERVER_LOG_FILE = SERVER_DIR / "logs" / "latest.log"
SERVER_PROPERTIES = SERVER_DIR / "server.properties"
# 서버 콘솔 창을 보이게 띄울지 여부 (false면 숨김 창으로 실행)
SERVER_CONSOLE_VISIBLE = _bool("SERVER_CONSOLE_VISIBLE", True)
SERVER_STOP_TIMEOUT_SECONDS = _int("SERVER_STOP_TIMEOUT_SECONDS", 90, 15, 600)

BACKUP_DIR = _path("BACKUP_DIR", r"C:\MinecraftDev\backups")
DATABASE_PATH = _path("DATABASE_PATH", str(BASE_DIR / "data" / "grit.db"))
# 자동 백업 기본값 (대시보드 BACKUPS 화면에서 변경 가능, 0이면 끔)
BACKUP_INTERVAL_HOURS = _int("BACKUP_INTERVAL_HOURS", 24, 0, 24 * 30)
BACKUP_KEEP_COUNT = _int("BACKUP_KEEP_COUNT", 7, 1, 500)
SAFETY_BACKUP_KEEP_COUNT = _int("SAFETY_BACKUP_KEEP_COUNT", 3, 1, 50)

RCON_HOST = os.getenv("RCON_HOST", "127.0.0.1")
RCON_PORT = _int("RCON_PORT", 25575)
RCON_PASSWORD = os.getenv("RCON_PASSWORD", "")

DASHBOARD_HOST = os.getenv("DASHBOARD_HOST", "127.0.0.1")
DASHBOARD_PORT = _int("DASHBOARD_PORT", 8000, 1, 65535)
# 추가로 허용할 Host 헤더 (쉼표 구분). DNS 리바인딩 방지용.
ALLOWED_HOSTS = [h.strip() for h in os.getenv("ALLOWED_HOSTS", "").split(",") if h.strip()]

# 자동 재시작 기본값 (대시보드에서 바꾸면 DB에 저장된 값이 우선)
AUTO_RESTART_DEFAULT = _bool("AUTO_RESTART_ENABLED", False)
# 대시보드가 켜질 때 마인크래프트 서버도 자동으로 시작
AUTO_START_SERVER = _bool("AUTO_START_SERVER", False)
CRASH_RESTART_LIMIT = _int("CRASH_RESTART_LIMIT", 3, 1, 20)
CRASH_RESTART_WINDOW_MINUTES = _int("CRASH_RESTART_WINDOW_MINUTES", 10, 1, 240)

METRICS_RETENTION_DAYS = _int("METRICS_RETENTION_DAYS", 30, 1, 3650)

SESSION_HOURS = _int("SESSION_HOURS", 12, 1, 24 * 30)
LOGIN_MAX_FAILURES = _int("LOGIN_MAX_FAILURES", 5, 1, 100)
LOGIN_LOCK_MINUTES = _int("LOGIN_LOCK_MINUTES", 5, 1, 1440)
ENABLE_API_DOCS = _bool("ENABLE_API_DOCS", False)

# 크래시 분석의 외부 전송 기능. 둘 다 설정하지 않으면 아무것도 밖으로 나가지 않는다.
AI_ANALYSIS_ENABLED = _bool("AI_ANALYSIS_ENABLED", False)
AI_MODEL = os.getenv("AI_MODEL", "claude-opus-5-6")
DISCORD_WEBHOOK_URL = os.getenv("DISCORD_WEBHOOK_URL", "").strip()

# 테스트에서 백그라운드 스레드(모니터링, 스케줄러)를 끄기 위한 스위치
BACKGROUND_TASKS = _bool("GRIT_BACKGROUND_TASKS", True)
