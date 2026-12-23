from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from routers.deps import client_ip, current_user
from services import db
from services.commands import ALLOWED_COMMANDS, CommandNotAllowed, clean_command, validate_command
from services.rcon import execute_rcon

router = APIRouter(prefix="/api/console", tags=["Console"])


class ConsoleCommand(BaseModel):
    command: str = Field(min_length=1, max_length=300)

    @field_validator("command")
    @classmethod
    def clean(cls, value):
        return clean_command(value)


@router.get("/allowed")
def allowed_commands():
    return {"commands": sorted(ALLOWED_COMMANDS)}


@router.post("")
def run_console_command(data: ConsoleCommand, request: Request):
    try:
        command = validate_command(data.command)
    except CommandNotAllowed as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    db.log_event("console", "command", command, actor=current_user(request), ip=client_ip(request))
    try:
        result = execute_rcon(command, use_cache=False)
        return {"success": True, "command": command, "result": result}
    except Exception as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
