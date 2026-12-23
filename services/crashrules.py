"""AI 없이 바로 안내할 수 있는 흔한 오류 규칙. 위에 있을수록 우선한다."""
import re


def _java_version(match):
    needed = int(float(match.group(1))) - 44
    return f"플러그인이나 서버 jar가 Java {needed} 이상용입니다. Java {needed} 이상을 설치하고 PATH를 확인해 주세요."


RULES = [
    ("port-in-use", "포트를 이미 다른 프로그램이 사용 중입니다",
     r"FAILED TO BIND TO PORT|Address already in use|BindException",
     "이미 켜져 있는 서버(java.exe)를 종료하거나, server.properties의 server-port / rcon.port를 바꿔 주세요."),
    ("java-version", "Java 버전이 맞지 않습니다", r"class file version (\d{2}(?:\.\d)?)", _java_version),
    ("java-version", "Java 버전이 맞지 않습니다",
     r"UnsupportedClassVersionError|requires running the server with Java|Unsupported Java detected",
     "서버 버전이 요구하는 Java를 설치해 주세요. 터미널에서 java -version 으로 현재 버전을 확인할 수 있습니다."),
    ("out-of-memory", "메모리가 부족합니다", r"OutOfMemoryError|Could not reserve enough space|insufficient memory",
     "start.bat의 -Xmx 값을 PC 여유 메모리 안에서 늘리거나, 시야 거리(view-distance)와 플러그인을 줄여 주세요."),
    ("eula", "EULA에 동의하지 않았습니다", r"agree to the EULA",
     "서버 폴더의 eula.txt를 읽고 동의하면 eula=true로 바꿔 주세요."),
    ("world-locked", "월드가 다른 서버에서 사용 중입니다",
     r"session\.lock|DirectoryLock\$LockException|already locked \(possibly by other Minecraft instance"
     r"|another process has locked a portion|파일의 한 부분을 잠갔",
     "같은 폴더의 서버가 이미 실행 중인지 확인하고 종료해 주세요."),
    ("corrupt-jar", "jar 파일을 열 수 없습니다",
     r"Invalid or corrupt jarfile|Unable to access jarfile|zip END header not found|ZipException",
     "해당 jar를 다시 내려받아 교체해 주세요. start.bat의 파일 이름도 확인해 주세요."),
    ("missing-dependency", "플러그인에 필요한 다른 플러그인이 없습니다",
     r"UnknownDependencyException|Unknown/missing dependency|Missing Dependency",
     "오류에 적힌 의존 플러그인을 설치하거나, 해당 플러그인을 제거해 주세요."),
    ("api-version", "플러그인이 이 서버 버전을 지원하지 않습니다", r"Unsupported API version",
     "서버 버전에 맞는 플러그인 버전으로 바꿔 주세요."),
    ("disk-full", "디스크 공간이 부족합니다", r"No space left on device|not enough space on the disk|디스크 공간이 부족",
     "디스크 공간을 확보해 주세요. 오래된 백업과 로그부터 확인하는 것이 좋습니다."),
    ("watchdog", "서버가 멈춰 워치독이 감지했습니다", r"has stopped responding|A single server tick took",
     "스택트레이스에 나온 플러그인이 메인 스레드를 오래 붙잡고 있는지 확인해 주세요. /spark 프로파일러가 도움이 됩니다."),
    ("plugin-incompatible", "플러그인과 서버(또는 다른 플러그인)의 버전이 맞지 않습니다",
     r"NoSuchMethodError|NoSuchFieldError|NoClassDefFoundError|AbstractMethodError",
     "원인 후보 플러그인을 최신 버전으로 업데이트해 주세요."),
]
_COMPILED = [(rule_id, title, re.compile(pattern, re.I), advice) for rule_id, title, pattern, advice in RULES]


def match_rule(text: str):
    for rule_id, title, pattern, advice in _COMPILED:
        found = pattern.search(text)
        if found:
            return {"id": rule_id, "title": title, "advice": advice(found) if callable(advice) else advice}
    return None


def is_rule_line(line: str) -> bool:
    return any(pattern.search(line) for _, _, pattern, _ in _COMPILED)
