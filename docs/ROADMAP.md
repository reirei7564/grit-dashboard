# GRIT 로드맵 — 공개 수준까지

GRIT의 강점: 백업 일관성(save-off/flush/save-on 검증), 복원 롤백, 크래시와 정상 종료 구분, 크래시 루프 방지, 감사 로그, 외부 서비스 의존 없음.

---

## P0 — 공개 전 필수 (v0.1.0)

공개해도 안전하고, 처음 보는 사람이 설치해서 쓸 수 있는 최소 수준.

- [x] 비밀/개인 파일 차단: `.gitignore`, `.gitattributes`, `.env.example` 정비
- [x] 공개 전 점검 도구 `tools/prepublish_check.py`와 테스트, CI에서도 실행
- [x] README 구조, `SECURITY.md`, `CHANGELOG.md`, `CONTRIBUTING.md`, `docs/troubleshooting.md`
- [x] GitHub Actions 테스트 워크플로 (Windows, Python 3.11~3.13)
- [x] 라이선스: MIT
- [ ] 개인 환경 기본값 제거: `config.py`의 `C:\MinecraftDev\...` 기본 경로를 대체
  - 프로젝트 기준 상대 경로 + 필수 설정 누락 시 친절한 오류, 또는 첫 실행 설정 마법사
  - 기존 사용자 호환: 지금 `.env`에 `SERVER_DIR`, `BACKUP_DIR`을 명시한 뒤 변경
- [ ] **설정 진단 화면**: RCON 연결, 서버 폴더, `start.bat`, 백업 폴더 쓰기 권한, `server.properties` RCON 설정을 한 번에 점검
- [ ] 스크린샷 (테스트 데이터로 촬영, 개인 경로·닉네임·IP 제거), README에 반영
- [ ] 영문 README (`README.en.md`) 또는 이중 언어 README
- [ ] 의존성 버전 고정 (`requirements.lock` 또는 pip-tools), Dependabot 설정
- [ ] 버전 단일 출처 (`grit/__init__.py` 또는 `pyproject.toml`)와 첫 태그 `v0.1.0`
- [x] 린트: ruff (CI 포함)
- [ ] DB 스키마 버전 관리 (`schema_version` 테이블), 지금의 임시 `ALTER` 방식 대체

## P1 — 핵심 경쟁력 (v0.2 ~ v0.3)

### 보안·계정 (v0.2)
- [ ] 2단계 인증(TOTP): 표준 라이브러리만으로 구현 가능, 복구 코드, 설정·해제에 비밀번호 재확인
- [ ] 역할 기반 계정: `owner` / `admin` / `operator`(시작·재시작·콘솔) / `viewer`(조회만)
  - API마다 권한 검사, 사용자 관리 UI, 감사 로그에 역할 기록
- [ ] 세션 관리 UI에서 개별 세션 종료

### 콘솔·UI (v0.2)
- [ ] 라이브 콘솔: SSE 또는 WebSocket 스트리밍(폴링 대체), 명령 히스토리(↑/↓, 서버에 저장), 자동완성, 로그 검색·필터, 지난 로그(`logs/*.log.gz`) 보기
- [ ] 라이트/다크 테마 (CSS 변수 기반, `prefers-color-scheme` + 토글)
- [ ] 모바일 레이아웃 정리 (탭 내비게이션, 표를 카드형으로), 접근성(키보드, 대비)
- [ ] 브라우저 `alert`/`confirm`을 토스트·모달로 교체
- [ ] 프런트엔드 모듈화 (`app.js` 600줄 → ES 모듈, 빌드 단계 없이 유지)

### 배포·백업 (v0.3)
- [ ] 크로스 플랫폼 서버 런처: `start.bat` 의존 제거, Java 직접 실행(메모리·JVM 옵션 설정), Linux 지원
- [ ] Docker 이미지와 `docker-compose.yml` (GRIT + Paper), 볼륨·RCON 네트워크 설정 안내
- [ ] Linux CI 추가
- [ ] 증분 백업: 파일 해시 매니페스트 + 내용 기반 저장소(중복 제거), 복원 지점 목록
- [ ] 보관 정책 고도화 (일/주/월 GFS), 백업 진행률 표시, 다른 디스크/외부 위치 옵션
- [ ] 백그라운드 작업을 진행률을 가진 작업 큐로 정리

## P2 — 기능 확장 (v0.4 ~ v1.0)

- [ ] 파일 관리자: 서버 폴더 안으로 한정(경로 탈출 방지, 심볼릭 링크 차단), 업로드 크기 제한, 텍스트 편집, 실행 중 위험 파일 경고
- [ ] `server.properties` 폼 편집기 (검증 + 재시작 필요 안내)
- [ ] Modrinth 플러그인·모드: 검색, 서버 버전과 로더 호환성 필터, SHA-512 검증 후 설치, 업데이트 확인, 설치 기록과 되돌리기
- [ ] 여러 서버 종류(Paper / Purpur / Fabric / Vanilla / Velocity)와 다중 인스턴스
  - DB에 인스턴스 모델 도입, 모든 API에 인스턴스 범위 적용 (**가장 큰 구조 변경이라 다른 P2보다 먼저 설계**)
  - 서버 jar 다운로드와 버전 선택
- [ ] 알림: Discord 웹훅 (크래시, 백업 실패, 자동 재시작 중단, 플레이어 접속)
- [ ] 다국어 (ko / en)

## P3 — 다듬기

- [ ] 자동화용 API 토큰 (권한 범위 지정)
- [ ] Prometheus `/metrics`
- [ ] PWA (홈 화면 추가)
- [ ] 플레이어 상세 (UUID, 접속 기록 검색)

---

## 권장 순서

1. **v0.1.0**: P0을 마치고 저장소 공개
2. **v0.2.0**: 2FA, 역할, 라이브 콘솔, 테마·모바일
3. **v0.3.0**: 크로스 플랫폼 런처, Docker, 증분 백업
4. **v0.4.0**: 파일 관리자, Modrinth
5. **v1.0.0**: 다중 인스턴스와 여러 서버 종류, 문서 완성

다중 인스턴스는 거의 모든 API와 DB에 영향을 주므로, v0.3 시점에 설계 문서를 먼저 써 두면 나중에 다시 만드는 비용을 줄일 수 있습니다.
