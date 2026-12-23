# 문제 해결

## 재부팅 후 대시보드가 실행되지 않음 (`ModuleNotFoundError: No module named 'fastapi'`)

원인: 터미널이나 VS Code가 프로젝트의 `.venv`가 아닌 **시스템 Python**을 쓰고 있습니다.

- `run_dashboard.bat`으로 실행하거나 `python main.py`로 실행하세요. `main.py`가 자동으로 `.venv`의 Python으로 다시 실행합니다.
- VS Code에서 Ctrl+Shift+P → **Python: Select Interpreter** → `.venv`를 선택하세요.
- `python -m uvicorn main:app`은 uvicorn이 설치된 Python에서만 동작합니다.

## `RCON 인증 실패`

`.env`의 `RCON_PASSWORD`와 `server.properties`의 `rcon.password`가 같은지 확인하세요. `server.properties`를 고친 뒤에는 서버를 재시작해야 합니다.

## `RCON 연결 또는 명령 실행 실패`

- 서버가 완전히 켜졌는지 확인하세요. 로그에 `RCON running on ...`이 나와야 합니다.
- `enable-rcon=true`인지, `RCON_PORT`가 `rcon.port`와 같은지 확인하세요.

## 포트 8000을 다른 프로그램이 사용 중

`.env`에서 `DASHBOARD_PORT`를 다른 값으로 바꾸세요. GRIT이 이미 실행 중이면 `python main.py`가 그 사실을 알려 줍니다.

## 복원 버튼이 비활성화됨

서버가 실행 중이면 복원할 수 없습니다. CONTROL에서 서버를 종료한 뒤 다시 시도하세요. 복원 직전 현재 월드는 `safety` 백업으로 자동 저장됩니다.

## 비밀번호를 잊음

서버 PC에서 다음 명령을 실행하세요. 기존 로그인 세션은 모두 종료됩니다.

```powershell
python manage.py set-password admin
```

## 자동 재시작이 동작하지 않음

- CONTROL에서 **AUTO RESTART**가 켜져 있는지 확인하세요.
- 게임 안의 `/stop`처럼 정상 종료한 경우는 사용자의 의도로 보고 다시 켜지 않습니다.
- 짧은 시간에 크래시가 반복되면(기본 10분에 3회) 자동 재시작을 멈춥니다. EVENTS에서 원인을 확인하세요.
