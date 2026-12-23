from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from routers.deps import current_user
from services import ai, crashlog, db, discord

router = APIRouter(prefix="/api/crashes", tags=["Crashes"])


class AnalyzeRequest(BaseModel):
    source: str = Field(default="latest", max_length=100)
    text: str | None = Field(default=None, max_length=crashlog.MAX_INPUT_BYTES)


class FixRequest(BaseModel):
    note: str = Field(min_length=1, max_length=2000)


def _report(key):
    report = crashlog.get_report(key)
    if report is None:
        raise HTTPException(status_code=404, detail="없는 오류 기록입니다.")
    return report


@router.get("")
def overview():
    return {
        "reports": crashlog.list_reports(),
        "files": crashlog.list_report_files(),
        "ai": ai.status(),
        "discord_configured": discord.is_configured(),
    }


@router.post("/analyze")
def analyze(data: AnalyzeRequest):
    try:
        if data.text and data.text.strip():
            return crashlog.analyze(data.text, "pasted")
        return crashlog.analyze(crashlog.read_source(data.source), data.source)
    except crashlog.CrashLogError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/discord-test")
def discord_test():
    try:
        discord.send("[GRIT] 알림 테스트입니다.")
    except discord.DiscordError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"success": True}


@router.get("/{key}")
def report(key: str):
    return _report(key)


@router.post("/{key}/fixes")
def add_fix(key: str, data: FixRequest, request: Request):
    _report(key)
    try:
        return crashlog.add_fix(key, data.note, current_user(request))
    except crashlog.CrashLogError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{key}/ai-preview")
def ai_preview(key: str):
    """AI에게 실제로 보내는 내용을 그대로 보여 준다."""
    return {"system": ai.SYSTEM_PROMPT, "prompt": ai.build_prompt(_report(key))}


@router.post("/{key}/ai")
def ai_explain(key: str, request: Request):
    item = _report(key)
    try:
        text = ai.explain(item)
    except ai.AIError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    crashlog.save_ai_summary(key, text)
    db.log_event("crash", "ai_analysis", item["title"], actor=current_user(request))
    return _report(key)


@router.delete("/{key}")
def delete(key: str):
    if not crashlog.delete_report(key):
        raise HTTPException(status_code=404, detail="없는 오류 기록입니다.")
    return {"success": True}
