"""Minecraft RCON 클라이언트.

mcrcon 라이브러리는 Windows에서 타임아웃이 동작하지 않아(signal 기반) 서버가 멈추면
대시보드 요청도 무한 대기했다. 여기서는 소켓 타임아웃을 쓰는 최소 구현을 사용하고,
연결 하나를 재사용해 서버 로그가 "RCON Client started/shutting down"으로 도배되지 않게 한다.
"""
import re
import socket
import struct
import threading
import time

from config import RCON_HOST, RCON_PASSWORD, RCON_PORT

SERVERDATA_AUTH = 3
SERVERDATA_EXECCOMMAND = 2
_MARKER_TYPE = 200  # 서버가 "Unknown request"로 응답하는 타입: 다중 패킷 응답의 끝 표시로 사용
_MAX_PAYLOAD = 4096  # 서버가 응답을 나누는 단위(바이트)
_TIMEOUT_SECONDS = 6.0
_CACHEABLE = {"list", "tps", "mspt"}
_CACHE_TTL_SECONDS = 2.0


class RconError(RuntimeError):
    pass


class _RconConnection:
    def __init__(self, host, port, password, timeout=_TIMEOUT_SECONDS):
        self.host = host
        self.port = port
        self.password = password
        self.timeout = timeout
        self.sock = None
        self._next_id = 1

    def _request_id(self):
        self._next_id = (self._next_id % 0x7FFFFFF0) + 1
        return self._next_id

    def connect(self):
        self.close()
        sock = socket.create_connection((self.host, self.port), timeout=self.timeout)
        sock.settimeout(self.timeout)
        self.sock = sock
        req_id = self._request_id()
        self._send(req_id, SERVERDATA_AUTH, self.password)
        # 인증 응답 앞에 빈 RESPONSE_VALUE 패킷이 올 수 있다.
        while True:
            resp_id, resp_type, _ = self._read_packet()
            if resp_type == 2:  # SERVERDATA_AUTH_RESPONSE
                if resp_id == -1:
                    self.close()
                    raise RconError("RCON 인증 실패: .env의 RCON_PASSWORD가 server.properties와 다릅니다.")
                return

    def close(self):
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
        self.sock = None

    def _send(self, req_id, req_type, body):
        payload = body.encode("utf-8") + b"\x00\x00"
        packet = struct.pack("<ii", req_id, req_type) + payload
        self.sock.sendall(struct.pack("<i", len(packet)) + packet)

    def _recv_exact(self, size):
        data = b""
        while len(data) < size:
            chunk = self.sock.recv(size - len(data))
            if not chunk:
                raise ConnectionError("RCON 연결이 서버에 의해 닫혔습니다.")
            data += chunk
        return data

    def _read_packet_raw(self):
        (length,) = struct.unpack("<i", self._recv_exact(4))
        if length < 10 or length > 1024 * 1024:
            raise ConnectionError("RCON 응답 크기가 올바르지 않습니다.")
        data = self._recv_exact(length)
        resp_id, resp_type = struct.unpack("<ii", data[:8])
        return resp_id, resp_type, data[8:-2]

    def _read_packet(self):
        resp_id, resp_type, raw = self._read_packet_raw()
        return resp_id, resp_type, raw.decode("utf-8", errors="replace")

    def command(self, command):
        """명령 실행.

        주의: 바닐라/Paper RCON 서버는 TCP read 한 번에 패킷 하나가 정확히 들어와야 처리하고,
        두 패킷이 붙어서 도착하면 연결을 끊는다. 그래서 패킷을 연달아 보내지 않는다.
        서버는 긴 응답을 4096바이트 단위로 나눠 보내므로, 응답이 꽉 찼을 때만
        (= 뒤에 더 있을 수 있을 때만) 응답을 받은 뒤 끝 표시 패킷을 보내 나머지를 모은다.
        """
        if self.sock is None:
            self.connect()
        cmd_id = self._request_id()
        self._send(cmd_id, SERVERDATA_EXECCOMMAND, command)
        while True:
            resp_id, _, raw = self._read_packet_raw()
            if resp_id == cmd_id:
                break
        parts = [raw]
        if len(raw) >= _MAX_PAYLOAD:
            marker_id = self._request_id()
            self._send(marker_id, _MARKER_TYPE, "")
            while True:
                resp_id, _, raw = self._read_packet_raw()
                if resp_id == marker_id:
                    break
                if resp_id == cmd_id:
                    parts.append(raw)
        return b"".join(parts).decode("utf-8", errors="replace")


_lock = threading.Lock()
_connection = None
_cache = {}


def _strip_colors(text):
    return re.sub(r"\u00a7[0-9a-fk-orx]", "", text or "", flags=re.IGNORECASE)


def reset_connection():
    global _connection
    with _lock:
        if _connection is not None:
            _connection.close()
        _connection = None
        _cache.clear()


def execute_rcon(command: str, use_cache: bool = True) -> str:
    """RCON 명령 실행. list/tps/mspt 같은 조회 명령은 2초간 캐시한다."""
    global _connection
    if not RCON_PASSWORD:
        raise RconError(".env 파일에 RCON_PASSWORD가 설정되지 않았습니다.")
    key = command.strip().lower()
    cacheable = use_cache and key in _CACHEABLE
    with _lock:
        if cacheable:
            hit = _cache.get(key)
            if hit and time.monotonic() - hit[0] < _CACHE_TTL_SECONDS:
                return hit[1]
        else:
            # 상태를 바꾸는 명령 뒤에는 조회 캐시를 비운다.
            _cache.clear()
        last_exc = None
        for attempt in range(2):
            try:
                if _connection is None:
                    _connection = _RconConnection(RCON_HOST, RCON_PORT, RCON_PASSWORD)
                result = _strip_colors(_connection.command(command))
                if cacheable:
                    _cache[key] = (time.monotonic(), result)
                return result
            except RconError:
                if _connection is not None:
                    _connection.close()
                _connection = None
                raise
            except (OSError, ConnectionError, struct.error) as exc:
                # 서버 재시작 등으로 끊긴 연결은 한 번 다시 연결해 본다.
                last_exc = exc
                if _connection is not None:
                    _connection.close()
                _connection = None
                if isinstance(exc, (socket.timeout, TimeoutError)) or attempt == 1:
                    break
        raise RconError(f"RCON 연결 또는 명령 실행 실패: {last_exc}") from last_exc


def get_player_data() -> dict:
    response = execute_rcon("list")
    match = re.search(
        r"There are (\d+) (?:of a max of|out of maximum) (\d+) players online[.:]?\s*(.*)",
        response,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if not match:
        raise RconError(f"플레이어 목록 응답을 해석하지 못했습니다: {response}")

    online = int(match.group(1))
    maximum = int(match.group(2))
    player_text = match.group(3).strip()
    names = [name.strip() for name in player_text.split(",") if name.strip()] if player_text else []
    return {"online": online, "max": maximum, "names": names}


def parse_first_number(value: str):
    if not value:
        return None
    # Paper TPS는 보통 "... 1m, 5m, 15m: 20.0, 20.0, 20.0" 형태이므로
    # 콜론 뒤의 첫 번째 수치를 1분 평균으로 사용한다.
    tail = value.rsplit(":", 1)[-1] if ":" in value else value
    numbers = re.findall(r"(?<![A-Za-z])\d+(?:\.\d+)?", tail)
    if not numbers:
        return None
    try:
        return float(numbers[0])
    except ValueError:
        return None
