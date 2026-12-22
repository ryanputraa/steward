"""The panel's web server: status, static files, who may do what, settings."""
import os
import shutil
import sys
import time
import types

import pytest

from panel_helpers import Client, FakeBridge, start_panel, wait_up


def test_status_endpoint(panel):
    code, d, _ = panel.client.get("/api/state")
    assert code == 200
    assert d["status"] == "offline"
    assert d["players"] == []
    assert d["server_name"] == "main"
    assert d["mc_version"] == "1.21.1"
    assert d["claude"]["running"] is False and d["claude"]["last_error"] is None


def test_status_without_control_module_falls_back(panel, monkeypatch):
    monkeypatch.setitem(sys.modules, "steward.control.commands", None)     # import fails
    code, d, _ = panel.client.get("/api/state")
    assert code == 200
    assert d["status"] == "offline"
    assert any("Server control" in n for n in d["notices"])


def test_me_on_this_computer(panel):
    code, d, _ = panel.client.get("/api/me")
    assert code == 200 and d["authed"] and d["local"]
    assert d["password_set"] is False
    assert d["setup_needed"] is True          # no Minecraft server and no EULA in the folder


def test_page_and_scripts_are_served(panel):
    code, body, r = panel.client.get("/")
    assert code == 200 and b"<title>Steward</title>" in body
    assert "default-src 'self'" in r.getheader("Content-Security-Policy")
    code, body, r = panel.client.get("/js/core.js")
    assert code == 200 and r.getheader("Content-Type").startswith("text/javascript")
    code, body, r = panel.client.get("/players")            # a page of the app: the app
    assert code == 200 and b"<title>Steward</title>" in body
    code, body, r = panel.client.get("/js/../../server.py")
    assert code == 404 or b"import" not in body
    code, body, r = panel.client.get("/nothing.js")
    assert code == 404


def test_post_needs_the_panel_header(panel):
    code, d, _ = panel.client.post("/api/settings", {"props": {"motd": "x"}}, panel=False)
    assert code == 403 and d["error"] == "Not from the panel."
    assert "motd=A Minecraft Server" in (panel.home.server / "server.properties").read_text()
    code, d, _ = panel.client.post("/api/settings", {"props": {"motd": "x"}})
    assert code == 200 and d["ok"]


def test_post_from_another_site_refused(panel):
    code, d, _ = panel.client.post("/api/settings", {"props": {"motd": "x"}}, headers={"Origin": "http://evil.example"})
    assert code == 403
    code, d, _ = panel.client.post("/api/settings", {"props": {"motd": "x"}},
                                   headers={"Origin": f"http://127.0.0.1:{panel.port}"})
    assert code == 200 and d["ok"]


def test_local_request_must_name_the_panel(panel):
    """A website could point its own name at 127.0.0.1 (DNS rebinding); such requests get nothing."""
    code, d, _ = panel.client.get("/api/state", headers={"Host": f"evil.example:{panel.port}"})
    assert code == 403
    code, d, _ = panel.client.get("/api/state", headers={"Host": f"localhost:{panel.port}"})
    assert code == 200


def test_access_rules():
    from steward.panel import auth
    ports = (8765, 8443)
    assert auth.access("127.0.0.1", "127.0.0.1:8765", "", ports) == "ok"
    assert auth.access("::1", "[::1]:8443", "", ports) == "ok"
    assert auth.access("127.0.0.1", "attacker.example:8765", "", ports) == "bad_host"
    assert auth.access("192.168.1.20", "192.168.1.5:8765", "", ports) == "login"
    assert auth.access("192.168.1.20", "192.168.1.5:8765", "steward_sid=made-up", ports) == "login"


def test_password_hash():
    from steward.panel import auth
    h = auth.hash_password("correct horse", iterations=1000)
    assert h.startswith("pbkdf2_sha256$1000$") and "correct horse" not in h
    assert auth.verify_password("correct horse", h)
    assert not auth.verify_password("wrong", h)
    assert not auth.verify_password("x", "garbage")


