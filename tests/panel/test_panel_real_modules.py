"""The panel against Steward's real modules, no stand-ins: server control, backups, the change journal, the
action log, costs, the installer's lists (with the internet calls replaced by fixtures), hosting, and a real
Bridge running the fake `claude` from tests/bridge, with a fake RCON server as the Minecraft server."""
import importlib.util
import json
import os
import sys
import threading
import time
import types

import pytest

from panel_helpers import Client, free_port, start_panel, wait_up

TESTS = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PRODUCT = os.path.dirname(TESTS)
OP_UUID = "0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0"


def _load(name, path):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


fake_rcon = _load("panel_real_fake_rcon", os.path.join(TESTS, "fakes", "fake_rcon.py"))
bridge_conftest = _load("panel_real_bridge_conftest", os.path.join(TESTS, "bridge", "conftest.py"))


def wait_for(fn, timeout=20.0, every=0.05):
    end = time.time() + timeout
    while time.time() < end:
        v = fn()
        if v:
            return v
        time.sleep(every)
    raise AssertionError("timed out")


@pytest.fixture
def real(tmp_path, monkeypatch):
    for name in ("steward.control", "steward.control.commands", "steward.runtime"):
        mod = sys.modules.get(name)
        if mod is not None and not getattr(mod, "__file__", None):
            monkeypatch.delitem(sys.modules, name)         # a stand-in left by another test
    home, server, fake_dir = tmp_path / "home", tmp_path / "server", tmp_path / "fake"
    for d in (home, server, fake_dir):
        d.mkdir()
    srv = fake_rcon.FakeRconServer(password="test").start()
    srv.players = ["Oppy"]
    claude = bridge_conftest.make_fake_claude(str(tmp_path / "bin"))
    port, https_port = free_port(), free_port()
    (home / "steward.json").write_text(json.dumps({
        "owner": "Sam", "active": "main",
        "servers": {"main": {"dir": str(server), "loader": "fabric", "mc_version": "1.21.1",
                             "pack": {"name": "Test Pack"}}},
        "panel": {"port": port, "https_port": https_port, "remote": False, "https": False},
        "claude": {"command": claude, "model": "sonnet", "timeout_min": 1, "max_parallel": 2},
        "bridge": {"quiet_s": 0.05, "max_wait_s": 1.0}}), encoding="utf-8")
    (server / "server.properties").write_text(
        f"motd=Test\nmax-players=20\ndifficulty=easy\nenable-rcon=true\nrcon.port={srv.port}\nrcon.password=test\n"
        "white-list=true\nonline-mode=true\nlevel-name=world\n", encoding="utf-8")
    (server / "eula.txt").write_text("eula=true\n", encoding="utf-8")
    (server / "fabric-server-launch.jar").write_bytes(b"PK")
    (server / "ops.json").write_text(json.dumps([{"uuid": OP_UUID, "name": "Oppy", "level": 4}]))
    (server / "usercache.json").write_text(json.dumps([{"name": "Oppy", "uuid": OP_UUID}]))
    (server / "whitelist.json").write_text(json.dumps([{"name": "Oppy", "uuid": OP_UUID}]))
    (server / "config").mkdir()
    (server / "config" / "mod.toml").write_text("speed = 1\n", encoding="utf-8")
    (server / "world").mkdir()
    (server / "world" / "level.dat").write_bytes(b"level")
    monkeypatch.setenv("STEWARD_HOME", str(home))
    monkeypatch.setenv("FAKE_CLAUDE_DIR", str(fake_dir))
    monkeypatch.setenv("PYTHONPATH", PRODUCT + os.pathsep + os.environ.get("PYTHONPATH", ""))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    for k in ("STEWARD_THREAD", "STEWARD_ASKER", "STEWARD_REPLY_TO", "STEWARD_ROLE"):
        monkeypatch.delenv(k, raising=False)
    from steward.panel import auth
    monkeypatch.setattr(auth, "ITERATIONS", 1000)
    auth.reset_failures()

    from steward import config, runtime
    from steward.bridge.service import Bridge
    b = Bridge(config.instance())
    b.post_tries, b.post_wait, b.retry_wait = 1, 0.0, 0.0
    b.indicator_on = False
    b.inbox_every = 0.0
    b.warm_up = lambda: None            # no search indexes to load here
    bridge_stop = threading.Event()
    b.start(bridge_stop)
    monkeypatch.setattr(runtime, "bridge", b)

    stop, t = start_panel()
    wait_up(port)

    def script(*steps):
        (fake_dir / "script.json").write_text(json.dumps(list(steps)))

    yield types.SimpleNamespace(client=Client(port), home=home, server=server, srv=srv, bridge=b, script=script,
                                fake=fake_dir)
    stop.set()
    t.join(5)
    bridge_stop.set()
    b.wait_idle(10)
    srv.stop()


