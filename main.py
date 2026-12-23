"""GRIT 대시보드 진입점.

실행 방법 (어느 쪽이든 동작):
    run_dashboard.bat 더블클릭
    python main.py            <- 시스템 Python으로 실행해도 .venv로 자동 전환
    .venv\\Scripts\\python.exe -m uvicorn main:app --host 127.0.0.1 --port 8000
"""
import sys
from pathlib import Path

if __name__ == "__main__":
    # 시스템 Python으로 실행된 경우 프로젝트의 .venv로 다시 실행한다.
    _venv_python = Path(__file__).resolve().parent / ".venv" / "Scripts" / "python.exe"
    try:
        import dotenv  # noqa: F401
        import fastapi  # noqa: F401
        import psutil  # noqa: F401
        import uvicorn  # noqa: F401
    except ImportError as _exc:
        if _venv_python.is_file() and Path(sys.executable).resolve() != _venv_python.resolve():
            import subprocess
            print(f"[GRIT] 현재 Python({sys.executable})에 필요한 패키지가 없어 .venv로 다시 실행합니다.")
            try:
                sys.exit(subprocess.call([str(_venv_python), str(Path(__file__).resolve()), *sys.argv[1:]]))
            except KeyboardInterrupt:
                sys.exit(0)
        print(f"[GRIT] 필요한 패키지가 없습니다 ({_exc.name}). install.bat을 먼저 실행해 주세요.")
        sys.exit(1)

from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from config import (
    ALLOWED_HOSTS,
    BACKGROUND_TASKS,
    BASE_DIR,
    DASHBOARD_HOST,
    DASHBOARD_PORT,
    ENABLE_API_DOCS,
)
from routers import auth as auth_router
from routers import backups, console, control, crashes, logs, players, schedules, stats, world
from services import auth, db
from services.backup import start_backup_scheduler, stop_backup_scheduler
from services.db import init_db
from services.monitoring import start_monitoring, stop_monitoring
from services.scheduler import start_scheduler, stop_scheduler
from services.server import init_control

STATIC_DIR = BASE_DIR / "static"


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    if BACKGROUND_TASKS:
        init_control()
        start_monitoring()
        start_backup_scheduler()
        start_scheduler()
    db.log_event("system", "dashboard_start", f"listening on {DASHBOARD_HOST}:{DASHBOARD_PORT}")
    yield
    if BACKGROUND_TASKS:
        stop_monitoring()
        stop_backup_scheduler()
        stop_scheduler()
    db.log_event("system", "dashboard_stop")


app = FastAPI(
    title="GRIT Minecraft Control API",
    description="Local Paper server management dashboard",
    version="0.1.0",
    lifespan=lifespan,
    docs_url="/docs" if ENABLE_API_DOCS else None,
    redoc_url=None,
    openapi_url="/openapi.json" if ENABLE_API_DOCS else None,
)

# Security middleware

PUBLIC_PATHS = {"/login", "/api/auth/status", "/api/auth/login", "/api/auth/setup", "/favicon.ico"}
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self'; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com; img-src 'self' data:; connect-src 'self'; "
        "frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    ),
}


def _origin_ok(request: Request) -> bool:
    """브라우저가 보낸 Origin/Referer가 이 대시보드와 같은 출처인지 확인 (CSRF 방어 보조)."""
    source = request.headers.get("origin") or request.headers.get("referer")
    if not source or source == "null":
        return source is None
    host = request.headers.get("host", "")
    return urlsplit(source).netloc == host


def _with_headers(response):
    for key, value in SECURITY_HEADERS.items():
        response.headers.setdefault(key, value)
    if response.headers.get("content-type", "").startswith(("text/html", "application/json")):
        response.headers.setdefault("Cache-Control", "no-store")
    return response


