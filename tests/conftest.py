"""테스트 공통 설정.

실제 서버 폴더/백업 폴더/DB를 건드리지 않도록 config를 import하기 전에 임시 경로를 환경 변수로 지정한다.
(.env는 load_dotenv가 기존 환경 변수를 덮어쓰지 않으므로 무시된다.)
"""
import os
import shutil
import sys
import tempfile
import warnings
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
warnings.filterwarnings("ignore", category=DeprecationWarning)

TMP = Path(tempfile.mkdtemp(prefix="grit-test-"))
os.environ.update({
    "SERVER_DIR": str(TMP / "server"),
    "BACKUP_DIR": str(TMP / "backups"),
    "DATABASE_PATH": str(TMP / "grit.db"),
    "SERVER_JAR": "grit-test-never-running.jar",
    "RCON_HOST": "127.0.0.1",
    "RCON_PORT": "1",
    "RCON_PASSWORD": "test-password",
    "AI_ANALYSIS_ENABLED": "false",
    "DISCORD_WEBHOOK_URL": "",
    "GRIT_BACKGROUND_TASKS": "false",
    "AUTO_START_SERVER": "false",
    "AUTO_RESTART_ENABLED": "false",
    "BACKUP_INTERVAL_HOURS": "24",
    "BACKUP_KEEP_COUNT": "2",
    "SAFETY_BACKUP_KEEP_COUNT": "1",
    "DASHBOARD_HOST": "127.0.0.1",
    "LOGIN_MAX_FAILURES": "3",
    "CRASH_RESTART_LIMIT": "2",
})

import config  # noqa: E402
from services import auth, db  # noqa: E402

ADMIN_USER = "admin"
ADMIN_PASSWORD = "Test-Passw0rd-123"


def build_server_dir():
    server = config.SERVER_DIR
    if server.exists():
        shutil.rmtree(server)
    (server / "world" / "region").mkdir(parents=True)
    (server / "world_nether" / "DIM-1").mkdir(parents=True)
    (server / "logs").mkdir()
    (server / "server.properties").write_text("level-name=world\nmax-players=20\ngamemode=survival\n", encoding="utf-8")
    (server / "world" / "level.dat").write_bytes(b"original-level")
    (server / "world" / "region" / "r.0.0.mca").write_bytes(b"x" * 5000)
    (server / "world" / "session.lock").write_bytes(b"lock")
    (server / "world_nether" / "DIM-1" / "data.dat").write_bytes(b"nether")
    (server / "start.bat").write_text("@echo off\r\necho test\r\n", encoding="utf-8")
    (server / "logs" / "latest.log").write_text("[00:00:00] [Server thread/INFO]: Done (1.0s)!\n", encoding="utf-8")
    return server


@pytest.fixture(autouse=True)
def clean_state():
    for suffix in ("", "-wal", "-shm"):
        Path(str(config.DATABASE_PATH) + suffix).unlink(missing_ok=True)
    if config.BACKUP_DIR.exists():
        shutil.rmtree(config.BACKUP_DIR)
    build_server_dir()
    db.init_db()
    auth.reset_rate_limits()
    from services import rcon, server
    server._crash_times.clear()
    server._state.update(auto_restart_enabled=False, desired_running=None, operation=None, last_action="none",
                         last_error=None, last_start_requested_at=0.0, start_pending=False,
                         was_running=False, last_shutdown=None)
    server._launcher = None
    server._cached_proc = None
    server.RESTORE_IN_PROGRESS.clear()
    rcon.reset_connection()
    yield


def make_client(ip="127.0.0.1"):
    from fastapi.testclient import TestClient

    from main import app
    return TestClient(app, base_url="http://127.0.0.1:8000", client=(ip, 50000))


@pytest.fixture
def client():
    with make_client() as c:
        yield c


@pytest.fixture
def auth_client(client):
    response = client.post("/api/auth/setup", json={"username": ADMIN_USER, "password": ADMIN_PASSWORD})
    assert response.status_code == 200, response.text
    client.headers["X-CSRF-Token"] = response.json()["csrf_token"]
    return client
