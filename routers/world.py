import time
from datetime import datetime

from fastapi import APIRouter

from config import SERVER_DIR, SERVER_PROPERTIES
from services.rcon import execute_rcon, get_player_data
from services.server import get_server_process_info

router = APIRouter(tags=["World"])


def read_server_properties():
    values = {}
    if SERVER_PROPERTIES.is_file():
        for line in SERVER_PROPERTIES.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip()
    return values


def directory_size(path):
    total = 0
    if path.is_dir():
        for item in path.rglob("*"):
            try:
                if item.is_file():
                    total += item.stat().st_size
            except OSError:
                continue
    return total


@router.get("/api/health")
def health():
    process = get_server_process_info()
    try:
        players = get_player_data() if process["running"] else {"online": 0, "max": 0, "names": []}
        rcon_status = "connected" if process["running"] else "offline"
    except Exception as exc:
        players = {"online": 0, "max": 0, "names": []}
        rcon_status = f"unavailable: {exc}"
    return {
        "api_status": "running",
        "minecraft_status": "online" if process["running"] else "offline",
        "rcon_status": rcon_status,
        "checked_at": datetime.now().astimezone().isoformat(),
        "players": players,
    }


@router.get("/api/status")
def server_status():
    result = health()
    return {"status": result["minecraft_status"], "players": result["players"]}


_version_cache = {"pid": None, "value": None}


def _server_version(pid):
    # Paper의 version 명령은 처음에 "Checking version, please wait..."만 돌려주므로 잠시 후 다시 묻고,
    # 같은 서버 프로세스 동안은 결과를 캐시한다.
    if _version_cache["pid"] == pid and _version_cache["value"]:
        return _version_cache["value"]
    value = execute_rcon("version", use_cache=False).strip()
    if "checking version" in value.lower():
        time.sleep(1.5)
        value = execute_rcon("version", use_cache=False).strip()
    if value and "checking version" not in value.lower():
        _version_cache.update(pid=pid, value=value)
    return value or "Unavailable"


@router.get("/api/world")
def world_info():
    properties = read_server_properties()
    world_name = properties.get("level-name", "world")
    world_path = SERVER_DIR / world_name
    version = "Unavailable"
    process = get_server_process_info()
    if process["running"]:
        try:
            version = _server_version(process["pid"])
        except Exception:
            pass
    return {
        "server_directory": str(SERVER_DIR),
        "server_version": version,
        "world_name": world_name,
        "world_exists": world_path.is_dir(),
        "world_size_mb": round(directory_size(world_path) / (1024 * 1024), 2),
        "properties": {
            key: properties.get(key)
            for key in ("gamemode", "difficulty", "hardcore", "max-players", "view-distance", "simulation-distance", "level-seed")
        },
    }


@router.get("/api/players")
def players():
    try:
        return get_player_data()
    except Exception as exc:
        return {"online": 0, "max": 0, "names": [], "error": str(exc)}