def test_other_devices_must_log_in(panel, monkeypatch):
    from steward.panel import auth
    monkeypatch.setattr(auth, "LOCAL_ADDRESSES", set())        # 127.0.0.1 now counts as another device
    monkeypatch.setattr(auth.time, "sleep", lambda s: None)
    c = panel.client
    code, d, _ = c.get("/api/state")
    assert code == 401
    code, d, _ = c.get("/api/me")
    assert d["authed"] is False and d["local"] is False
    code, d, _ = c.post("/api/settings", {"props": {"motd": "x"}})
    assert code == 401
    code, d, _ = c.post("/api/login", {"password": "anything"})
    assert code == 403 and "Set a password" in d["error"]

    auth.set_password("a good password")
    secret = (panel.home.home / "secrets" / "panel.json").read_text()
    assert "a good password" not in secret
    code, d, _ = c.post("/api/login", {"password": "wrong"})
    assert code == 401 and c.cookie is None
    code, d, r = c.post("/api/login", {"password": "a good password"})
    assert code == 200 and d["ok"]
    cookie = r.getheader("Set-Cookie")
    assert "HttpOnly" in cookie and "SameSite=Strict" in cookie
    assert c.cookie.split("=", 1)[1] not in (panel.home.home / "secrets" / "panel.json").read_text()
    code, d, _ = c.get("/api/state")
    assert code == 200
    # setting the password is only for the computer itself
    code, d, _ = c.post("/api/password", {"password": "another password"})
    assert d["ok"] is False and "computer Steward runs on" in d["error"]
    code, d, _ = c.post("/api/hosting", {"panel": {"remote": True}})
    assert d["ok"] is False
    code, d, _ = c.post("/api/logout", {})
    assert code == 200
    code, d, _ = c.get("/api/state")
    assert code == 401


def test_wrong_passwords_are_rate_limited(panel, monkeypatch):
    from steward.panel import auth
    monkeypatch.setattr(auth, "LOCAL_ADDRESSES", set())
    monkeypatch.setattr(auth.time, "sleep", lambda s: None)
    auth.set_password("a good password")
    for _ in range(auth.TRIES):
        code, d, _ = panel.client.post("/api/login", {"password": "nope"})
        assert code == 401
    code, d, _ = panel.client.post("/api/login", {"password": "a good password"})
    assert code == 429


def test_password_set_and_cleared_on_this_computer(panel):
    from steward.panel import auth
    code, d, _ = panel.client.post("/api/password", {"password": "short"})
    assert d["ok"] is False
    code, d, _ = panel.client.post("/api/password", {"password": "long enough now"})
    assert d["ok"] and auth.password_set()
    code, d, _ = panel.client.post("/api/hosting", {"panel": {"remote": True}})
    assert d["ok"]
    from steward import config
    assert config.get("panel.remote") is True
    code, d, _ = panel.client.post("/api/password", {"clear": True})
    assert d["ok"] and not auth.password_set()
    assert config.get("panel.remote") is False


def test_properties_round_trip(panel):
    c = panel.client
    code, d, _ = c.get("/api/settings")
    assert d["props"]["motd"] == "A Minecraft Server"
    assert "rcon.password" not in d["props"]
    assert any(s["title"] == "Gameplay" for s in d["sections"])
    code, d, _ = c.post("/api/settings", {"props": {"motd": "Hello: friends!", "max-players": "12", "pvp": "false"}})
    assert d["ok"], d
    text = (panel.home.server / "server.properties").read_text()
    assert "max-players=12" in text and "pvp=false" in text
    assert text.startswith("#Minecraft server properties\n")
    assert "rcon.password=secret" in text
    code, d, _ = c.get("/api/settings")
    assert d["props"]["motd"] == "Hello: friends!" and d["props"]["max-players"] == "12"


def test_properties_are_checked(panel):
    c = panel.client
    before = (panel.home.server / "server.properties").read_text()
    for bad in ({"max-players": "lots"}, {"max-players": "0"}, {"difficulty": "nightmare"},
                {"rcon.password": "x"}, {"motd": "two\nlines"}, {"bad key": "x"}):
        code, d, _ = c.post("/api/settings", {"props": {"motd": "changed", **bad}})
        assert d["ok"] is False, bad
    assert (panel.home.server / "server.properties").read_text() == before