@app.middleware("http")
async def security_middleware(request: Request, call_next):
    path = request.url.path
    method = request.method.upper()
    session = auth.get_session(request.cookies.get(auth.COOKIE_NAME))
    request.state.session = session
    request.state.user = session["username"] if session else None

    is_api = path.startswith("/api/")
    is_public = path in PUBLIC_PATHS or path.startswith("/static/")

    if method in UNSAFE_METHODS and not _origin_ok(request):
        return _with_headers(JSONResponse({"detail": "다른 사이트에서 온 요청은 허용되지 않습니다."}, status_code=403))

    if not is_public and session is None:
        if is_api or path in ("/docs", "/openapi.json"):
            return _with_headers(JSONResponse({"detail": "로그인이 필요합니다."}, status_code=401))
        return _with_headers(RedirectResponse("/login", status_code=303))

    if session is not None and method in UNSAFE_METHODS and is_api and path not in PUBLIC_PATHS:
        if not auth.csrf_matches(session, request.headers.get(auth.CSRF_HEADER)):
            return _with_headers(JSONResponse({"detail": "CSRF 토큰이 없거나 올바르지 않습니다. 새로고침 후 다시 시도해 주세요."},
                                              status_code=403))

    response = await call_next(request)

    if is_api and method in UNSAFE_METHODS and not path.startswith("/api/auth/"):
        db.log_event("audit", f"{method} {path}", f"status {response.status_code}",
                     actor=request.state.user or "anonymous",
                     ip=request.client.host if request.client else None)
    return _with_headers(response)


_allowed_hosts = {"127.0.0.1", "localhost", "::1", "[::1]", DASHBOARD_HOST, *ALLOWED_HOSTS}
if DASHBOARD_HOST in ("0.0.0.0", "::"):
    # 모든 주소로 열 때는 ALLOWED_HOSTS에 접속할 주소(IP/도메인)를 반드시 넣어야 한다.
    _allowed_hosts.discard(DASHBOARD_HOST)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=sorted(_allowed_hosts))

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", include_in_schema=False)
def home():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/login", include_in_schema=False)
def login_page(request: Request):
    if request.state.session is not None:
        return RedirectResponse("/", status_code=303)
    return FileResponse(STATIC_DIR / "login.html")


app.include_router(auth_router.router)
app.include_router(world.router)
app.include_router(players.router)
app.include_router(console.router)
app.include_router(logs.router)
app.include_router(stats.router)
app.include_router(backups.router)
app.include_router(control.router)
app.include_router(schedules.router)
app.include_router(crashes.router)


def _already_running(host, port):
    import socket
    import urllib.request
    probe_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(1)
        if sock.connect_ex((probe_host, port)) != 0:
            return None
    try:
        with urllib.request.urlopen(f"http://{probe_host}:{port}/api/auth/status", timeout=3) as resp:
            return "grit" if resp.status == 200 else "other"
    except Exception:
        return "other"


if __name__ == "__main__":
    import uvicorn

    url = f"http://{'127.0.0.1' if DASHBOARD_HOST in ('0.0.0.0', '::') else DASHBOARD_HOST}:{DASHBOARD_PORT}"
    state = _already_running(DASHBOARD_HOST, DASHBOARD_PORT)
    if state == "grit":
        print(f"[GRIT] 대시보드가 이미 실행 중입니다: {url}")
        sys.exit(0)
    if state == "other":
        print(f"[GRIT] {DASHBOARD_PORT} 포트를 다른 프로그램이 사용 중입니다. .env의 DASHBOARD_PORT를 바꿔 주세요.")
        sys.exit(1)
    if not auth.is_loopback(DASHBOARD_HOST) and DASHBOARD_HOST not in ("localhost",):
        print(f"[GRIT] 경고: {DASHBOARD_HOST}로 열면 다른 기기에서도 접속할 수 있습니다. "
              "강한 비밀번호를 사용하고 ALLOWED_HOSTS를 설정해 주세요.")
    print(f"[GRIT] 대시보드 시작: {url}  (종료: Ctrl+C)")
    uvicorn.run(app, host=DASHBOARD_HOST, port=DASHBOARD_PORT, log_level="info", access_log=False)
