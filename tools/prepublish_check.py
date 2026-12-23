"""공개(커밋/푸시) 전 안전 점검.

    python tools/prepublish_check.py

검사 항목
  1. 커밋 대상 파일(.gitignore 적용 후) 중 금지된 파일(.env, DB, 백업, 로그, 가상환경, jar 등)이 있는지
  2. .env의 비밀 값(PASSWORD/SECRET/TOKEN/KEY가 이름에 들어간 항목)이 커밋 대상 파일 안에 그대로 들어 있는지
  3. 개인 키 블록 / 흔한 토큰 형식이 들어 있는지
  4. 너무 큰 파일(기본 5MB 초과)이 있는지

비밀 값 자체는 절대 출력하지 않고 파일 이름만 보고한다.
저장소가 아직 git init 되지 않았어도 임시 git 디렉터리로 .gitignore를 적용해 검사한다.
문제가 있으면 종료 코드 1.
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAX_BYTES = 5 * 1024 * 1024

FORBIDDEN = [
    (re.compile(r"(^|/)\.env$"), ".env (비밀 값)"),
    (re.compile(r"(^|/)\.env\.(?!example$)[^/]+$"), ".env.* (비밀 값)"),
    (re.compile(r"\.(db|sqlite3?|db-wal|db-shm|db-journal)$"), "데이터베이스"),
    (re.compile(r"\.(zip|partial|7z|tar|tar\.gz)$"), "압축/백업 파일"),
    (re.compile(r"(^|/)\.?venv[^/]*/"), "가상환경"),
    (re.compile(r"(^|/)__pycache__/|\.pyc$"), "Python 캐시"),
    (re.compile(r"\.log(\.gz)?$|(^|/)logs/"), "로그"),
    (re.compile(r"\.jar$"), "서버 jar"),
    (re.compile(r"(^|/)(world|world_nether|world_the_end)/"), "월드 데이터"),
    (re.compile(r"\.(pem|key|p12|pfx)$"), "인증서/키"),
]
TOKEN_PATTERNS = [
    (re.compile(r"-----BEGIN (RSA |EC |OPENSSH |)PRIVATE KEY-----"), "개인 키"),
    (re.compile(r"ghp_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{40,}"), "GitHub 토큰"),
    (re.compile(r"sk-ant-[A-Za-z0-9_-]{20,}"), "Anthropic API 키"),
    (re.compile(r"AKIA[0-9A-Z]{16}"), "AWS 액세스 키"),
    (re.compile(r"https://discord(app)?\.com/api/webhooks/\d+/[\w-]+"), "Discord 웹훅"),
]
SECRET_KEY_HINT = re.compile(r"PASSWORD|SECRET|TOKEN|KEY|WEBHOOK", re.IGNORECASE)
PLACEHOLDER = re.compile(r"^(|PUT_.*|CHANGE_?ME.*|your[_-].*|example.*|<.*>)$", re.IGNORECASE)


def candidate_files():
    """git이 커밋 대상으로 볼 파일 목록 (.gitignore 적용)."""
    git = shutil.which("git")
    if not git:
        sys.exit("git이 필요합니다. https://git-scm.com 에서 설치해 주세요.")
    args = ["ls-files", "--cached", "--others", "--exclude-standard", "-z"]
    if (ROOT / ".git").exists():
        out = subprocess.run([git, *args], cwd=ROOT, capture_output=True, check=True).stdout
    else:
        with tempfile.TemporaryDirectory(prefix="grit-check-") as tmp:
            env = {**os.environ, "GIT_DIR": str(Path(tmp) / "git"), "GIT_WORK_TREE": str(ROOT)}
            subprocess.run([git, "init", "-q"], env=env, capture_output=True, check=True)
            out = subprocess.run([git, *args], cwd=ROOT, env=env, capture_output=True, check=True).stdout
    return sorted(p for p in out.decode("utf-8", "replace").split("\0") if p)


def env_secrets():
    env_file = ROOT / ".env"
    secrets = []
    if not env_file.is_file():
        return secrets
    for line in env_file.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip().strip('"').strip("'")
        if SECRET_KEY_HINT.search(key) and not PLACEHOLDER.match(value) and len(value) >= 4:
            secrets.append((key.strip(), value))
    return secrets


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    files = candidate_files()
    secrets = env_secrets()
    problems = []

    for rel in files:
        for pattern, label in FORBIDDEN:
            if pattern.search(rel):
                problems.append(f"[금지 파일] {rel} — {label}")
                break

    for rel in files:
        path = ROOT / rel
        if not path.is_file():
            continue
        size = path.stat().st_size
        if size > MAX_BYTES:
            problems.append(f"[큰 파일] {rel} — {size / 1024 / 1024:.1f} MB")
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for key, value in secrets:
            if value in text:
                problems.append(f"[비밀 값 노출] {rel} — .env의 {key} 값이 들어 있음")
        for pattern, label in TOKEN_PATTERNS:
            if pattern.search(text):
                problems.append(f"[토큰 의심] {rel} — {label} 형식")

    license_file = ROOT / "LICENSE"
    if license_file.is_file() and "COPYRIGHT_HOLDER" in license_file.read_text(encoding="utf-8"):
        problems.append("[미완성] LICENSE — 저작권자 이름(COPYRIGHT_HOLDER)을 채워 주세요")

    print(f"커밋 대상 파일 {len(files)}개 검사, .env 비밀 항목 {len(secrets)}개 대조")
    if problems:
        print("\n문제 발견:")
        for item in problems:
            print("  " + item)
        print("\n.gitignore를 고치거나 파일에서 값을 제거한 뒤 다시 실행해 주세요.")
        return 1
    print("문제 없음: 비밀/개인 파일이 커밋 대상에 포함되지 않았습니다.")
    if "-v" in sys.argv:
        print("\n".join("  " + f for f in files))
    return 0


if __name__ == "__main__":
    sys.exit(main())