def test_steward_settings(panel):
    from steward import config
    c = panel.client
    code, d, _ = c.get("/api/settings")
    assert d["steward"]["bridge.guard"] == "off"
    assert d["steward"]["claude.model"] == "sonnet"
    code, d, _ = c.post("/api/settings", {"steward": {"bridge.guard": "soft", "bridge.wake_words": "claude, steward",
                                                      "schedule.nightly_restart": "4:30", "server.memory_gb": 6,
                                                      "schedule.warn_minutes": "1, 10 5"}})
    assert d["ok"], d
    s = config.load()
    assert s["bridge"]["guard"] == "soft"
    assert s["bridge"]["wake_words"] == ["claude", "steward"]
    assert s["schedule"]["nightly_restart"] == "04:30"
    assert s["schedule"]["warn_minutes"] == [10, 5, 1]
    assert s["servers"]["main"]["memory_gb"] == 6
    assert s["servers"]["main"]["dir"] == str(panel.home.server)
    for bad in ({"bridge.guard": "maybe"}, {"schedule.nightly_restart": "25:00"}, {"panel.remote": True},
                {"claude.max_parallel": 0}):
        code, d, _ = c.post("/api/settings", {"steward": bad})
        assert d["ok"] is False, bad
    assert config.load()["bridge"]["guard"] == "soft"


def test_server_controls(panel):
    c = panel.client
    code, d, _ = c.post("/api/server", {"action": "start"})
    assert d["ok"] and d["reply"] == "Starting the server."
    code, d, _ = c.post("/api/server", {"action": "restart", "warn_s": 10})
    assert d["ok"]
    code, d, _ = c.post("/api/server", {"action": "stop", "warn_s": 99999})
    assert d["ok"]
    assert panel.stubs.calls == ["start", ("restart", 10), ("stop", 600)]
    code, d, _ = c.post("/api/server", {"action": "explode"})
    assert d["ok"] is False


def test_missing_modules_give_a_clear_message(panel, monkeypatch):
    for name in ("steward.control.backup", "steward.journal", "steward.bridge.costs", "steward.install.jobs"):
        monkeypatch.setitem(sys.modules, name, None)
    for path in ("/api/backups", "/api/changes", "/api/costs", "/api/jobs?id=abc"):
        code, d, _ = panel.client.get(path)
        assert code == 200 and d["ok"] is False and d["unavailable"], path
        assert "isn't available" in d["error"]
    code, d, _ = panel.client.post("/api/backups", {"action": "make"})
    assert d["ok"] is False and d["unavailable"]


def test_backups_changes_activity_costs(panel, monkeypatch):
    backup = types.ModuleType("steward.control.backup")
    backup.list_backups = lambda: [{"id": "b1", "time": time.time(), "size_bytes": 1000, "kind": "hourly"}]
    made = []
    backup.make_backup = lambda reason="panel": made.append(reason) or "Backup made."
    backup.restore = lambda bid: made.append(("restore", bid)) or "Restored."
    journal = types.ModuleType("steward.journal")
    journal.list_runs = lambda n=50: [{"id": "r1", "ts": time.time(), "thread": "panel", "asker": "owner",
                                       "files": [{"path": "config/a.toml", "change": "modified"}]}]
    journal.undo = lambda rid: f"Undid {rid}."
    costs = types.ModuleType("steward.bridge.costs")
    costs.summary = lambda days=30: {"total": 1.5, "by_day": [{"day": "2026-12-17", "cost": 1.5, "answers": 3}],
                                     "recent": [{"ts": time.time(), "thread": "panel", "cost": 0.5, "steps": 4}]}
    monkeypatch.setitem(sys.modules, "steward.control.backup", backup)
    monkeypatch.setitem(sys.modules, "steward.journal", journal)
    monkeypatch.setitem(sys.modules, "steward.bridge.costs", costs)
    c = panel.client
    code, d, _ = c.get("/api/backups")
    assert d["ok"] and d["backups"][0]["id"] == "b1" and d["total"] == 1000
    code, d, _ = c.post("/api/backups", {"action": "make"})
    assert d["ok"] and made == ["panel"]
    code, d, _ = c.post("/api/backups", {"action": "restore", "id": "b1"})
    assert d["ok"] is False                     # needs the confirmation
    code, d, _ = c.post("/api/backups", {"action": "restore", "id": "b1", "confirm": True})
    assert d["ok"] and made[-1] == ("restore", "b1")
    code, d, _ = c.get("/api/changes")
    assert d["runs"][0]["files"][0]["path"] == "config/a.toml"
    code, d, _ = c.post("/api/changes", {"action": "undo", "id": "r1"})
    assert d["ok"] and d["reply"] == "Undid r1."
    code, d, _ = c.get("/api/costs?days=7")
    assert d["ok"] and d["total"] == 1.5
    from steward import actions, config
    actions.record("rcon", "time set day", "Set the time", config.instance())
    code, d, _ = c.get("/api/activity")
    assert d["ok"] and d["rows"][0]["what"] == "time set day"