def ok(r):
    code, body, _ = r
    assert code == 200, body
    assert isinstance(body, dict), body
    assert body.get("ok") is not False, body
    return body


# ---------- every GET ----------
def test_every_get_route_answers(real, monkeypatch):
    from steward.install import loaders, packs
    monkeypatch.setattr(packs, "search", lambda source, q, limit=20: [
        {"source": source, "id": "abc", "slug": "atm", "title": "All the Mods", "description": "big",
         "icon_url": "", "downloads": 5, "loaders": ["neoforge"], "mc_versions": ["1.21.1"], "url": "", "author": "a"}])
    monkeypatch.setattr(packs, "versions", lambda source, pid: [
        {"id": "v1", "name": "1.0", "mc_versions": ["1.21.1"], "loaders": ["neoforge"], "date": "", "type": "release",
         "server_pack": None}])
    monkeypatch.setattr(loaders, "mc_versions", lambda loader: ["1.21.1", "1.20.1"])
    monkeypatch.setattr(loaders, "loader_versions", lambda loader, mc: ["0.16.9"])
    c = real.client

    me = ok(c.get("/api/me"))
    assert me["authed"] and me["local"] and me["setup_needed"] is False

    st = ok(c.get("/api/state"))
    assert st["status"] == "offline" and st["notices"] == []
    assert st["loader"] == "fabric" and st["mc_version"] == "1.21.1" and st["pack_name"] == "Test Pack"
    assert st["claude"]["running"] is True and st["claude"]["busy"] is False
    assert st["claude"]["conversations"] == 0 and st["claude"]["last_error"] is None

    s = ok(c.get("/api/setup"))
    assert s["installed"] and s["eula"] and not s["needed"]
    assert s["claude"]["installed"] in (True, False) and "api_key_set" in s["claude"]
    assert s["curseforge_key"] == "not set"

    r = ok(c.get("/api/setup/packs?source=modrinth&q=atm"))
    assert r["results"][0]["title"] == "All the Mods"
    assert ok(c.get("/api/setup/versions?source=modrinth&id=abc"))["versions"][0]["id"] == "v1"
    assert ok(c.get("/api/setup/mc_versions?loader=fabric"))["versions"][0] == "1.21.1"
    assert ok(c.get("/api/setup/loader_versions?loader=fabric&mc=1.21.1"))["versions"] == ["0.16.9"]
    j = ok(c.get("/api/jobs?id=pack-1-abc"))
    assert j["state"] == "failed" and j["step"]

    p = ok(c.get("/api/players"))
    assert p["ops"] == ["Oppy"] and p["whitelist"] == ["Oppy"] and p["whitelist_on"] is True
    assert [k["name"] for k in p["known"]] == ["Oppy"]

    lg = ok(c.get("/api/log"))
    assert "cursor" in lg and isinstance(lg["lines"], list)

    cl = ok(c.get("/api/claude"))
    assert cl["running"] is True and cl["history"] == [] and cl["status"]["running"] is True

    se = ok(c.get("/api/settings"))
    assert se["props"]["motd"] == "Test" and "rcon.password" not in se["props"]
    assert "bridge.persona" in se["steward"]

    bk = ok(c.get("/api/backups"))
    assert bk["backups"] == [] and bk["total"] == 0
    assert ok(c.get("/api/changes"))["runs"] == []
    assert ok(c.get("/api/activity"))["rows"] == []
    co = ok(c.get("/api/costs?days=7"))
    assert co["total"] == 0 and co["by_day"] == [] and co["recent"] == []

    h = ok(c.get("/api/hosting"))
    assert h["status"] is not None, h.get("status_error")
    assert h["status"]["game_port"] == 25565 and "certificate" in h["status"]
    assert h["secrets"] == {"ddns_token": "not set", "curseforge_key": "not set"}
    assert h["lets_encrypt"]["terms_url"] == "https://letsencrypt.org/repository/"
    assert h["lets_encrypt"]["terms_accepted"] is False

    f = ok(c.get("/api/files"))
    assert any(e["name"] == "server.properties" for e in f["entries"])
    assert "motd=Test" in ok(c.get("/api/files/read?path=server.properties"))["text"]


