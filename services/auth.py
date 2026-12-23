"""대시보드 로그인 인증.

- 비밀번호: scrypt(표준 라이브러리) + 사용자별 무작위 salt
- 세션: 무작위 토큰을 HttpOnly 쿠키로 주고, DB에는 SHA-256 해시만 저장 (DB가 유출돼도 세션 탈취 불가)
- CSRF: 세션마다 별도 토큰, 상태를 바꾸는 요청은 X-CSRF-Token 헤더 필요
- 무차별 대입 방지: IP/계정별 실패 횟수 제한
"""
import base64
import collections
import hashlib
import hmac
import ipaddress
import re
import secrets
import threading
import time
from datetime import timedelta

from config import LOGIN_LOCK_MINUTES, LOGIN_MAX_FAILURES, SESSION_HOURS
from services import db

COOKIE_NAME = "grit_session"
CSRF_HEADER = "X-CSRF-Token"
_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2 ** 14, 8, 1
_USERNAME_RE = re.compile(r"[A-Za-z0-9_.-]{3,32}")

_fail_lock = threading.Lock()
_failures = collections.defaultdict(collections.deque)  # key -> 실패 시각들
_last_touch = {}


class AuthError(Exception):
    pass


class LoginLocked(AuthError):
    def __init__(self, retry_after):
        super().__init__(f"로그인 시도가 너무 많습니다. {retry_after}초 후 다시 시도해 주세요.")
        self.retry_after = retry_after


def _b64(data):
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _unb64(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=32)
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        actual = hashlib.scrypt(password.encode("utf-8"), salt=_unb64(salt), n=int(n), r=int(r), p=int(p),
                                dklen=len(_unb64(digest)))
        return hmac.compare_digest(actual, _unb64(digest))
    except (ValueError, TypeError):
        return False


_DUMMY_HASH = None


def _dummy_hash():
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_password(secrets.token_urlsafe(16))
    return _DUMMY_HASH


def validate_username(username: str) -> str:
    username = (username or "").strip()
    if not _USERNAME_RE.fullmatch(username):
        raise AuthError("아이디는 3~32자의 영문, 숫자, _ . - 만 사용할 수 있습니다.")
    return username


def validate_password_strength(password: str, username: str = ""):
    if not isinstance(password, str) or len(password) < 10:
        raise AuthError("비밀번호는 10자 이상이어야 합니다.")
    if len(password) > 128:
        raise AuthError("비밀번호는 128자 이하여야 합니다.")
    if len(set(password)) < 4:
        raise AuthError("비밀번호가 너무 단순합니다. 서로 다른 문자를 더 섞어 주세요.")
    if username and username.lower() in password.lower():
        raise AuthError("비밀번호에 아이디를 포함할 수 없습니다.")


def is_loopback(ip: str) -> bool:
    try:
        return ipaddress.ip_address((ip or "").split("%")[0]).is_loopback
    except ValueError:
        return False


# Users

def has_users() -> bool:
    with db.connect() as conn:
        return conn.execute("SELECT 1 FROM users LIMIT 1").fetchone() is not None


def list_users():
    with db.connect() as conn:
        return [dict(r) for r in conn.execute("SELECT username, created_at, password_changed_at FROM users")]


def create_initial_user(username: str, password: str):
    username = validate_username(username)
    validate_password_strength(password, username)
    now = db.utcnow_text()
    with db.connect() as conn:
        # BEGIN IMMEDIATE로 두 요청이 동시에 최초 계정을 만드는 것을 막는다.
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            raise AuthError("이미 관리자 계정이 설정되어 있습니다.")
        conn.execute("INSERT INTO users(username,password_hash,created_at,password_changed_at) VALUES(?,?,?,?)",
                     (username, hash_password(password), now, now))
    return username


def set_password(username: str, password: str, create=False):
    """비밀번호 변경 (manage.py에서는 create=True로 계정 생성도 가능). 기존 세션은 모두 로그아웃된다."""
    username = validate_username(username)
    validate_password_strength(password, username)
    now = db.utcnow_text()
    with db.connect() as conn:
        exists = conn.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone()
        if not exists and not create:
            raise AuthError("존재하지 않는 계정입니다.")
        if exists:
            conn.execute("UPDATE users SET password_hash=?, password_changed_at=? WHERE username=?",
                         (hash_password(password), now, username))
        else:
            conn.execute("INSERT INTO users(username,password_hash,created_at,password_changed_at) VALUES(?,?,?,?)",
                         (username, hash_password(password), now, now))
        conn.execute("DELETE FROM auth_sessions WHERE username=?", (username,))
    return username


