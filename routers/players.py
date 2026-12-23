import re

from fastapi import APIRouter, HTTPException, Query, Request

from routers.deps import client_ip, current_user
from services import db
from services.db import get_daily_activity, get_player_analytics, get_player_sessions, get_player_totals
from services.rcon import execute_rcon, get_player_data

router = APIRouter(prefix="/api/players", tags=["Players"])


def validate_player_name(name: str):
    if not re.fullmatch(r"[A-Za-z0-9_]{3,16}", name):
        raise HTTPException(status_code=400, detail="올바르지 않은 Minecraft 닉네임입니다.")


def _run(request: Request, action: str, player: str, command: str):
    try:
        result = execute_rcon(command, use_cache=False)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    db.log_event("player", action, player, actor=current_user(request), ip=client_ip(request))
    return {"success": True, "action": action, "player": player, "result": result}


@router.post("/{player_name}/kick")
def kick_player(player_name: str, request: Request):
    validate_player_name(player_name)
    try:
        data = get_player_data()
    except Exception as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if player_name not in data["names"]:
        raise HTTPException(status_code=404, detail="현재 접속 중인 플레이어가 아닙니다.")
    return _run(request, "kick", player_name, f"kick {player_name} Removed by server admin")


@router.post("/{player_name}/whitelist")
def add_whitelist(player_name: str, request: Request):
    validate_player_name(player_name)
    return _run(request, "whitelist_add", player_name, f"whitelist add {player_name}")


@router.delete("/{player_name}/whitelist")
def remove_whitelist(player_name: str, request: Request):
    validate_player_name(player_name)
    return _run(request, "whitelist_remove", player_name, f"whitelist remove {player_name}")


@router.post("/{player_name}/op")
def give_op(player_name: str, request: Request):
    validate_player_name(player_name)
    return _run(request, "op", player_name, f"op {player_name}")


@router.delete("/{player_name}/op")
def remove_op(player_name: str, request: Request):
    validate_player_name(player_name)
    return _run(request, "deop", player_name, f"deop {player_name}")


@router.get("/analytics/history")
def player_analytics():
    return {"players": get_player_analytics(), "totals": get_player_totals()}


@router.get("/analytics/daily")
def daily_activity(days: int = Query(default=14, ge=1, le=365),
                   tz_offset_minutes: int = Query(default=0, ge=-840, le=840)):
    return {"days": get_daily_activity(days, tz_offset_minutes)}


@router.get("/{player_name}/sessions")
def player_sessions(player_name: str, limit: int = Query(default=30, ge=1, le=500)):
    validate_player_name(player_name)
    return {"player": player_name, "sessions": get_player_sessions(player_name, limit)}
