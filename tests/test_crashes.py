import json
import zipfile

import pytest

from services import ai, crashlog, discord, masking, plugins
from services.crashrules import match_rule

HOOK_PATH = "/api/webhooks/1/abc"

PLUGIN_CRASH = """[12:00:00 INFO]: Steve_01 joined the game
[12:00:01 INFO]: Steve_01[/203.0.113.7:50231] logged in with entity id 1 at ([world]0.0, 64.0, 0.0)
[12:00:02 ERROR]: Could not pass event PlayerJoinEvent to ShopPlugin v1.2
org.bukkit.event.EventException: null
    at org.bukkit.plugin.java.JavaPluginLoader$1.execute(JavaPluginLoader.java:305) ~[paper.jar:?]
    at com.example.shop.JoinListener.onJoin(JoinListener.java:42) ~[ShopPlugin-1.2.jar:?]
Caused by: java.lang.NullPointerException: no balance for Steve_01 at 203.0.113.7
    at com.example.shop.Economy.load(Economy.java:88) ~[ShopPlugin-1.2.jar:?]
    ... 12 more
[12:00:03 INFO]: Done preparing
[12:00:04 ERROR]: a later unrelated error
"""


@pytest.fixture
def shop_plugin(tmp_path, monkeypatch):
    (tmp_path / "plugins").mkdir()
    with zipfile.ZipFile(tmp_path / "plugins" / "ShopPlugin-1.2.jar", "w") as jar:
        jar.writestr("plugin.yml", "name: ShopPlugin\nversion: '1.2'\nmain: com.example.shop.Shop\n")
    monkeypatch.setattr(plugins, "SERVER_DIR", tmp_path)
    return tmp_path


def test_extract_keeps_first_error_and_cause_chain():
    excerpt = crashlog.extract(PLUGIN_CRASH)
    assert "Could not pass event" in excerpt and "Caused by: java.lang.NullPointerException" in excerpt
    assert "joined the game" not in excerpt and "Done preparing" not in excerpt and "unrelated" not in excerpt


def test_extract_returns_nothing_for_clean_log():
    assert crashlog.extract("[12:00:00 INFO]: Done (3.2s)!\n") == ""


@pytest.mark.parametrize("secret", [
    "203.0.113.7", "2001:db8::1", "me@example.com", "069a79f4-44e9-4726-a5be-fca90e38aaf5",
])
def test_mask_removes_sensitive_values(secret):
    assert secret not in masking.mask(f"error from {secret} while loading")


@pytest.mark.parametrize("line", [
    "password=hunter2pass", 'db-password: "hunter2pass"', "Authorization: Bearer hunter2pass",
    "using password: hunter2pass",
])
def test_mask_removes_passwords_and_tokens(line):
    assert "hunter2pass" not in masking.mask(line)


def test_mask_names_paths_and_connection_strings():
    text = ("UUID of player Alex99 is 1\nAlex99 lost connection: Timed out\n"
            r"at C:\Users\someone\server\x" "\njdbc:mysql://root:pw123456@10.0.0.5/db\n"
            "rcon test-password\nbound to 127.0.0.1 at 12:34:56")
    masked = masking.mask(text)
    for leaked in ("Alex99", "someone", "root:", "pw123456", "10.0.0.5", "test-password"):
        assert leaked not in masked
    assert "127.0.0.1" in masked and "12:34:56" in masked


def test_suspect_plugin_is_identified(shop_plugin):
    suspects = plugins.find_suspects(crashlog.extract(PLUGIN_CRASH))
    assert suspects[0]["name"] == "ShopPlugin" and suspects[0]["score"] >= 8


@pytest.mark.parametrize("line,rule", [
    ("**** FAILED TO BIND TO PORT!", "port-in-use"),
    ("java.lang.OutOfMemoryError: Java heap space", "out-of-memory"),
    ("compiled by a more recent version of the Java Runtime (class file version 65.0)", "java-version"),
    ("You need to agree to the EULA in order to run the server.", "eula"),
])
def test_common_errors_match_rules(line, rule):
    assert match_rule(line)["id"] == rule


def test_java_rule_names_required_version():
    assert "Java 21" in match_rule("class file version 65.0")["advice"]


def test_history_remembers_fix_and_stores_only_masked_text(auth_client, shop_plugin):
    first = auth_client.post("/api/crashes/analyze", json={"text": PLUGIN_CRASH}).json()
    assert "203.0.113.7" not in json.dumps(first) and "Steve_01" not in json.dumps(first)
    saved = auth_client.post(f"/api/crashes/{first['fingerprint']}/fixes", json={"note": "ShopPlugin 1.3으로 업데이트"})
    assert saved.status_code == 200
    # 시각과 줄 번호가 달라도 같은 오류로 인식한다.
    again = PLUGIN_CRASH.replace("12:00", "18:30").replace("Economy.java:88", "Economy.java:91")
    second = auth_client.post("/api/crashes/analyze", json={"text": again}).json()
    assert second["fingerprint"] == first["fingerprint"] and second["seen_count"] == 2
    assert second["fixes"][0]["note"] == "ShopPlugin 1.3으로 업데이트"


