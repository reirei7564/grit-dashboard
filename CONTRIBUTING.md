# 기여 안내

관심 가져 주셔서 감사합니다. 버그 제보, 기능 제안, 풀 리퀘스트를 모두 환영합니다.

## 개발 환경

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
copy .env.example .env
```

## 풀 리퀘스트 전 확인할 것

1. 테스트 통과: `.venv\Scripts\python.exe -m pytest tests -q`
2. 비밀/개인 파일 점검: `.venv\Scripts\python.exe tools\prepublish_check.py`
3. 새 설정을 추가했다면 `.env.example`에도 설명과 함께 추가 (테스트가 확인합니다)
4. 사용자에게 보이는 변경은 `CHANGELOG.md`의 `[Unreleased]`에 기록

## 원칙

- **실제 서버·월드·백업을 건드리는 테스트 금지.** 테스트는 `tests/conftest.py`의 임시 경로를 사용합니다.
- 서버 프로세스를 강제 종료하는 기능은 추가하지 않습니다. 종료는 RCON `stop`으로 합니다.
- 상태를 바꾸는 API는 인증과 CSRF 검사를 거치고 감사 로그에 남아야 합니다.
- 콘솔 명령은 허용 목록(`services/commands.py`)을 통과해야 합니다.

## 취약점

보안 문제는 공개 이슈 대신 [SECURITY.md](SECURITY.md)의 방법으로 신고해 주세요.
