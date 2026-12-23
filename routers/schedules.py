from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from routers.deps import current_user
from services import scheduler

router = APIRouter(prefix="/api/schedules", tags=["Schedules"])


class ScheduleIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    action: str
    kind: str
    time_of_day: str | None = None
    weekdays: str | None = None
    interval_minutes: int | None = None
    command: str | None = Field(default=None, max_length=300)
    warn_seconds: int = 0
    enabled: bool = True


class ScheduleUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=60)
    action: str | None = None
    kind: str | None = None
    time_of_day: str | None = None
    weekdays: str | None = None
    interval_minutes: int | None = None
    command: str | None = Field(default=None, max_length=300)
    warn_seconds: int | None = None
    enabled: bool | None = None


@router.get("")
def list_schedules():
    return {"schedules": scheduler.list_schedules(), "actions": list(scheduler.ACTIONS)}


@router.post("")
def create_schedule(data: ScheduleIn, request: Request):
    try:
        return {"success": True, "schedule": scheduler.create_schedule(data.model_dump(), actor=current_user(request))}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.put("/{schedule_id}")
def update_schedule(schedule_id: int, data: ScheduleUpdate, request: Request):
    try:
        changes = data.model_dump(exclude_unset=True)
        return {"success": True,
                "schedule": scheduler.update_schedule(schedule_id, changes, actor=current_user(request))}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0])) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/{schedule_id}")
def delete_schedule(schedule_id: int, request: Request):
    try:
        return {"success": True, **scheduler.delete_schedule(schedule_id, actor=current_user(request))}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0])) from exc


@router.post("/{schedule_id}/run")
def run_schedule(schedule_id: int, request: Request):
    try:
        scheduler.run_now(schedule_id, actor=current_user(request))
        return {"success": True, "message": "예약 작업을 지금 실행했습니다. 결과는 잠시 후 목록에서 확인해 주세요."}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc.args[0])) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
