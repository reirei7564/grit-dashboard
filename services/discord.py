"""Discord 웹훅 알림. 주소는 .env에서만 읽고 화면이나 로그에 노출하지 않는다."""
import json
import re
import threading
import time
import urllib.error
import urllib.request

from config import DISCORD_WEBHOOK_URL
from services import db
from services.masking import mask

# 디스코드 주소만 허용한다 (설정 실수로 다른 곳에 로그가 전송되는 것 방지).
_WEBHOOK = re.compile(r"https://(?:(?:ptb|canary)\.)?discord(?:app)?\.com/api/webhooks/\d+/[\w-]+")
COOLDOWN_SECONDS = 600
_lock = threading.Lock()
_last_sent = {}


class DiscordError(Exception):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def is_configured() -> bool:
    return bool(_WEBHOOK.fullmatch(DISCORD_WEBHOOK_URL))


def send(message: str):
    if not is_configured():
        raise DiscordError(".env의 DISCORD_WEBHOOK_URL이 없거나 디스코드 웹훅 주소가 아닙니다.")
    body = json.dumps({
        "content": mask(message)[:1900],
        "allowed_mentions": {"parse": []},  # 로그 안의 @everyone 등이 실제 호출이 되지 않게 한다.
    }).encode("utf-8")
    request = urllib.request.Request(DISCORD_WEBHOOK_URL, data=body, method="POST",
                                     headers={"Content-Type": "application/json", "User-Agent": "GRIT"})
    try:
        with _opener.open(request, timeout=8):
            pass
    except urllib.error.HTTPError as exc:
        raise DiscordError(f"디스코드 전송 실패 (HTTP {exc.code})") from None
    except (urllib.error.URLError, OSError):
        raise DiscordError("디스코드에 연결할 수 없습니다.") from None


def notify(key: str, message: str):
    """알림을 보낸다. 같은 key는 10분에 한 번만. 실패해도 호출한 쪽은 멈추지 않는다."""
    if not is_configured():
        return False
    now = time.monotonic()
    with _lock:
        if key in _last_sent and now - _last_sent[key] < COOLDOWN_SECONDS:
            return False
        _last_sent[key] = now
    try:
        send(message)
    except DiscordError as exc:
        db.log_event("crash", "discord_failed", str(exc))
        return False
    return True
