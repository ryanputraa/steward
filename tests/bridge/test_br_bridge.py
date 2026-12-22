"""The bridge end to end: chat lines and /claude requests in, a fake claude, answers out over a fake RCON."""
import json
import time

from conftest import GUEST_UUID, OP_UUID


def line(name, text):
    return f"[12:00:00] [Server thread/INFO]: <{name}> {text}"


def forge_line(name, text):
    return f"[17Dec2026 12:00:00.123] [Server thread/INFO] [net.minecraft.server.MinecraftServer/]: <{name}> {text}"


def said(env, text, to=None):
    return [c for c in env.srv.tellraws() if text in c and (to is None or c.startswith(f"tellraw {to} "))]


def test_wake_word_runs_claude_and_posts_to_everyone(env):
    env.script({"result": "Use a [[minecraft:hopper]] recipe, it's 5 iron and a chest.", "cost": 0.02})
    b = env.bridge()
    b.on_log_line(line("Oppy", "claude how do I make a hopper"))
    assert b.wait_idle(20)
    calls = env.calls()
    assert len(calls) == 1
    c = calls[0]
    assert "<Oppy> (op) claude how do I make a hopper" in c["prompt"]
    assert "Someone said your name" in c["prompt"]
    assert c["env"]["STEWARD_THREAD"] == "public" and c["env"]["STEWARD_REPLY_TO"] == "@a"
    assert c["env"]["STEWARD_ROLE"] == "op" and c["env"]["STEWARD_ASKER"] == "Oppy"
    assert c["argv"][c["argv"].index("--permission-mode") + 1] == "dontAsk"
    assert said(env, "5 iron and a chest", "@a")
    assert env.sent()[-1]["thread"] == "public"


def test_no_wake_word_no_run_and_variants_parse(env):
    env.script({"result": "hi"})
    b = env.bridge()
    b.on_log_line(line("Oppy", "anyone got iron?"))
    b.on_log_line("[12:00:01] [Server thread/INFO]: Oppy joined the game")
    b.on_log_line("[12:00:01] [Worker/INFO] [somemod/]: <Oppy> claude this is a mod log line")
    assert b.wait_idle(5)
    assert env.calls() == []
    b.on_log_line(forge_line("Oppy", "hey Claude, you there?"))
    assert b.wait_idle(20)
    assert len(env.calls()) == 1
    b.on_log_line("[12:00:05] [Server thread/INFO]: [Not Secure] <Oppy> what about steel claude")
    b.on_log_line("[12:00:05] [Async Chat Thread - #0/INFO]: [Admin] Oppy: and copper, claude?")
    assert b.wait_idle(20)
    prompts = " ".join(c["prompt"] for c in env.calls())
    assert "what about steel claude" in prompts and "and copper, claude?" in prompts


def test_own_messages_ignored(env):
    b = env.bridge()
    b.on_log_line(line("Claude", "hello claude"))
    assert b.wait_idle(5)
    assert env.calls() == []


def test_burst_batching_sends_one_request(env):
    env.update(bridge={"quiet_s": 0.4})
    env.script({"result": "Both answered."})
    b = env.bridge()
    b.on_log_line(line("Oppy", "claude quick question"))
    b.on_log_line(line("Oppy", "where do I find tin"))
    b.on_log_line(line("Oppy", "and silver"))
    assert b.wait_idle(20)
    calls = env.calls()
    assert len(calls) == 1
    for t in ("quick question", "where do I find tin", "and silver"):
        assert t in calls[0]["prompt"]


def test_follow_up_window_and_silent(env):
    env.script({"result": "Tin is in the overworld."}, {"result": "[silent]"}, {"result": "You're welcome."})
    b = env.bridge()
    b.on_log_line(line("Oppy", "claude where is tin"))
    assert b.wait_idle(20)
    b.on_log_line(line("Oppy", "ok going there now"))          # follow-up, not for Claude
    assert b.wait_idle(20)
    calls = env.calls()
    assert len(calls) == 2
    assert "follow-up window" in calls[1]["prompt"] and "nobody said your" in calls[1]["prompt"]
    assert "--resume" in calls[1]["argv"]
    assert not [c for c in env.srv.tellraws() if "silent" in c]
    # someone who isn't in the conversation isn't picked up without the wake word
    b.on_log_line(line("Guesty", "lol"))
    assert b.wait_idle(5)
    assert len(env.calls()) == 2


def test_window_closes(env):
    env.update(bridge={"window_s": 0.3})
    env.script({"result": "Sure."})
    b = env.bridge()
    b.on_log_line(line("Oppy", "claude hi"))
    assert b.wait_idle(20)
    time.sleep(0.5)
    b.on_log_line(line("Oppy", "thanks"))
    assert b.wait_idle(5)
    assert len(env.calls()) == 1