def test_state_with_the_server_running(real, monkeypatch):
    import psutil

    from steward import server
    me = psutil.Process(os.getpid())
    monkeypatch.setattr(server, "find", lambda inst=None: me)
    st = ok(real.client.get("/api/state"))
    assert st["running"] is True and st["rcon_ok"] is True and st["status"] == "online"
    assert st["players"] == ["Oppy"]
    p = ok(real.client.get("/api/players"))
    assert p["running"] is True and p["online"][0]["name"] == "Oppy" and p["online"][0]["op"] is True


# ---------- Claude ----------
def test_claude_chat_history_costs_and_changes(real):
    target = str(real.server / "config" / "mod.toml")
    real.script({"result": "Made it faster.", "cost": 0.02, "write": {target: "speed = 2\n"}})
    c = real.client
    r = ok(c.post("/api/claude", {"action": "ask", "text": "Make the mod faster"}))
    assert r["reply"] == ""
    hist = wait_for(lambda: [h for h in ok(c.get("/api/claude"))["history"] if h["role"] != "user"])
    assert hist[0]["role"] == "assistant" and hist[0]["text"] == "Made it faster."
    all_hist = ok(c.get("/api/claude"))["history"]
    assert all_hist[0]["role"] == "user" and all_hist[0]["text"] == "Make the mod faster"
    assert all(isinstance(h["ts"], (int, float)) for h in all_hist)

    co = wait_for(lambda: ok(c.get("/api/costs"))["recent"])
    assert co[0]["cost"] == pytest.approx(0.02) and co[0]["thread"] == "panel"
    runs = wait_for(lambda: ok(c.get("/api/changes"))["runs"])
    assert runs[0]["files"][0]["path"] == "config/mod.toml" and runs[0]["files"][0]["change"] == "modified"
    assert runs[0]["thread"] == "panel"
    u = ok(c.post("/api/changes", {"action": "undo", "id": runs[0]["id"]}))
    assert u["reply"]
    assert (real.server / "config" / "mod.toml").read_text() == "speed = 1\n"

    st = ok(c.get("/api/state"))["claude"]
    assert st["last_error"] is None and st["conversations"] == 1
    assert ok(c.post("/api/claude", {"action": "stop"}))["reply"] in ("Stopped.", "Claude wasn't doing anything.")
    assert ok(c.post("/api/claude", {"action": "forget"}))["reply"].startswith("Claude starts fresh")
    assert c.post("/api/claude", {"action": "nope"})[1]["ok"] is False