# Rate limiting

def _prune(queue, now):
    window = LOGIN_LOCK_MINUTES * 60
    while queue and now - queue[0] > window:
        queue.popleft()


def _prune_all(now):
    # 없는 아이디로 계속 시도해도 메모리가 늘지 않도록 만료된 키를 지운다.
    for key in [k for k, q in _failures.items() if not q or now - q[-1] > LOGIN_LOCK_MINUTES * 60]:
        del _failures[key]


def check_login_allowed(ip, username):
    now = time.time()
    with _fail_lock:
        for key in (f"ip:{ip}", f"user:{(username or '').lower()}"):
            queue = _failures[key]
            _prune(queue, now)
            if len(queue) >= LOGIN_MAX_FAILURES:
                raise LoginLocked(int(LOGIN_LOCK_MINUTES * 60 - (now - queue[0])) + 1)


def _record_failure(ip, username):
    now = time.time()
    with _fail_lock:
        if len(_failures) > 1000:
            _prune_all(now)
        for key in (f"ip:{ip}", f"user:{(username or '').lower()}"):
            _failures[key].append(now)


def _clear_failures(ip, username):
    with _fail_lock:
        _failures.pop(f"ip:{ip}", None)
        _failures.pop(f"user:{(username or '').lower()}", None)


def reset_rate_limits():
    with _fail_lock:
        _failures.clear()


def authenticate(username, password, ip):
    check_login_allowed(ip, username)
    with db.connect() as conn:
        row = conn.execute("SELECT username, password_hash FROM users WHERE username=?",
                           ((username or "").strip(),)).fetchone()
    # 계정이 없어도 같은 시간이 걸리도록 더미 해시를 검증한다.
    ok = verify_password(password or "", row["password_hash"] if row else _dummy_hash()) and row is not None
    if not ok:
        _record_failure(ip, username)
        db.log_event("auth", "login_failed", f"username={(username or '')[:32]}", actor="anonymous", ip=ip)
        time.sleep(0.4)
        return None
    _clear_failures(ip, username)
    return row["username"]


# Sessions

def _token_hash(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_session(username, ip=None, user_agent=None):
    token = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(24)
    now = db.utcnow()
    with db.connect() as conn:
        conn.execute("DELETE FROM auth_sessions WHERE expires_at < ?", (now.isoformat(),))
        conn.execute(
            "INSERT INTO auth_sessions(token_hash,username,csrf_token,created_at,expires_at,last_seen_at,ip,user_agent) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (_token_hash(token), username, csrf, now.isoformat(),
             (now + timedelta(hours=SESSION_HOURS)).isoformat(), now.isoformat(), ip, (user_agent or "")[:200]),
        )
    return token, csrf


def get_session(token):
    if not token or len(token) > 200:
        return None
    token_hash = _token_hash(token)
    now = db.utcnow()
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM auth_sessions WHERE token_hash=?", (token_hash,)).fetchone()
        if row is None:
            return None
        expires = db.parse_time(row["expires_at"])
        if expires is None or expires <= now:
            conn.execute("DELETE FROM auth_sessions WHERE token_hash=?", (token_hash,))
            return None
        # last_seen 갱신은 1분에 한 번만 (DB 쓰기 줄이기)
        if time.monotonic() - _last_touch.get(token_hash, 0) > 60:
            if len(_last_touch) > 1000:
                _last_touch.clear()
            _last_touch[token_hash] = time.monotonic()
            conn.execute("UPDATE auth_sessions SET last_seen_at=? WHERE token_hash=?", (now.isoformat(), token_hash))
    return dict(row)


def delete_session(token):
    if not token:
        return
    with db.connect() as conn:
        conn.execute("DELETE FROM auth_sessions WHERE token_hash=?", (_token_hash(token),))


def delete_all_sessions(username=None):
    with db.connect() as conn:
        if username:
            cur = conn.execute("DELETE FROM auth_sessions WHERE username=?", (username,))
        else:
            cur = conn.execute("DELETE FROM auth_sessions")
        return cur.rowcount


def list_sessions(username):
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT created_at, expires_at, last_seen_at, ip, user_agent FROM auth_sessions "
            "WHERE username=? ORDER BY last_seen_at DESC", (username,)).fetchall()
    return [dict(r) for r in rows]


def csrf_matches(session, provided):
    if not (session and provided):
        return False
    return hmac.compare_digest(session["csrf_token"].encode(), provided.encode("utf-8", "replace"))