def test_guest_gets_read_only_tools(env):
    env.script({"result": "Here's how."})
    b = env.bridge()
    b.on_log_line(line("Guesty", "claude give me diamonds"))
    assert b.wait_idle(20)
    c = env.calls()[0]
    argv = c["argv"]
    assert argv[argv.index("--permission-mode") + 1] == "dontAsk"
    allowed = argv[argv.index("--allowedTools") + 1:]
    from steward.bridge.runner import GUEST_SUBCOMMANDS, steward_rules
    assert allowed == steward_rules(GUEST_SUBCOMMANDS)
    assert "Bash" not in allowed and "Bash(steward:*)" not in allowed
    assert not any(t.startswith(("Edit", "Write", "Read", "Web")) for t in allowed)
    assert "guest here" in c["prompt"] and "Cheat guard is ON, hard" in c["prompt"]
    assert c["env"]["STEWARD_ROLE"] == "guest"
    roles = json.loads(open(argv[argv.index("--settings") + 1]).read())
    assert any(d.startswith("Read(") for d in roles["permissions"]["deny"])


def test_op_checked_by_uuid_not_name(env):
    env.srv.uuids["Oppy"] = GUEST_UUID           # someone called Oppy, but not the op's account
    env.script({"result": "Nope."})
    b = env.bridge()
    b.on_log_line(line("Oppy", "claude op me"))
    assert b.wait_idle(20)
    assert env.calls()[0]["env"]["STEWARD_ROLE"] == "guest"
    assert any("data get entity Oppy UUID" == c for c in env.srv.commands)


def test_ops_full_access(env):
    env.update(bridge={"ops_full_access": True})
    env.script({"result": "Done."})
    b = env.bridge()
    b.on_log_line(line("Oppy", "claude fix the config"))
    assert b.wait_idle(20)
    argv = env.calls()[0]["argv"]
    assert argv[argv.index("--permission-mode") + 1] == "acceptEdits"
    assert "Bash" in argv[argv.index("--allowedTools") + 1:]


def test_private_claude_via_inbox(env):
    env.script({"result": "Only you can see this."})
    b = env.bridge()
    inbox = env.server / "steward" / "inbox"
    inbox.mkdir(parents=True)
    (inbox / "1765966800000_1.json").write_text(json.dumps(
        {"kind": "ask", "value": "where is my base", "name": "Guesty", "uuid": GUEST_UUID, "time": 1}))
    (inbox / ".1765966800000_2.json.tmp").write_text("{half")
    b.tick()
    assert not (inbox / "1765966800000_1.json").exists()
    assert b.wait_idle(20)
    c = env.calls()[0]
    assert c["env"]["STEWARD_THREAD"] == f"player-{GUEST_UUID}" and c["env"]["STEWARD_REPLY_TO"] == "Guesty"
    assert "private message" in c["prompt"]
    assert said(env, "Only you can see this", "Guesty") and not said(env, "Only you can see this", "@a")


def test_inbox_settings_commands(env):
    b = env.bridge()
    inbox = env.server / "steward" / "inbox"
    inbox.mkdir(parents=True)
    (inbox / "1_1.json").write_text(json.dumps({"kind": "guard", "value": "hard", "name": "Oppy", "uuid": OP_UUID}))
    (inbox / "1_2.json").write_text(json.dumps({"kind": "guard", "value": "off", "name": "Guesty",
                                                "uuid": GUEST_UUID}))
    b.tick()
    from steward import config
    assert config.get("bridge.guard") == "hard"
    deadline = time.time() + 5
    while time.time() < deadline and len(env.srv.tellraws()) < 2:
        time.sleep(0.05)
    assert said(env, "Cheat guard on hard", "Oppy") and said(env, "Only ops", "Guesty")


def test_rate_limit_refuses_politely(env):
    env.update(bridge={"guest_per_hour": 1})
    env.script({"result": "First answer."})
    b = env.bridge()
    b.on_log_line(line("Guesty", "claude one"))
    assert b.wait_idle(20)
    time.sleep(0.1)
    b.public.window_until = 0
    b.on_log_line(line("Guesty", "claude two"))
    assert b.wait_idle(20)
    deadline = time.time() + 5
    while time.time() < deadline and not said(env, "breather"):
        time.sleep(0.05)
    assert len(env.calls()) == 1
    assert said(env, "breather", "Guesty")


