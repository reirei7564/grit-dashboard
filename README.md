# GRIT

**개인 Minecraft(Paper) 서버를 위한 가벼운 웹 관리 대시보드**
*A lightweight, self-hosted web dashboard for a personal Paper Minecraft server — FastAPI + RCON + SQLite, no external services.*

[![tests](https://github.com/reirei7564/grit-dashboard/actions/workflows/tests.yml/badge.svg)](https://github.com/reirei7564/grit-dashboard/actions/workflows/tests.yml)
![Python](https://img.shields.io/badge/python-3.11%2B-blue)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

> **상태:** 공개 전 개발 단계입니다. 현재는 Windows + Paper 단일 서버 환경을 대상으로 합니다. 계획은 [로드맵](docs/ROADMAP.md)에 있습니다.

## 스크린샷

<!-- docs/screenshots/ 에 추가 예정 (개인 경로·IP·닉네임이 보이지 않게 테스트 데이터로 촬영)
  - dashboard-overview.png   : WORLD 개요
  - console.png              : 라이브 로그 + 콘솔
  - backups.png              : 백업 목록 / 복원
  - schedules.png            : 예약 작업
  - stats.png                : 성능 그래프
  - login.png                : 로그인 / 최초 설정
-->
*준비 중*

## 주요 기능

| 영역 | 내용 |
|---|---|
| 서버 상태 | 온라인 여부, 접속자, TPS/MSPT, CPU·메모리, 월드 정보 |
| 플레이어 | 접속자 목록, kick / whitelist / op |
| 콘솔 | 실시간 서버 로그, 허용 목록 기반 RCON 명령 실행 |
| 크래시 분석 | 첫 오류와 Caused by 추출, 원인 플러그인 후보, 흔한 오류 규칙 안내, 해결 기록, 민감정보 가리기, Discord 알림, (선택) AI 설명 |
| 서버 제어 | 시작 / 정상 종료 / 재시작, 인게임 경고 카운트다운 |
| 자동화 | 크래시 감지와 자동 재시작(정상 종료와 구분, 크래시 루프 방지), GRIT 실행 시 서버 자동 시작 |
| 예약 작업 | 매일 지정 시각(요일 선택) 또는 N분 간격으로 재시작 / 종료 / 시작 / 백업 / 공지 / 명령 |
| 백업 | 수동·자동·예약 백업, 실행 중 일관성 보장(save-off → flush → save-on), 압축 검증, 안전 백업 후 원클릭 복원, 실패 시 롤백 |
| 모니터링 | 1분 간격 성능 기록, 기간별 그래프, 가동률, 플레이어별 세션과 플레이 시간, 일별 활동 |
| 보안 | 로그인(scrypt), HttpOnly·SameSite 세션, CSRF 토큰, 로그인 실패 잠금, Host 헤더 검사, CSP, 감사 로그 |

## 요구 사항

- Windows 10/11 (서버 시작/종료 제어는 현재 Windows 전용)
- Python 3.11 이상
- Paper 서버 + `server.properties`에서 RCON 활성화 (`enable-rcon=true`, `rcon.password=...`)

## 빠른 시작

```powershell
git clone https://github.com/reirei7564/grit-dashboard.git
cd grit-dashboard
.\install.bat          # .venv 생성 + 패키지 설치 + .env 생성
notepad .env           # RCON_PASSWORD, SERVER_DIR 등 설정
.\run_dashboard.bat    # 실행
```

브라우저에서 <http://127.0.0.1:8000> 에 접속합니다. 처음 접속하면 **관리자 계정 생성** 화면이 나옵니다(서버 PC에서 접속할 때만 가능).

다른 실행 방법:
- `python main.py`: 어떤 Python으로 실행해도 프로젝트의 `.venv`로 자동 전환됩니다.
- VS Code: F5 → "GRIT Dashboard"

## 설정

모든 설정은 `.env`로 합니다. 항목과 기본값은 [`.env.example`](.env.example)에 설명돼 있습니다. 자주 바꾸는 항목은 다음과 같습니다.

| 변수 | 기본값 | 설명 |
|---|---|---|
| `RCON_PASSWORD` | (필수) | `server.properties`의 `rcon.password` |
| `SERVER_DIR` | `C:\MinecraftDev\server` | Paper 서버 폴더 |
| `BACKUP_DIR` | `C:\MinecraftDev\backups` | 백업 저장 위치 |
| `DASHBOARD_HOST` / `DASHBOARD_PORT` | `127.0.0.1` / `8000` | 대시보드 주소 |
| `ALLOWED_HOSTS` | (비어 있음) | 외부 접속 시 허용할 호스트 |

## 크래시 분석과 외부 전송

크래시가 감지되면 GRIT이 로그를 분석해 기록합니다. CRASHES 화면에서 직접 분석하거나 로그를 붙여 넣을 수도 있습니다.

- 기본 설정에서는 **아무것도 PC 밖으로 나가지 않습니다.**
- **Discord 알림:** `.env`의 `DISCORD_WEBHOOK_URL`을 설정하면 크래시와 자동 재시작 중단을 알립니다. 같은 오류는 10분에 한 번만 보냅니다.
- **AI 설명:** `AI_ANALYSIS_ENABLED=true`와 `ANTHROPIC_API_KEY`를 설정하고 ASK AI를 눌렀을 때만, 가린 발췌를 Anthropic API로 보냅니다. 요금이 발생하며, API 데이터 보관 정책이 적용됩니다.
- IP, 닉네임, UUID, 이메일, 비밀번호, 토큰, 사용자 폴더 경로를 가립니다. 패턴 기반이라 **완벽하지 않으므로** 공유하기 전에 결과를 확인하세요.

## 보안

- 기본 설정으로는 이 PC(`127.0.0.1`)에서만 접속할 수 있습니다.
- 외부에 공개하려면 강한 비밀번호, `ALLOWED_HOSTS` 설정, **HTTPS 리버스 프록시**가 필요합니다.
- 비밀번호를 잊었다면 `python manage.py set-password admin`으로 재설정합니다.
- 취약점 신고 방법은 [SECURITY.md](SECURITY.md)를 참고하세요.

## 문서

- [문제 해결](docs/troubleshooting.md)
- [로드맵](docs/ROADMAP.md)
- [변경 기록](CHANGELOG.md)
- [기여 안내](CONTRIBUTING.md)

## 개발

```powershell
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe -m pytest tests -q           # 실제 서버·월드·백업은 건드리지 않음
.venv\Scripts\python.exe tools\prepublish_check.py    # 커밋 전 비밀/개인 파일 점검
```

프로젝트 구조:

```
main.py            앱 진입점, 인증/보안 미들웨어
config.py          .env 설정 로딩
manage.py          계정 관리 CLI
routers/           HTTP API
services/          RCON, 서버 제어, 백업, 스케줄러, 모니터링, 인증, DB
static/            웹 UI (빌드 단계 없는 HTML/CSS/JS)
tests/             pytest
tools/             공개 전 점검 등 보조 스크립트
docs/              문서
```

## 라이선스

[MIT](LICENSE)
