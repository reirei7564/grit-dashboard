"""로그를 저장하거나 밖으로 보내기 전에 민감정보를 가린다.

패턴 기반이라 완벽하지 않다. 화면에서 가린 결과를 확인할 수 있게 하고,
외부로 나가는 텍스트는 반드시 mask()를 거친다.
"""
import ipaddress
import json
import re

from config import RCON_PASSWORD, SERVER_DIR

_NAME = r"[A-Za-z0-9_]{3,16}"
# 로그 문장에서 닉네임이 나오는 위치
_NAME_CONTEXTS = [re.compile(p) for p in (
    rf"UUID of player ({_NAME}) is",
    rf"\b({_NAME}) (?:joined|left) the game",
    rf"\b({_NAME})\[/[^\]]*\] logged in",
    rf"\b({_NAME}) lost connection",
    rf"\b({_NAME}) issued server command",
    rf"\]: <({_NAME})>",
    rf"Disconnecting ({_NAME})\b",
    rf"name=({_NAME})[,\]}}]",
    rf"\bPlayer\['({_NAME})'",
    rf"\b(?:CraftPlayer|ServerPlayer)\{{name=({_NAME})",
)]
_NOT_NAMES = {"server", "console", "player", "unknown", "null", "true", "false"}

_SUBSTITUTIONS = [
    (re.compile(r"https://(?:\w+\.)?discord(?:app)?\.com/api/webhooks/\S+", re.I), "<webhook>"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{16,}|\bgh[pousr]_[A-Za-z0-9]{20,}|\bgithub_pat_\w{20,}|\bAKIA[0-9A-Z]{16}\b"),
     "<token>"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]+"), "<token>"),
    # jdbc:mysql://user:pass@host 같은 접속 문자열
    (re.compile(r"(\b[a-z][a-z0-9+.-]{1,20}://)[^\s/:@]{1,100}:[^\s/@]{1,100}@", re.I), r"\1<user>:<password>@"),
    (re.compile(r"((?:password|passwd|pwd|secret|token|api[-_.]?key|authorization)[\w.-]{0,20}[\"']?\s*[:=]\s*)"
                r"(?:Bearer\s+|Basic\s+)?(\"[^\"\n]*\"|'[^'\n]*'|[^\s,;&)\]}]+)", re.I), r"\1<secret>"),
    (re.compile(r"(using password:?\s*)\S+", re.I), r"\1<secret>"),
    (re.compile(r"[\w.+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63})+"), "<email>"),
    (re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I), "<uuid>"),
    # C:\Users\이름, /home/이름
    (re.compile(r"([A-Za-z]:[\\/]+Users[\\/]+)[^\\/\r\n:*?\"<>|]+"), r"\1<user>"),
    (re.compile(r"(/(?:home|Users)/)[^/\s:]+"), r"\1<user>"),
]
_IPV4 = re.compile(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])")
_IPV6 = re.compile(r"(?<![\w:.])(?=[0-9a-fA-F]*:[0-9a-fA-F]*:)[0-9a-fA-F:]{3,45}(?:%\w+)?(?![\w:])")


def _known_names():
    """서버 폴더의 플레이어 목록 파일과 접속 기록에서 닉네임을 모은다."""
    names = set()
    for filename in ("usercache.json", "ops.json", "whitelist.json", "banned-players.json"):
        try:
            for entry in json.loads((SERVER_DIR / filename).read_text(encoding="utf-8")):
                names.add(str(entry.get("name", "")))
        except (OSError, ValueError, AttributeError, TypeError):
            continue
    try:
        from services import db
        with db.connect() as conn:
            names.update(r[0] for r in conn.execute("SELECT DISTINCT player_name FROM player_sessions"))
    except Exception:
        pass
    return {n for n in names if re.fullmatch(_NAME, n)}


def _mask_ip(match):
    text = match.group(0)
    try:
        address = ipaddress.ip_address(text.split("%")[0])
    except ValueError:
        return text
    # 루프백과 0.0.0.0은 개인정보가 아니고 원인 파악에 필요하다.
    if address.is_loopback or address.is_unspecified:
        return text
    return "<ip>"


def mask(text: str, context: str = "") -> str:
    """context: 발췌하기 전 원문. 발췌에서 빠진 줄에만 닉네임 단서가 있을 수 있다."""
    if not text:
        return ""
    if RCON_PASSWORD and len(RCON_PASSWORD) >= 4:
        text = text.replace(RCON_PASSWORD, "<secret>")

    names = _known_names()
    for pattern in _NAME_CONTEXTS:
        names.update(pattern.findall(text))
        names.update(pattern.findall(context))
    names = sorted((n for n in names if n.lower() not in _NOT_NAMES), key=len, reverse=True)

    for pattern, replacement in _SUBSTITUTIONS:
        text = pattern.sub(replacement, text)
    text = _IPV4.sub(_mask_ip, text)
    text = _IPV6.sub(_mask_ip, text)

    for index, name in enumerate(names, 1):
        text = re.sub(rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])", f"<player{index}>", text,
                      flags=re.IGNORECASE)
    return text
