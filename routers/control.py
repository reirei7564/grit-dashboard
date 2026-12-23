from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from routers.deps import current_user
from services.server import (
    ServerBusyError,
    get_control_state,
    request_server_restart,
    request_server_stop,
    set_auto_restart,
    set_auto_start,
    start_server,
)

router = APIRouter(prefix="/api/control", tags=["Server Control"])


class ToggleRequest(BaseModel):
    enabled: bool


class StopRequest(BaseModel):
    warn_seconds: int = Field(default=0, ge=0, le=600)


@router.get("")
def control_status():
    return get_control_state()


@router.post("/start")
def control_start(request: Request):
    try:
        return {"success": True, **start_server(actor=current_user(request), reason="manual")}
    except ServerBusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/stop")
def control_stop(request: Request, data: StopRequest | None = None):
    try:
        warn = data.warn_seconds if data else 0
        return {"success": True, **request_server_stop(actor=current_user(request), warn_seconds=warn)}
    except ServerBusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"정상 종료 요청 실패: {exc}") from exc


@router.post("/restart")
def control_restart(request: Request, data: StopRequest | None = None):
    try:
        warn = data.warn_seconds if data else 0
        return {"success": True, **request_server_restart(actor=current_user(request), warn_seconds=warn)}
    except ServerBusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.post("/auto-restart")
def auto_restart_setting(data: ToggleRequest, request: Request):
    return {"success": True, **set_auto_restart(data.enabled, actor=current_user(request))}


@router.post("/auto-start")
def auto_start_setting(data: ToggleRequest, request: Request):
    return {"success": True, **set_auto_start(data.enabled, actor=current_user(request))}
