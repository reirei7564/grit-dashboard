from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from config import SESSION_HOURS
from routers.deps import client_ip, current_user
from services import auth, db

router = APIRouter(prefix="/api/auth", tags=["Auth"])


class Credentials(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=256)
    new_password: str = Field(min_length=1, max_length=256)


def _set_cookie(response: Response, request: Request, token: str):
    response.set_cookie(
        auth.COOKIE_NAME, token, max_age=SESSION_HOURS * 3600, httponly=True,
        samesite="strict", secure=request.url.scheme == "https", path="/",
    )


@router.get("/status")
def auth_status(request: Request):
    session = getattr(request.state, "session", None)
    setup_required = not auth.has_users()
    return {
        "authenticated": session is not None,
        "username": session["username"] if session else None,
        "csrf_token": session["csrf_token"] if session else None,
        "setup_required": setup_required,
        "setup_allowed": setup_required and auth.is_loopback(client_ip(request)),
        "session_expires_at": session["expires_at"] if session else None,
    }


@router.post("/setup")
def initial_setup(data: Credentials, request: Request, response: Response):
    ip = client_ip(request)
    if not auth.is_loopback(ip):
        raise HTTPException(status_code=403, detail="최초 관리자 설정은 서버가 실행 중인 PC에서만 할 수 있습니다.")
    try:
        username = auth.create_initial_user(data.username, data.password)
    except auth.AuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    token, csrf = auth.create_session(username, ip, request.headers.get("user-agent"))
    _set_cookie(response, request, token)
    db.log_event("auth", "setup", f"admin account '{username}' created", actor=username, ip=ip)
    return {"success": True, "username": username, "csrf_token": csrf}


@router.post("/login")
def login(data: Credentials, request: Request, response: Response):
    ip = client_ip(request)
    if not auth.has_users():
        raise HTTPException(status_code=409, detail="먼저 관리자 계정을 설정해야 합니다.")
    try:
        username = auth.authenticate(data.username, data.password, ip)
    except auth.LoginLocked as exc:
        raise HTTPException(status_code=429, detail=str(exc), headers={"Retry-After": str(exc.retry_after)}) from exc
    if not username:
        raise HTTPException(status_code=401, detail="아이디 또는 비밀번호가 올바르지 않습니다.")
    token, csrf = auth.create_session(username, ip, request.headers.get("user-agent"))
    _set_cookie(response, request, token)
    db.log_event("auth", "login", None, actor=username, ip=ip)
    return {"success": True, "username": username, "csrf_token": csrf}


@router.post("/logout")
def logout(request: Request, response: Response):
    auth.delete_session(request.cookies.get(auth.COOKIE_NAME))
    response.delete_cookie(auth.COOKIE_NAME, path="/")
    db.log_event("auth", "logout", None, actor=current_user(request), ip=client_ip(request))
    return {"success": True}


@router.post("/logout-all")
def logout_all(request: Request, response: Response):
    user = current_user(request)
    count = auth.delete_all_sessions(user)
    response.delete_cookie(auth.COOKIE_NAME, path="/")
    db.log_event("auth", "logout_all", f"{count} sessions", actor=user, ip=client_ip(request))
    return {"success": True, "sessions_closed": count}


@router.post("/password")
def change_password(data: PasswordChange, request: Request, response: Response):
    user = current_user(request)
    ip = client_ip(request)
    try:
        auth.check_login_allowed(ip, user)
    except auth.LoginLocked as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    if not auth.authenticate(user, data.current_password, ip):
        raise HTTPException(status_code=401, detail="현재 비밀번호가 올바르지 않습니다.")
    try:
        auth.set_password(user, data.new_password)
    except auth.AuthError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    # 비밀번호 변경 시 모든 세션이 끊기므로 현재 브라우저는 새 세션 발급
    token, csrf = auth.create_session(user, ip, request.headers.get("user-agent"))
    _set_cookie(response, request, token)
    db.log_event("auth", "password_changed", None, actor=user, ip=ip)
    return {"success": True, "csrf_token": csrf}


@router.get("/sessions")
def sessions(request: Request):
    return {"sessions": auth.list_sessions(current_user(request))}
