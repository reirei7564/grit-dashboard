from fastapi import APIRouter, HTTPException, Query

from config import SERVER_LOG_FILE

router = APIRouter(prefix="/api/logs", tags=["Logs"])


@router.get("")
def get_server_logs(offset: int = Query(default=0, ge=0)):
    if not SERVER_LOG_FILE.is_file():
        raise HTTPException(status_code=404, detail=f"서버 로그 파일을 찾을 수 없습니다: {SERVER_LOG_FILE}")
    try:
        with SERVER_LOG_FILE.open("r", encoding="utf-8", errors="replace") as file:
            file.seek(0, 2)
            file_size = file.tell()
            if offset > file_size:
                offset = 0
            if offset == 0:
                start = max(0, file_size - 12000)
                file.seek(start)
                if start:
                    file.readline()
            else:
                file.seek(offset)
            lines = file.readlines()
            next_offset = file.tell()
        return {"success": True, "logs": [line.rstrip("\r\n") for line in lines if line.strip()], "offset": next_offset}
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"로그 읽기 실패: {exc}") from exc