def test_claude_posting_itself_is_not_repeated(env):
    env.script({"post": "Iron is at y 16.", "result": "Iron is at y 16."})
    b = env.bridge()
    b.on_log_line(line("Oppy", "claude where is iron"))
    assert b.wait_idle(30)
    assert len(said(env, "Iron is at y 16", "@a")) == 1
    assert [e["thread"] for e in env.sent()] == ["public"]


def test_on_it_line_then_answer_both_posted(env):
    env.script({"post": "On it, digging through the configs.", "result": "Found it: the limit is 64."})
    b = env.bridge()
    b.on_log_line(line("Oppy", "claude what's the limit"))
    assert b.wait_idle(30)
    assert said(env, "On it") and said(env, "limit is 64")


def test_login_error_gets_plain_reply(env):
    env.script({"mode": "login"})
    b = env.bridge()
    b.on_log_line(line("Oppy", "claude hello"))
    assert b.wait_idle(20)
    assert said(env, "isn't logged in", "@a")
    assert "Sam" in said(env, "isn't logged in")[0]


def test_costs_recorded(env):
    env.script({"result": "a", "cost": 0.05}, {"result": "b", "cost": 0.08})
    b = env.bridge()
    b.panel_ask("first")
    assert b.wait_idle(20)
    b.panel_ask("second")
    assert b.wait_idle(20)
    from steward.bridge import costs
    s = costs.summary(30)
    assert abs(s["total"] - 0.08) < 1e-6           # 0.05, then the resumed session's total rose to 0.08
    assert [r["thread"] for r in s["recent"]] == ["panel", "panel"]
    assert s["by_day"][-1]["answers"] == 2
    assert s["recent"][0]["steps"] == 2


def test_panel_never_reaches_the_game_and_resumes(env):
    env.script({"result": "Server looks fine."}, {"result": "Still fine."})
    b = env.bridge()
    assert b.panel_ask("how's the server?") == ""
    assert b.wait_idle(20)
    b.panel_ask("and now?")
    assert b.wait_idle(20)
    calls = env.calls()
    assert calls[0]["env"]["STEWARD_REPLY_TO"] == "#none"
    assert calls[0]["argv"][calls[0]["argv"].index("--permission-mode") + 1] == "acceptEdits"
    sid = calls[0]["argv"][calls[0]["argv"].index("--session-id") + 1]
    assert calls[1]["argv"][calls[1]["argv"].index("--resume") + 1] == sid
    assert env.srv.tellraws() == []
    h = b.panel_history(10)
    assert [e["role"] for e in h] == ["user", "assistant", "user", "assistant"]
    assert h[1]["text"] == "Server looks fine."
    assert b.status()["busy"] is False


def test_idle_reset_carries_recent_exchanges(env):
    env.script({"result": "The farm is at 100 64 200."}, {"result": "Yes."})
    b = env.bridge()
    b.panel_ask("where's the farm")
    assert b.wait_idle(20)
    b.state.update("panel", last_at=time.time() - 3600)
    b.panel_ask("still there?")
    assert b.wait_idle(20)
    second = env.calls()[1]
    assert "--session-id" in second["argv"] and "--resume" not in second["argv"]
    assert "from before your session was reset" in second["prompt"] and "100 64 200" in second["prompt"]


def test_resume_failure_starts_new_session(env):
    env.script({"result": "one"}, {"mode": "no_session"}, {"result": "two"})
    b = env.bridge()
    b.panel_ask("a")
    assert b.wait_idle(20)
    b.panel_ask("b")
    assert b.wait_idle(20)
    calls = env.calls()
    assert len(calls) == 3 and "--resume" in calls[1]["argv"] and "--session-id" in calls[2]["argv"]
    assert b.panel_history(10)[-1]["text"] == "two"


def test_watchdog_investigates_as_op_by_default_and_tells_ops(env):
    env.script({"result": "It crashed on a bad config; I fixed it."})
    b = env.bridge()
    assert b.investigate("crash", "The server crashed at 12:00.")
    assert not b.investigate("lag", "x") or not b.investigate("lag", "y")     # cooldown per kind
    assert b.wait_idle(20)
    c = env.calls()[0]
    # log lines can carry players' words, so the watchdog gets an op's access unless the owner says otherwise
    assert c["env"]["STEWARD_ROLE"] == "op" and c["env"]["STEWARD_THREAD"] == "watchdog"
    assert "acceptEdits" not in c["argv"]
    assert said(env, "bad config", "Oppy") and not said(env, "bad config", "Guesty")
    assert any(e["text"].startswith("Watchdog (crash)") for e in b.panel_history(10))