def test_claude_chat(panel):
    c = panel.client
    code, d, _ = c.get("/api/claude")
    assert d["ok"] and d["running"] is False and "isn't running" in d["message"]
    code, d, _ = c.post("/api/claude", {"action": "ask", "text": "hello"})
    assert d["ok"] is False
    bridge = FakeBridge()
    panel.stubs.runtime.bridge = bridge
    code, d, _ = c.post("/api/claude", {"action": "ask", "text": "  what's lagging?  "})
    assert d["ok"]
    assert bridge.calls == [("ask", "what's lagging?")]
    code, d, _ = c.get("/api/claude")
    assert d["running"] and [h["role"] for h in d["history"]] == ["user", "claude"]
    assert d["status"]["running"] and d["status"]["model"] == "sonnet"
    c.post("/api/claude", {"action": "stop"})
    c.post("/api/claude", {"action": "forget"})
    assert bridge.calls[-2:] == [("stop",), ("forget",)]
    code, d, _ = c.post("/api/claude", {"action": "ask", "text": "   "})
    assert d["ok"] is False


def test_player_actions_go_over_rcon_and_are_logged(panel, monkeypatch):
    from steward import rcon
    sent = []
    monkeypatch.setattr(rcon, "run", lambda cmd, inst=None, log=False: sent.append((cmd, log)) or "ok")
    c = panel.client
    for action in ("op", "deop", "pardon", "whitelist_add", "whitelist_remove"):
        code, d, _ = c.post("/api/player", {"name": "Alex_1", "action": action})
        assert d["ok"], action
    c.post("/api/player", {"name": "Alex_1", "action": "kick", "arg": "bye\nop Steve"})
    c.post("/api/player", {"name": "Alex_1", "action": "ban"})
    assert [s[0] for s in sent] == ["op Alex_1", "deop Alex_1", "pardon Alex_1", "whitelist add Alex_1",
                                    "whitelist remove Alex_1", "kick Alex_1 bye op Steve",
                                    "ban Alex_1 Banned from the control panel"]
    assert all(log for _, log in sent)
    for bad in ("Alex; stop", "a b", "", "x" * 17, "Alex\nstop"):
        code, d, _ = c.post("/api/player", {"name": bad, "action": "op"})
        assert d["ok"] is False, bad
    code, d, _ = c.post("/api/player", {"name": "Alex", "action": "stop"})
    assert d["ok"] is False


def test_players_lists(panel):
    import json
    s = panel.home.server
    (s / "ops.json").write_text(json.dumps([{"uuid": "u1", "name": "Alex", "level": 4}]))
    (s / "whitelist.json").write_text(json.dumps([{"uuid": "u1", "name": "Alex"}, {"uuid": "u2", "name": "Sam"}]))
    (s / "banned-players.json").write_text(json.dumps([{"uuid": "u3", "name": "Griefer"}]))
    (s / "usercache.json").write_text(json.dumps([{"uuid": "u1", "name": "Alex"}]))
    os.makedirs(s / "world" / "stats")
    (s / "world" / "stats" / "u1.json").write_text(json.dumps({"stats": {"minecraft:custom": {"minecraft:play_time": 72000}}}))
    code, d, _ = panel.client.get("/api/players")
    assert d["running"] is False and d["online"] == []
    assert d["ops"] == ["Alex"] and d["whitelist"] == ["Alex", "Sam"] and d["banned"] == ["Griefer"]
    assert d["known"] == [{"name": "Alex", "playtime": 72000, "online": False, "op": True}]


