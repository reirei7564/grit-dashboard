from fastapi import APIRouter, HTTPException, Query

from services.db import get_events, get_metrics_history, get_metrics_summary
from services.monitoring import collect_snapshot

router = APIRouter(prefix="/api", tags=["Stats"])


@router.get("/stats")
def get_stats():
    try:
        return collect_snapshot()
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"성능 정보를 가져오지 못했습니다: {exc}") from exc


@router.get("/stats/history")
def stats_history(hours: int = Query(default=24, ge=1, le=744)):
    return {"hours": hours, "points": get_metrics_history(hours)}


@router.get("/stats/summary")
def stats_summary(hours: int = Query(default=24, ge=1, le=744)):
    return get_metrics_summary(hours)


@router.get("/events")
def events(limit: int = Query(default=100, ge=1, le=500), category: str | None = Query(default=None, max_length=20)):
    return {"events": get_events(limit, category)}