def test_api_requires_login_and_rejects_other_files(client, auth_client):
    assert auth_client.post("/api/crashes/analyze", json={"source": "../.env"}).status_code == 400
    assert auth_client.post("/api/crashes/analyze", json={"source": "server.properties"}).status_code == 400
    auth_client.cookies.clear()
    assert client.get("/api/crashes").status_code == 401


def test_external_features_are_off_by_default(auth_client):
    data = auth_client.get("/api/crashes").json()
    assert data["ai"]["enabled"] is False and data["discord_configured"] is False
    key = auth_client.post("/api/crashes/analyze", json={"text": PLUGIN_CRASH}).json()["fingerprint"]
    assert auth_client.post(f"/api/crashes/{key}/ai").status_code == 503
    assert auth_client.post("/api/crashes/discord-test").status_code == 400


@pytest.mark.parametrize("url", ["http://discord.com" + HOOK_PATH, "https://evil.example" + HOOK_PATH,
                                 "https://discord.com.evil.example" + HOOK_PATH])
def test_only_discord_webhooks_are_accepted(monkeypatch, url):
    monkeypatch.setattr(discord, "DISCORD_WEBHOOK_URL", url)
    assert discord.is_configured() is False


def test_discord_message_is_masked_and_cannot_mention(monkeypatch):
    sent = []

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(discord, "DISCORD_WEBHOOK_URL", "https://discord.com" + HOOK_PATH)
    monkeypatch.setattr(discord._opener, "open", lambda req, timeout: sent.append(json.loads(req.data)) or Response())
    discord._last_sent.clear()
    assert discord.notify("k", "@everyone crash from 203.0.113.7") is True
    assert discord.notify("k", "again") is False  # 같은 오류는 10분에 한 번
    assert "203.0.113.7" not in sent[0]["content"] and sent[0]["allowed_mentions"] == {"parse": []}


def test_crash_watch_analyzes_and_notifies(monkeypatch, tmp_path, client):
    from services import crashwatch
    log = tmp_path / "latest.log"
    log.write_text(PLUGIN_CRASH, encoding="utf-8")
    monkeypatch.setattr(crashlog, "SERVER_LOG_FILE", log)
    messages = []
    monkeypatch.setattr(crashwatch.discord, "notify", lambda key, text: messages.append(text))
    thread = crashwatch.on_crash()
    log.write_text("", encoding="utf-8")  # 재시작으로 로그가 비워져도 영향이 없어야 한다.
    thread.join(timeout=10)
    assert crashlog.list_reports() and "비정상 종료" in messages[0]


def test_ai_request_shape_and_masking(monkeypatch):
    anthropic = pytest.importorskip("anthropic")
    calls = {}

    class Block:
        type = "text"
        text = "원인 설명"

    class Reply:
        stop_reason = "end_turn"
        content = [Block()]

    class FakeClient:
        def __init__(self, **kwargs):
            self.beta = self
            self.messages = self

        def create(self, **kwargs):
            calls.update(kwargs)
            return Reply()

    monkeypatch.setattr(ai, "AI_ANALYSIS_ENABLED", True)
    monkeypatch.setattr(anthropic, "Anthropic", FakeClient)
    report = {"excerpt": "boom at 203.0.113.7", "suspects": []}
    assert ai.explain(report) == "원인 설명"
    assert "203.0.113.7" not in calls["messages"][0]["content"] and calls["model"] == "claude-opus-5-6"
    Reply.stop_reason = "refusal"
    with pytest.raises(ai.AIError):
        ai.explain(report)


def test_real_error_wins_over_earlier_warning_noise():
    log = ("[12:00:00 WARN]: oshi.ffm.platform.windows.Win32Exception: benign\n"
           "\tat oshi.Util.read(Util.java:1)\n"
           "[12:00:05 ERROR]: Failed to start the minecraft server\n"
           "java.io.IOException: 다른 프로세스가 파일의 한 부분을 잠갔으므로\n")
    excerpt = crashlog.extract(log)
    assert "Win32Exception" not in excerpt and "IOException" in excerpt
    assert match_rule(excerpt)["id"] == "world-locked"


def test_warning_only_exception_is_labelled_as_possibly_harmless(auth_client):
    text = "[12:00:00 WARN]: oshi.ffm.platform.windows.Win32Exception: benign"
    report = auth_client.post("/api/crashes/analyze", json={"text": text}).json()
    assert "무시해도" in report["advice"]