def test_console_merges_sent_chat(panel):
    import json
    s = panel.home.server
    (s / "logs").mkdir()
    now = time.localtime()
    clock = time.strftime("%H:%M:%S", now)
    stamp = time.strftime("%d%b%Y", now)
    (s / "logs" / "latest.log").write_text(
        f"[{stamp} {clock}.123] [Server thread/INFO] [net.minecraft.server.MinecraftServer/]: <Alex> hi claude\n"
        f"[{clock}] [Server thread/WARN]: Can't keep up!\n"
        f"[{clock}] [Server thread/INFO]: Alex joined the game\n"
        "\tat some.Stack(Trace.java:1)\n", encoding="utf-8")
    from steward import config
    inst = config.instance()
    os.makedirs(inst.data_dir, exist_ok=True)
    with open(inst.data("chat_sent.jsonl"), "w", encoding="utf-8") as f:
        f.write(json.dumps({"ts": time.time(), "to": "@a", "by": "Claude", "lines": ["Hello Alex!"]}) + "\n")
    code, d, _ = panel.client.get("/api/log")
    lines = d["lines"]
    kinds = {l["msg"]: (l["kind"], l["lvl"]) for l in lines}
    assert kinds["<Alex> hi claude"] == ("chat", "INFO")
    assert kinds["Can't keep up!"] == ("", "WARN")
    assert kinds["Alex joined the game"] == ("join", "INFO")
    assert kinds["\tat some.Stack(Trace.java:1)"][1] == "TRACE"
    assert kinds["Hello Alex!"][0] == "claude"
    cursor = d["cursor"]
    with open(s / "logs" / "latest.log", "a", encoding="utf-8") as f:
        f.write(f"[{clock}] [Server thread/INFO]: <Sam> later\n")
    code, d, _ = panel.client.get("/api/log?cursor=" + cursor)
    assert [l["msg"] for l in d["lines"]] == ["<Sam> later"]


def test_setup_state_and_eula(panel, monkeypatch):
    c = panel.client
    code, d, _ = c.get("/api/setup")
    assert d["needed"] and not d["eula"] and not d["installed"]
    assert d["eula_url"].startswith("https://")
    eula = types.ModuleType("steward.install.eula")
    eula.EULA_URL = "https://www.minecraft.net/en-us/eula"
    accepted = []
    eula.accepted = lambda inst: bool(accepted)
    eula.accept = lambda inst: accepted.append(inst.server_dir)
    monkeypatch.setitem(sys.modules, "steward.install.eula", eula)
    code, d, _ = c.post("/api/setup", {"action": "accept_eula"})
    assert d["ok"] is False and not accepted                     # the box wasn't ticked
    code, d, _ = c.post("/api/setup", {"action": "install", "kind": "pack", "spec": {"source": "modrinth", "id": "x"}})
    assert d["ok"] is False and "EULA" in d["error"]
    code, d, _ = c.post("/api/setup", {"action": "accept_eula", "accept": True})
    assert d["ok"] and accepted == [str(panel.home.server)]
    jobs = types.ModuleType("steward.install.jobs")
    started = []
    jobs.start = lambda kind, spec: started.append((kind, spec)) or "job-1"
    jobs.status = lambda jid: {"state": "running", "step": "Downloading mods", "progress": 0.4, "log": ["a"]}
    monkeypatch.setitem(sys.modules, "steward.install.jobs", jobs)
    code, d, _ = c.post("/api/setup", {"action": "install", "kind": "pack",
                                       "spec": {"source": "modrinth", "id": "x", "version": "v1", "evil": {"a": 1}}})
    assert d["ok"] and d["job"] == "job-1"
    assert started == [("pack", {"source": "modrinth", "id": "x", "version": "v1"})]
    code, d, _ = c.get("/api/jobs?id=job-1")
    assert d["state"] == "running" and d["progress"] == 0.4
    code, d, _ = c.get("/api/jobs?id=../../x%20y")
    assert d["ok"] is False


