from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from config import BACKUP_DIR, BACKUP_KEEP_COUNT, SAFETY_BACKUP_KEEP_COUNT
from routers.deps import current_user
from services import backup as backup_service
from services.server import is_server_running

router = APIRouter(prefix="/api/backups", tags=["Backups"])


class BackupSettings(BaseModel):
    interval_hours: int = Field(ge=0, le=720)


@router.get("")
def backups_list():
    next_due = backup_service.next_auto_backup_time()
    return {
        "backups": backup_service.list_backups(),
        "automatic_interval_hours": backup_service.get_auto_backup_interval_hours(),
        "next_automatic_backup": next_due.isoformat() if next_due else None,
        "keep_count": BACKUP_KEEP_COUNT,
        "safety_keep_count": SAFETY_BACKUP_KEEP_COUNT,
        "backup_dir": str(BACKUP_DIR),
        "status": backup_service.get_status(),
        "server_running": is_server_running(),
    }


@router.post("")
def create_backup(request: Request):
    try:
        return {"success": True, **backup_service.create_backup(kind="manual", actor=current_user(request))}
    except backup_service.BackupBusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"백업 생성 실패: {exc}") from exc


@router.put("/settings")
def update_settings(data: BackupSettings, request: Request):
    try:
        hours = backup_service.set_auto_backup_interval_hours(data.interval_hours, actor=current_user(request))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    next_due = backup_service.next_auto_backup_time()
    return {"success": True, "automatic_interval_hours": hours,
            "next_automatic_backup": next_due.isoformat() if next_due else None}


@router.get("/{filename}/download")
def download_backup(filename: str):
    try:
        path = backup_service.resolve_backup(filename)
        return FileResponse(path, filename=path.name, media_type="application/zip")
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/{filename}/restore")
def restore_backup(filename: str, request: Request):
    if is_server_running():
        raise HTTPException(status_code=409, detail="먼저 SERVER CONTROL에서 서버를 정상 종료해 주세요.")
    try:
        result = backup_service.restore_backup(filename, actor=current_user(request))
        return {"success": True, **result}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except backup_service.BackupBusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"월드 복원 실패: {exc}") from exc


@router.delete("/{filename}")
def delete_backup(filename: str, request: Request):
    try:
        return {"success": True, **backup_service.delete_backup(filename, actor=current_user(request))}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except backup_service.BackupBusyError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