def test_claude_not_logged_in_shows_on_status(real):
    real.script({"mode": "login"})
    c = real.client
    ok(c.post("/api/claude", {"action": "ask", "text": "hello"}))
    err = wait_for(lambda: [h for h in ok(c.get("/api/claude"))["history"] if h["role"] == "error"])
    assert "logged in" in err[0]["text"]
    st = wait_for(lambda: ok(c.get("/api/state"))["claude"].get("last_error"))
    assert st["kind"] == "login"
    assert "logged in" in st["text"] and "/login" in st["fix"]
    # a later answer that works clears it
    real.script({"result": "hi"})
    ok(c.post("/api/claude", {"action": "ask", "text": "again"}))
    wait_for(lambda: any(h["role"] == "assistant" for h in ok(c.get("/api/claude"))["history"]))
    assert wait_for(lambda: ok(c.get("/api/state"))["claude"]["last_error"] is None)


def test_claude_without_a_bridge(real, monkeypatch):
    from steward import runtime
    monkeypatch.setattr(runtime, "bridge", None)
    cl = ok(real.client.get("/api/claude"))
    assert cl["running"] is False and cl["message"]
    st = ok(real.client.get("/api/state"))["claude"]
    assert st["running"] is False and st["error"]
    _, body, _ = real.client.post("/api/claude", {"action": "ask", "text": "hi"})
    assert body["ok"] is False


# ---------- settings, players, backups, activity ----------
def test_settings_save(real):
    c = real.client
    r = ok(c.post("/api/settings", {"props": {"motd": "Hello there", "max-players": "10"},
                                    "steward": {"bridge.guard": "hard", "server.memory_gb": 6}}))
    assert set(r["changed"]) == {"motd", "max-players", "bridge.guard", "server.memory_gb"}
    se = ok(c.get("/api/settings"))
    assert se["props"]["motd"] == "Hello there" and se["steward"]["bridge.guard"] == "hard"
    assert se["steward"]["server.memory_gb"] == 6
    wait_for(lambda: ok(c.get("/api/state"))["claude"]["guard"] == "hard", timeout=5)   # the bridge re-reads each second
    _, bad, _ = c.post("/api/settings", {"props": {"max-players": "lots"}})
    assert bad["ok"] is False and bad["errors"]


def test_player_actions_go_through_rcon_and_show_in_activity(real):
    c = real.client
    assert ok(c.post("/api/player", {"name": "Steve", "action": "whitelist_add"}))
    assert ok(c.post("/api/player", {"name": "Steve", "action": "kick", "arg": "bye"}))
    assert ok(c.post("/api/player", {"name": "Steve", "action": "message", "arg": "hello"}))
    assert "whitelist add Steve" in real.srv.commands and "kick Steve bye" in real.srv.commands
    assert any(x.startswith("tellraw Steve ") for x in real.srv.commands)
    rows = ok(c.get("/api/activity"))["rows"]
    assert rows[0]["what"].startswith("tellraw Steve") and rows[-1]["what"] == "whitelist add Steve"
    assert all({"ts", "what", "asker", "thread", "kind"} <= set(r) for r in rows)
    assert ok(c.post("/api/command", {"command": "/list"}))["reply"].startswith("There are 1")
    _, bad, _ = c.post("/api/player", {"name": "no spaces", "action": "op"})
    assert bad["ok"] is False


def test_backups_make_list_restore(real):
    c = real.client
    r = ok(c.post("/api/backups", {"action": "make"}))
    assert "Backup" in r["reply"]
    rows = wait_for(lambda: ok(c.get("/api/backups"))["backups"])
    b = rows[0]
    assert {"id", "time", "size_bytes", "kind"} <= set(b) and b["size_bytes"] > 0
    assert ok(c.get("/api/backups"))["total"] >= b["size_bytes"]
    (real.server / "world" / "level.dat").write_bytes(b"changed")
    _, no, _ = c.post("/api/backups", {"action": "restore", "id": b["id"]})
    assert no["ok"] is False
    r = ok(c.post("/api/backups", {"action": "restore", "id": b["id"], "confirm": True}))
    assert r["reply"].startswith("Restored")
    assert (real.server / "world" / "level.dat").read_bytes() == b"level"