def test_api_key_is_checked_before_saving(panel, monkeypatch):
    cs = types.ModuleType("steward.install.claude_setup")
    saved = []
    cs.status = lambda: {"installed": True, "path": "/x/claude", "version": "2", "auth": "api_key",
                         "api_key_set": bool(saved), "logged_in": None}
    cs.set_api_key = lambda k: saved.append(k)
    cs.clear_api_key = lambda: saved.clear()
    cs.login_help = lambda: "run claude"
    cs.check = lambda: {"ok": True, "detail": "fine"}
    monkeypatch.setitem(sys.modules, "steward.install.claude_setup", cs)
    c = panel.client
    code, d, _ = c.post("/api/setup", {"action": "set_key", "key": "not a key"})
    assert d["ok"] is False and not saved
    code, d, _ = c.post("/api/setup", {"action": "set_key", "key": "sk-ant-api03-" + "a" * 40})
    assert d["ok"] and d["status"]["api_key_set"]
    code, d, _ = c.get("/api/setup")
    assert d["claude"]["api_key_set"] and d["login_help"] == "run claude"


def test_https_with_a_self_signed_certificate(home, stubs):
    if not shutil.which("openssl"):
        pytest.skip("no openssl here")
    from steward import config
    from steward.panel import tls
    config.update({"panel": {"https": True}})
    stop, t = start_panel()
    try:
        wait_up(home.port)
        wait_up(home.https_port)
        code, d, _ = Client(home.https_port, https=True).get("/api/state")
        assert code == 200 and d["status"] == "offline"
        cert, key = tls.paths()
        assert os.path.exists(cert) and os.path.exists(key)
        if os.name != "nt":
            assert oct(os.stat(key).st_mode & 0o777) == "0o600"
        code, d, _ = Client(home.port).get("/api/hosting")
        assert d["tls"]["running"] and d["tls"]["self_signed"]
    finally:
        stop.set()
        t.join(5)


def test_https_off_without_openssl(home, stubs, monkeypatch):
    from steward import config
    from steward.panel import server, tls
    monkeypatch.setattr(tls.shutil, "which", lambda name: None)
    monkeypatch.setattr(tls, "find_openssl", lambda: None)       # Windows also looks in Git's folder
    config.update({"panel": {"https": True}})
    servers = server.make_servers()
    try:
        assert len(servers) == 1
        assert not tls.STATUS["running"] and "openssl" in tls.STATUS["reason"]
    finally:
        for s in servers:
            s.server_close()


def test_window_starts_steward_when_the_panel_is_down(home, monkeypatch):
    from steward.panel import window
    calls = []
    state = {"up": False}
    monkeypatch.setattr(window, "answering", lambda timeout=1.0: state["up"])
    monkeypatch.setattr(window, "start_background", lambda: calls.append("start") or state.update(up=True))
    monkeypatch.setattr(window, "open_window", lambda target=None: calls.append(target) or "window")
    assert window.main([]) == 0
    assert calls == ["start", f"http://127.0.0.1:{home.port}/"]
    calls.clear()
    assert window.main(["--setup"]) == 0
    assert calls == [f"http://127.0.0.1:{home.port}/#setup"]


def test_window_uses_an_app_mode_browser(home, monkeypatch):
    from steward.panel import window
    launched = []
    monkeypatch.setattr(window, "find_browser", lambda: "/usr/bin/chromium")
    monkeypatch.setattr(window.subprocess, "Popen", lambda args, **kw: launched.append(args))
    assert window.open_window("http://127.0.0.1:1/") == "window"
    args = launched[0]
    assert "--app=http://127.0.0.1:1/" in args
    assert any(a.startswith("--user-data-dir=") and "panel-window" in a for a in args)


def test_restart_steward_from_the_panel(panel):
    from steward import daemon
    code, d, _ = panel.client.post("/api/hosting", {"restart_steward": True})
    assert code == 200 and d["ok"] and "Restarting Steward" in d["note"]
    with open(daemon.request_file(), encoding="utf-8") as f:
        assert f.read() == "restart"
