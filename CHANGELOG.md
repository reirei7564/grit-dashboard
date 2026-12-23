# Changelog

이 프로젝트의 주요 변경 사항을 기록합니다.
형식은 [Keep a Changelog](https://keepachangelog.com/ko/1.1.0/)를, 버전은 [Semantic Versioning](https://semver.org/lang/ko/)을 따릅니다.

## [Unreleased]

### Added
- 크래시 분석기: 핵심 로그 추출, 원인 플러그인 후보, 흔한 오류 규칙, 해결 기록, 민감정보 가리기
- Discord 웹훅 알림, 선택 기능인 AI 설명 (기본 꺼짐)
- 로그인 인증: 최초 관리자 설정(로컬에서만 가능), scrypt 비밀번호 해시, 세션 쿠키, CSRF 토큰, 로그인 실패 잠금, 비밀번호 변경, 전체 로그아웃, `manage.py` 계정 관리 CLI
- 보안 헤더(CSP 등), Host 헤더 검사, 감사 로그(EVENTS)
- 예약 작업: 매일, 요일 선택, N분 간격으로 재시작 / 종료 / 시작 / 백업 / 공지 / 명령
- 크래시 감지와 자동 재시작(정상 종료와 구분, 크래시 루프 방지), GRIT 실행 시 서버 자동 시작, 설정 영구 저장
- 종료·재시작 전 인게임 경고 카운트다운, 서버 작업 동시 실행 방지
- 백업 종류(manual / auto / scheduled / safety)와 종류별 보관 정책, 자동 백업 주기 설정 UI
- 성능 기록 확장(플레이어 수, 서버 상태), 기간 선택, 요약(가동률 등), 일별 활동, 플레이어별 세션
- 공개 전 비밀/개인 파일 점검 도구 `tools/prepublish_check.py`
- pytest 테스트 모음, ruff 린트, GitHub Actions 워크플로
- MIT 라이선스

### Changed
- RCON 클라이언트를 직접 구현해 타임아웃을 적용하고 연결을 재사용 (서버 로그 도배 해소)
- 백업을 임시 파일에 쓴 뒤 검증하고 이름을 바꾸도록 변경, `session.lock` 제외
- 복원 실패 시 기존 월드로 롤백
- 프런트엔드 스크립트를 외부 파일로 분리 (CSP 적용)

### Fixed
- 재부팅 후 시스템 Python으로 실행되면 대시보드가 시작되지 않던 문제 (`main.py` 실행부와 `.venv` 자동 전환)
- 백업 후 `save-on`이 실패해 자동 저장이 꺼진 채 남을 수 있던 문제
- Paper 프로세스 CPU 사용률이 항상 0%로 표시되던 문제
- 서버 버전이 "Checking version..."으로만 표시되던 문제
- 대시보드가 꺼져 있던 시간이 플레이 시간에 포함되던 문제
- 서버 종료 후 `start.bat`의 `pause` 콘솔 창이 남던 문제
