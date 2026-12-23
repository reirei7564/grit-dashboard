"""콘솔/예약 작업에서 실행할 수 있는 RCON 명령 검증 (공용)."""

ALLOWED_COMMANDS = {
    "list", "say", "time", "weather", "difficulty", "gamemode", "gamerule",
    "tp", "effect", "clear", "kick", "ban", "pardon", "whitelist", "seed",
    "tps", "mspt", "version", "plugins", "help", "spawnpoint", "setworldspawn",
    "save-all", "tellraw", "title", "give", "xp", "experience", "banlist", "ban-ip", "pardon-ip",
}


class CommandNotAllowed(ValueError):
    pass


def clean_command(value: str) -> str:
    value = (value or "").strip()
    if value.startswith("/"):
        value = value[1:].strip()
    if not value or len(value) > 300 or any(char in value for char in ("\n", "\r", ";", "\\", "\x00")):
        raise ValueError("잘못된 명령어 형식입니다.")
    return value


def validate_command(value: str) -> str:
    value = clean_command(value)
    root = value.split()[0].lower()
    if root not in ALLOWED_COMMANDS:
        raise CommandNotAllowed("허용되지 않은 명령어입니다.")
    return value
