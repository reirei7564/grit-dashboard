"""어떤 Python으로 `python main.py`를 실행해도 대시보드가 떠야 한다."""
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import psutil
import pytest

ROOT = Path(__file__).resolve().parents[1]


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _python_without_fastapi():
    """fastapi가 설치되지 않은 Python 찾기 (재부팅 후 VS Code가 잡던 상황 재현)."""
    candidates = [ROOT / ".venv-1" / "Scripts" / "python.exe",
                  Path(os.environ.get("LOCALAPPDATA", "")) / "Python" / "pythoncore-3.14-64" / "python.exe"]
    for path in candidates:
        if path.is_file():
            probe = subprocess.run([str(path), "-c", "import fastapi"], capture_output=True)
            if probe.returncode != 0:
                return path
    return None


def _run_and_probe(python, tmp_path):
    port = _free_port()
    env = {**os.environ, "DASHBOARD_PORT": str(port), "GRIT_BACKGROUND_TASKS": "false",
           "DATABASE_PATH": str(tmp_path / "startup.db"), "PYTHONIOENCODING": "utf-8"}
    proc = subprocess.Popen([str(python), "main.py"], cwd=str(ROOT), env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        deadline = time.time() + 40
        while time.time() < deadline:
            if proc.poll() is not None:
                raise AssertionError(f"main.py exited early:\n{proc.stdout.read().decode('utf-8', 'replace')}")
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/auth/status", timeout=2) as resp:
                    return json.loads(resp.read())
            except OSError:
                time.sleep(0.5)
        raise AssertionError("dashboard did not answer within 40s")
    finally:
        try:
            parent = psutil.Process(proc.pid)
            for child in parent.children(recursive=True):
                child.kill()
            parent.kill()
        except psutil.NoSuchProcess:
            pass
        proc.wait(10)


def test_python_main_py_starts_server_with_venv_python(tmp_path):
    status = _run_and_probe(sys.executable, tmp_path)
    assert status["setup_required"] is True


def test_python_main_py_from_interpreter_without_packages(tmp_path):
    python = _python_without_fastapi()
    if python is None:
        pytest.skip("fastapi가 없는 Python을 찾지 못함")
    status = _run_and_probe(python, tmp_path)
    assert "authenticated" in status


def test_second_instance_detects_running_dashboard(tmp_path):
    port = _free_port()
    env = {**os.environ, "DASHBOARD_PORT": str(port), "GRIT_BACKGROUND_TASKS": "false",
           "DATABASE_PATH": str(tmp_path / "s.db"), "PYTHONIOENCODING": "utf-8"}
    first = subprocess.Popen([sys.executable, "main.py"], cwd=str(ROOT), env=env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(80):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/api/auth/status", timeout=1)
                break
            except OSError:
                time.sleep(0.25)
        second = subprocess.run([sys.executable, "main.py"], cwd=str(ROOT), env=env, capture_output=True, timeout=30)
        assert second.returncode == 0
        assert "이미 실행 중" in second.stdout.decode("utf-8", "replace")
    finally:
        first.kill()
        first.wait(10)
