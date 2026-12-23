"""설치된 플러그인 목록을 읽고 스택트레이스와 대조해 원인 후보를 찾는다."""
import re
import zipfile

from config import SERVER_DIR

_FIELD = re.compile(r"^(name|main|version):[ \t]*[\"']?([^\"'#\r\n]+)", re.M)
_METADATA = ("paper-plugin.yml", "plugin.yml")
_MAX_METADATA_BYTES = 64 * 1024


def installed_plugins():
    plugins = []
    try:
        jars = sorted((SERVER_DIR / "plugins").glob("*.jar"))
    except OSError:
        return plugins
    for jar in jars[:200]:
        info = {"name": jar.stem, "version": None, "main": None, "jar": jar.name}
        try:
            with zipfile.ZipFile(jar) as archive:
                entry = next((n for n in _METADATA if n in archive.namelist()), None)
                if entry:
                    with archive.open(entry) as file:
                        text = file.read(_MAX_METADATA_BYTES).decode("utf-8", errors="replace")
                    info.update({k: v.strip() for k, v in _FIELD.findall(text)})
        except (OSError, zipfile.BadZipFile, KeyError, RuntimeError):
            pass
        plugins.append(info)
    return plugins


def _package(main_class):
    """com.example.shop.ShopPlugin -> com.example.shop. 너무 짧은 패키지는 오탐이 많아 버린다."""
    parts = (main_class or "").split(".")[:-1]
    return ".".join(parts) if len(parts) >= 2 else None


def find_suspects(excerpt: str, plugins=None):
    plugins = installed_plugins() if plugins is None else plugins
    suspects = []
    for plugin in plugins:
        name = re.escape(plugin["name"])
        reasons, score = [], 0
        if re.search(rf"(?:enabling|disabling|loading) {name}\b|event \S+ to {name}\b|"
                     rf"task #?\d* ?for {name}\b|executing command \S+ in plugin {name}\b", excerpt, re.I):
            reasons.append("오류 메시지에서 직접 지목")
            score += 5
        if plugin["jar"] in excerpt:
            reasons.append("스택트레이스에 jar 파일이 있음")
            score += 4
        package = _package(plugin.get("main"))
        if package and re.search(rf"\bat (?:[\w.-]+//)?{re.escape(package)}\.", excerpt):
            reasons.append("스택트레이스에 플러그인 코드가 있음")
            score += 4
        if re.search(rf"\[{name}\]", excerpt, re.I):
            reasons.append("오류 로그의 플러그인 태그")
            score += 2
        if score:
            suspects.append({"name": plugin["name"], "version": plugin["version"], "jar": plugin["jar"],
                             "score": score, "reasons": reasons})
    return sorted(suspects, key=lambda s: (-s["score"], s["name"]))[:5]
