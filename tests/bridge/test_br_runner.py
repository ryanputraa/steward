"""The Claude runner: flags, environment, the API key, errors, timeouts; and roles, limits, the prompt."""
import os
import time

from conftest import GUEST_UUID, OP_UUID, make_fake_claude


def runner():
    from steward import config
    from steward.bridge.runner import Runner
    return Runner(config.instance())


def test_api_key_in_env_never_logged(env):
    key = "sk-ant-api03-SECRETSECRETSECRET1234567890"
    (env.home / "secrets").mkdir()
    (env.home / "secrets" / "api_key").write_text(key + "\n")
    env.update(claude={"auth": "api_key", "cache_ttl": "1h"})
    env.script({"mode": "garbage"})
    res = runner().run("hello", role="op", thread="panel")
    c = env.calls()[0]
    assert c["env"]["ANTHROPIC_API_KEY"] == key and c["env"]["CLAUDE_CODE_PROMPT_CACHE_TTL"] == "1h"
    assert key not in " ".join(c["argv"])
    assert res.kind == "broken"
    from steward.bridge import log
    log(f"oops ANTHROPIC_API_KEY={key} and {key}")
    text = (env.home / "logs" / "bridge.log").read_text()
    assert key not in text and "[hidden]" in text


def test_account_auth_drops_inherited_key(env, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-inherited-0000000000")
    env.script({"result": "hi"})
    runner().run("hello", role="op")
    assert env.calls()[0]["env"]["ANTHROPIC_API_KEY"] is None


def test_effort_only_when_supported(env):
    env.script({"result": "hi"})
    runner().run("hello", role="op")
    assert "--effort" in env.calls()[0]["argv"]
    old = make_fake_claude(str(env.tmp / "oldbin"), effort=False)
    env.update(claude={"command": old})
    runner().run("hello", role="op")
    assert "--effort" not in env.calls()[1]["argv"]


def test_prompt_goes_on_stdin_and_work_folder(env):
    env.script({"result": "hi"})
    res = runner().run("the question", role="guest", thread="public", asker="Guesty", reply_to="@a")
    c = env.calls()[0]
    assert c["prompt"] == "the question" and "the question" not in c["argv"]
    assert c["cwd"].endswith(os.path.join("data", "main", "claude"))
    assert os.path.exists(os.path.join(c["cwd"], ".claude", "settings.json"))
    assert not os.path.exists(os.path.join(c["cwd"], "CLAUDE.md"))
    assert c["argv"][c["argv"].index("--setting-sources") + 1] == "project,local"
    assert c["env"]["PATH"].split(os.pathsep)[0] == os.path.join(c["cwd"], "bin")
    assert res.text == "hi" and res.session_id and res.total_cost == 0.01 and res.fresh


def test_error_kinds(env):
    env.script({"mode": "login"})
    assert runner().run("x").kind == "login"
    env.script({"mode": "error_result"})
    res = runner().run("x")
    assert res.kind == "limit" and "usage limit" in res.detail
    env.update(claude={"command": str(env.tmp / "nope")})
    assert runner().run("x").kind == "missing"


def test_timeout_kills_the_run(env):
    env.update(claude={"timeout_min": 0.02})
    env.script({"mode": "hang"})
    t0 = time.time()
    res = runner().run("x", role="op")
    assert res.kind == "timeout" and time.time() - t0 < 15


def test_error_replies_are_plain():
    from steward.bridge.runner import classify, error_reply, short_error
    assert classify("API Error: 529 Overloaded") == "busy"
    assert classify("Not logged in \u00b7 Please run /login") == "login"
    assert classify("something odd") == "broken"
    msg = error_reply("login", "Alex", "", "Sam")
    assert msg.startswith("Alex,") and "Sam" in msg and "{" not in msg
    assert short_error('API Error: 429 {"type":"error","error":{"message":"Rate limited. Try later."}}') == \
        "429 Rate limited"


def test_roles_by_uuid(env):
    from steward import config
    from steward.bridge.roles import Roles, access, int_array_to_uuid
    from bridge_fake_rcon import uuid_to_ints
    assert int_array_to_uuid(uuid_to_ints(OP_UUID)) == OP_UUID
    r = Roles(config.instance())
    assert r.role_for_uuid(OP_UUID.upper()) == "op" and r.role_for_uuid(GUEST_UUID) == "guest"
    assert r.role_for_uuid("not-a-uuid") == "guest"
    assert r.role_for_name("Oppy") == "op" and r.role_for_name("Guesty") == "guest"
    n = len(env.srv.commands)
    r.role_for_name("Oppy")
    assert len(env.srv.commands) == n                      # cached
    assert r.role_for_name("Nobody") == "guest"
    assert access("op", {"bridge": {"ops_full_access": True}}) == "owner"
    assert access("op", {"bridge": {}}) == "op" and access("guest", {"bridge": {"ops_full_access": True}}) == "guest"


def test_limits():
    from steward.bridge.limits import REFUSE_DAY, REFUSE_HOUR, REFUSE_TOTAL, Limits
    s = {"bridge": {"op_per_hour": 2, "guest_per_hour": 1, "guest_per_day": 2, "total_per_hour": 4}}
    lim, now = Limits(), 1_000_000.0
    assert lim.check("g", "guest", s, now) is None
    assert lim.check("g", "guest", s, now + 1) == REFUSE_HOUR
    assert lim.check("g", "guest", s, now + 3700) is None
    assert lim.check("g", "guest", s, now + 7400) == REFUSE_DAY
    assert lim.check("o", "op", s, now + 7400) is None and lim.check("o", "op", s, now + 7401) is None
    assert lim.check("o", "op", s, now + 7402) == REFUSE_HOUR
    assert lim.check("p", "op", s, now + 7403) is None
    assert lim.check("q", "op", s, now + 7404) is None
    assert lim.check("r", "op", s, now + 7405) == REFUSE_TOTAL
    assert lim.check("x", "owner", s, now + 7405) is None


def test_system_prompt_is_templated(env):
    env.update(bridge={"guard": "soft", "persona": "butler"})
    from steward import config
    from steward.bridge import prompts
    text = open(prompts.system_file(config.instance())).read()
    assert "Sam's Minecraft server" in text and "Test Pack" in text and "1.21.1" in text and "NeoForge" in text
    assert str(env.server) in text and "steward lookup" in text and "Cheat guard: soft" in text
    assert "Character: the butler" in text
    assert not __import__("re").search(r"\{[a-z_]+\}", text)
    assert prompts.persona_reminder("butler").startswith("You're the butler")
