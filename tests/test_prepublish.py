"""공개 전 점검 도구와 .gitignore가 비밀/개인 파일을 실제로 걸러내는지 검증."""
import importlib.util
import shutil
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

if shutil.which("git") is None:
    pytest.skip("git이 없어 건너뜀", allow_module_level=True)


def load_checker(fake_root, monkeypatch):
    spec = importlib.util.spec_from_file_location("prepublish_check", ROOT / "tools" / "prepublish_check.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "ROOT", fake_root)
    return module


@pytest.fixture
def fake_project(tmp_path):
    shutil.copy(ROOT / ".gitignore", tmp_path / ".gitignore")
    (tmp_path / "app.py").write_text("print('hello')\n", encoding="utf-8")
    (tmp_path / ".env.example").write_text("RCON_PASSWORD=PUT_YOUR_RCON_PASSWORD_HERE\n", encoding="utf-8")
    (tmp_path / ".env").write_text("RCON_PASSWORD=fake-secret-value-123\nRCON_PORT=25575\n", encoding="utf-8")
    for rel in ("data/grit.db", "data/grit.db-wal", "backups/grit-world-1.zip", ".venv/Scripts/python.exe",
                ".venv-1/pyvenv.cfg", "__pycache__/main.cpython-314.pyc", "logs/latest.log", ".env.local",
                "server/paper.jar", "world/level.dat", ".vscode/state.json", ".claude/settings.local.json"):
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"private")
    (tmp_path / "data" / ".gitkeep").write_bytes(b"")
    (tmp_path / "backups" / ".gitkeep").write_bytes(b"")
    return tmp_path


def test_gitignore_excludes_private_files(fake_project, monkeypatch):
    checker = load_checker(fake_project, monkeypatch)
    files = checker.candidate_files()
    assert set(files) == {".gitignore", "app.py", ".env.example", "data/.gitkeep", "backups/.gitkeep"}
    assert checker.main() == 0


def test_detects_leaked_secret_without_printing_it(fake_project, monkeypatch, capsys):
    (fake_project / "notes.md").write_text("password is fake-secret-value-123\n", encoding="utf-8")
    checker = load_checker(fake_project, monkeypatch)
    assert checker.main() == 1
    out = capsys.readouterr().out
    assert "notes.md" in out and "RCON_PASSWORD" in out
    assert "fake-secret-value-123" not in out


def test_detects_force_included_private_file(fake_project, monkeypatch, capsys):
    # .gitignore를 잘못 고쳐 DB가 커밋 대상이 된 경우
    (fake_project / ".gitignore").write_text("# broken\n", encoding="utf-8")
    checker = load_checker(fake_project, monkeypatch)
    assert checker.main() == 1
    out = capsys.readouterr().out
    assert "data/grit.db" in out and ".env" in out


def test_env_example_documents_every_setting():
    import re
    source = (ROOT / "config.py").read_text(encoding="utf-8")
    used = set(re.findall(r"""(?:getenv|_bool|_int|_path)\(\s*["']([A-Z_]+)["']""", source))
    used -= {"GRIT_BACKGROUND_TASKS"}  # 테스트 전용
    example = (ROOT / ".env.example").read_text(encoding="utf-8")
    documented = set(re.findall(r"^([A-Z_]+)=", example, flags=re.MULTILINE))
    assert used and not (used - documented), f".env.example에 없는 설정: {sorted(used - documented)}"
    assert "PUT_YOUR_RCON_PASSWORD_HERE" in example  # 실제 비밀번호가 아니라 자리표시자


def test_real_project_is_clean(capsys):
    spec = importlib.util.spec_from_file_location("prepublish_check_real", ROOT / "tools" / "prepublish_check.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.main()
    problems = [line for line in capsys.readouterr().out.splitlines() if line.startswith("  [")]
    # 저작권자 이름은 공개 직전에 채우므로 여기서는 허용
    assert [p for p in problems if "LICENSE" not in p] == []