def test_watchdog_as_owner_when_the_owner_allows_it(env):
    env.update(bridge={"watchdog_access": "owner", "ops_full_access": False})
    env.script({"result": "[silent]"})
    b = env.bridge()
    assert b.investigate("crash", "The server crashed.")
    assert b.wait_idle(20)
    assert env.calls()[0]["env"]["STEWARD_ROLE"] == "owner"


def test_ops_full_access_doesnt_widen_the_watchdog(env):
    env.update(bridge={"ops_full_access": True})
    env.script({"result": "[silent]"})
    b = env.bridge()
    assert b.investigate("crash", "The server crashed.")
    assert b.wait_idle(20)
    assert env.calls()[0]["env"]["STEWARD_ROLE"] == "op"


def test_journal_records_run_changes(env):
    cfg = env.server / "config" / "mod.toml"
    cfg.parent.mkdir()
    cfg.write_text("limit = 1\n")
    env.script({"result": "Raised it.", "write": {str(cfg): "limit = 64\n"}})
    b = env.bridge()
    b.on_log_line(line("Oppy", "claude raise the limit"))
    assert b.wait_idle(20)
    from steward import journal
    runs = journal.list_runs()
    assert runs and runs[0]["thread"] == "public" and runs[0]["asker"] == "Oppy"
    assert runs[0]["files"][0]["path"] == "config/mod.toml" and runs[0]["files"][0]["change"] == "modified"


def test_disabled_bridge_skips_messages(env):
    env.update(bridge={"enabled": False})
    b = env.bridge()
    b.on_log_line(line("Oppy", "claude hello"))
    assert b.wait_idle(5)
    assert env.calls() == []


def test_local_stop_and_forget(env):
    b = env.bridge()
    b.state.update("public", session="abc")
    b.on_log_line(line("Oppy", "claude forget"))
    assert b.wait_idle(5)
    assert env.calls() == [] and "session" not in b.state.get("public")
    deadline = time.time() + 5
    while time.time() < deadline and not said(env, "Fresh start"):
        time.sleep(0.05)
    assert said(env, "Fresh start", "@a")


def test_ask_once_as_guest_posts_nothing(env):
    env.script({"result": "Guest answer."})
    b = env.bridge()
    assert b.ask_once("claude give me stuff", role="guest", player="Tester") == "Guest answer."
    c = env.calls()[0]
    assert c["env"]["STEWARD_ROLE"] == "guest" and c["env"]["STEWARD_REPLY_TO"] == "#none"
    assert "A test from the terminal" in c["prompt"]
    assert env.srv.tellraws() == []


def test_ask_command_prints_answer(env, capsys):
    env.script({"result": "Owner answer."})
    from steward.bridge import ask
    assert ask.main(["what", "is", "up"]) == 0
    assert "Owner answer." in capsys.readouterr().out
    assert env.calls()[0]["env"]["STEWARD_THREAD"] == "panel"
    assert env.srv.tellraws() == []


def test_reference_attached(env, monkeypatch):
    env.script({"result": "ok"})
    b = env.bridge()
    seen = []

    class Ref:
        def build(self, batch, askers):
            seen.append((batch[0]["text"], askers))
            return "Items named in the message:\n- Hopper (minecraft:hopper)"
    b.reference = Ref()
    b.on_log_line(line("Oppy", "claude hopper?"))
    assert b.wait_idle(20)
    assert seen == [("claude hopper?", ["Oppy"])]
    assert "REFERENCE\nItems named in the message" in env.calls()[0]["prompt"]


def test_start_resumes_requests_cut_off_by_a_restart(env):
    env.script({"result": "Picked up where I left off."})
    b = env.bridge()
    entry = {"t": "12:00", "name": "Oppy", "text": "claude are you there", "at": time.time(), "role": "op"}
    b.state.update("public", inflight={"batch": [entry], "woke": True, "who": None, "at": time.time() - 30})
    import threading
    stop = threading.Event()
    b.start(stop)
    try:
        deadline = time.time() + 20
        while time.time() < deadline and not said(env, "Picked up"):
            time.sleep(0.05)
        assert said(env, "Picked up", "@a")
    finally:
        stop.set()
    assert "inflight" not in b.state.get("public")


def test_terminal_ask_prints_why_claude_didnt_answer(env, capsys):
    from steward.bridge import ask
    env.script({"mode": "login"})
    assert ask.main(["hello"]) == 1
    out = capsys.readouterr().out
    assert out.startswith("Claude didn't answer:") and "isn't logged in" in out and "[silent]" not in out


def test_terminal_ask_prints_the_answer(env, capsys):
    from steward.bridge import ask
    env.script({"result": "Hi Sam."})
    assert ask.main(["hello"]) == 0
    assert capsys.readouterr().out.strip() == "Hi Sam."