# ---------- setup and hosting secrets ----------
def test_curseforge_key_is_kept_secret(real, monkeypatch):
    c = real.client
    _, bad, _ = c.post("/api/setup", {"action": "set_curseforge_key", "key": "short"})
    assert bad["ok"] is False and "CurseForge" in bad["error"]
    key = "$2a$10$" + "A" * 40
    ok(c.post("/api/setup", {"action": "set_curseforge_key", "key": key}))
    s = ok(c.get("/api/setup"))
    assert s["curseforge_key"] == "set" and key not in json.dumps(s)
    assert key not in json.dumps(ok(c.get("/api/hosting")))
    from steward.install import packs
    assert packs.curseforge_key() == key
    ok(c.post("/api/setup", {"action": "clear_curseforge_key"}))
    assert ok(c.get("/api/setup"))["curseforge_key"] == "not set" and packs.curseforge_key() == ""


def test_curseforge_search_without_a_key_says_how_to_get_one(real):
    _, body, _ = real.client.get("/api/setup/packs?source=curseforge&q=atm")
    assert body["ok"] is False and "console.curseforge.com" in body["error"] and body.get("need_key") is True


def test_ddns_settings_and_token(real):
    c = real.client
    ok(c.post("/api/hosting", {"hosting": {"ddns": {"provider": "duckdns", "domain": "mine.duckdns.org",
                                                     "every_min": 10}}}))
    h = ok(c.get("/api/hosting"))
    assert h["hosting"]["ddns"] == {"provider": "duckdns", "domain": "mine.duckdns.org", "every_min": 10}
    assert h["secrets"]["ddns_token"] == "not set" and h["status"]["ddns"]["token"] == "missing"
    _, bad, _ = c.post("/api/hosting", {"ddns_token": "x y"})
    assert bad["ok"] is False
    token = "abcdef0123456789-token"
    ok(c.post("/api/hosting", {"ddns_token": token}))
    h = ok(c.get("/api/hosting"))
    assert h["secrets"]["ddns_token"] == "set" and h["status"]["ddns"]["token"] == "saved"
    assert token not in json.dumps(h)
    from steward import hosting
    assert hosting.ddns_token("duckdns") == token
    ok(c.post("/api/hosting", {"clear_ddns_token": True}))
    assert ok(c.get("/api/hosting"))["secrets"]["ddns_token"] == "not set"
    _, none, _ = c.post("/api/hosting", {"hosting": {"ddns": {"provider": ""}}, "ddns_token": token})
    assert none["ok"] is False


def test_lets_encrypt_needs_the_tick(real):
    c = real.client
    _, no, _ = c.post("/api/hosting", {"hosting": {"lets_encrypt": True}})
    assert no["ok"] is False and "Subscriber Agreement" in no["error"]
    from steward import config
    assert not config.get("hosting.lets_encrypt")
    _, no, _ = c.post("/api/hosting", {"accept_le_terms": "yes"})
    assert no["ok"] is False
    ok(c.post("/api/hosting", {"accept_le_terms": True}))
    h = ok(c.get("/api/hosting"))
    assert h["lets_encrypt"]["terms_accepted"] and config.get("hosting.lets_encrypt_terms_accepted")
    ok(c.post("/api/hosting", {"hosting": {"lets_encrypt": True}}))
    assert config.get("hosting.lets_encrypt") is True
    ok(c.post("/api/hosting", {"accept_le_terms": False}))
    assert not config.get("hosting.lets_encrypt_terms_accepted") and not config.get("hosting.lets_encrypt")


def test_user_errors_are_plain_words(real, monkeypatch):
    from steward.install import loaders, net
    def boom(loader):
        raise net.NetError("Couldn't reach meta.fabricmc.net. Check the internet connection.", status=503)
    monkeypatch.setattr(loaders, "mc_versions", boom)
    code, body, _ = real.client.get("/api/setup/mc_versions?loader=fabric")
    assert code == 200 and body == {"ok": False, "error": "Couldn't reach meta.fabricmc.net. Check the internet "
                                                          "connection."}
