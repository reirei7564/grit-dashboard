"""GRIT 관리 명령.

    python manage.py set-password [아이디]   관리자 계정 생성 또는 비밀번호 재설정 (기존 세션 모두 로그아웃)
    python manage.py list-users              계정 목록
    python manage.py logout-all              모든 로그인 세션 종료
"""
import getpass
import sys
from pathlib import Path

_venv_python = Path(__file__).resolve().parent / ".venv" / "Scripts" / "python.exe"
try:
    import dotenv  # noqa: F401
except ImportError:
    if _venv_python.is_file() and Path(sys.executable).resolve() != _venv_python.resolve():
        import subprocess
        sys.exit(subprocess.call([str(_venv_python), str(Path(__file__).resolve()), *sys.argv[1:]]))
    raise

from services import auth, db  # noqa: E402


def main(argv):
    db.init_db()
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    command = argv[0]
    if command == "set-password":
        username = argv[1] if len(argv) > 1 else (input("아이디 [admin]: ").strip() or "admin")
        first = getpass.getpass("새 비밀번호 (10자 이상, 입력 내용은 보이지 않음): ")
        second = getpass.getpass("비밀번호 확인: ")
        if first != second:
            print("두 비밀번호가 일치하지 않습니다.")
            return 1
        try:
            auth.set_password(username, first, create=True)
        except auth.AuthError as exc:
            print(f"실패: {exc}")
            return 1
        db.log_event("auth", "password_set_cli", None, actor=username)
        print(f"'{username}' 계정의 비밀번호를 설정했습니다. 기존 로그인 세션은 모두 종료되었습니다.")
        return 0
    if command == "list-users":
        users = auth.list_users()
        if not users:
            print("등록된 계정이 없습니다. 대시보드에 접속하면 최초 설정 화면이 나옵니다.")
        for user in users:
            print(f"{user['username']}  (created {user['created_at']}, password changed {user['password_changed_at']})")
        return 0
    if command == "logout-all":
        print(f"{auth.delete_all_sessions()}개의 세션을 종료했습니다.")
        return 0
    print(f"알 수 없는 명령: {command}\n{__doc__}")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
