import os
import stat
import sys

import pytest

from fakes import progs
from steward import config, props
from steward.install import claude_setup, eula, java, jobs, keys

def run(kind, spec):
    jid = jobs.start(kind, spec)
    return jid, jobs.wait(jid, 30)


def test_loader_job_installs_configures_and_leaves_the_eula_alone(vanilla_net, home):
    jid, st = run("loader", {"loader": "vanilla", "mc_version": "1.21.1", "loader_version": ""})
    assert st["state"] == "done", st
    assert st["progress"] == 1.0 and st["log"]
    assert "EULA" in st["step"]                                   # tells the user what's left
    s = config.load()
    name = s["active"]
    srv = s["servers"][name]["dir"]
    assert srv == os.path.join(str(home), "servers", "main")      # the active server's empty folder
    assert s["servers"][name]["loader"] == "vanilla" and s["servers"][name]["memory_gb"] >= 2
    p = props.read(os.path.join(srv, "server.properties"))
    assert p["online-mode"] == "true" and p["white-list"] == "true" and p["enforce-whitelist"] == "true"
    assert p["enable-rcon"] == "true" and len(p["rcon.password"]) >= 24 and p["rcon.port"] == "25575"
    assert "spawn-protection" not in p                            # left to Minecraft's default
    assert not os.path.exists(os.path.join(srv, "eula.txt"))
    assert not os.path.exists(os.path.join(srv, jobs.MARKER))
    assert os.path.exists(os.path.join(str(home), "logs", "install", jid + ".json"))


def test_accepted_eula_stays_and_second_install_gets_its_own_folder(vanilla_net, home):
    first = os.path.join(str(home), "servers", "main")
    eula.accept(first)                                            # the user, in the wizard, before installing
    before = open(os.path.join(first, "eula.txt")).read()
    _, st = run("loader", {"loader": "vanilla", "mc_version": "1.21.1"})
    assert st["state"] == "done"
    assert open(os.path.join(first, "eula.txt")).read() == before
    # install again: the installed server is never overwritten
    props.write(os.path.join(first, "server.properties"), {"spawn-protection": 0})
    _, st = run("loader", {"loader": "vanilla", "mc_version": "1.21.1"})
    assert st["state"] == "done"
    s = config.load()
    assert s["active"] == "vanilla-1-21-1"
    second = s["servers"]["vanilla-1-21-1"]["dir"]
    assert second == os.path.join(str(home), "servers", "vanilla-1-21-1")
    assert not eula.accepted(second)
    assert props.read(os.path.join(first, "server.properties"))["spawn-protection"] == "0"


def test_existing_spawn_protection_kept(vanilla_net, home):
    srv = os.path.join(str(home), "servers", "main")
    os.makedirs(srv)
    jobs.configure("main", srv, {"launch": ["-jar", "server.jar"], "loader": "vanilla"})
    props.write(os.path.join(srv, "server.properties"), {"spawn-protection": 4, "online-mode": False})
    jobs.secure_properties(os.path.join(srv, "server.properties"))
    p = props.read(os.path.join(srv, "server.properties"))
    assert p["spawn-protection"] == "4" and p["online-mode"] == "true"


def test_failed_job_reports_plainly(fakenet, home, monkeypatch):
    monkeypatch.setattr(java, "ensure", lambda major, progress=None: "/fake/java")
    _, st = run("loader", {"loader": "fabric", "mc_version": "1.21.1"})
    assert st["state"] == "failed"
    assert "meta.fabricmc.net" in st["step"]
    # the half-made folder is reused next time
    assert os.path.exists(os.path.join(str(home), "servers", "main", jobs.MARKER))
    assert jobs.target("x") == ("main", os.path.join(str(home), "servers", "main"))


def test_bad_specs_and_unknown_jobs(home):
    from steward.install.net import UserError
    with pytest.raises(UserError):
        jobs.start("loader", {"loader": "bukkit", "mc_version": "1.21.1"})
    with pytest.raises(UserError):
        jobs.start("pack", {"source": "elsewhere", "id": "x"})
    with pytest.raises(UserError):
        jobs.start("java", {"major": "../../x"})
    assert jobs.status("nope-1")["state"] == "failed"


def test_java_job_progress(fakenet, home, monkeypatch):
    def fake_install(major, progress=None):
        progress(0.5, "halfway")
        return "/x/java"
    monkeypatch.setattr(java, "find", lambda major: None)
    monkeypatch.setattr(java, "install", fake_install)
    _, st = run("java", {"major": "21"})
    assert st["state"] == "done" and "halfway" in st["log"] and st["result"]["java"] == "/x/java"


def test_one_server_install_at_a_time(vanilla_net, home, monkeypatch):
    import threading
    gate = threading.Event()
    orig = jobs._run_loader
    monkeypatch.setattr(jobs, "_run_loader", lambda job, spec: gate.wait(10) and orig(job, spec))
    a = jobs.start("loader", {"loader": "vanilla", "mc_version": "1.21.1"})
    b = jobs.start("pack", {"source": "modrinth", "id": "abc"})
    assert a == b
    gate.set()
    assert jobs.wait(a, 30)["state"] == "done"


# ---------- Claude setup ----------
FAKE_CLAUDE = """import os, sys
if sys.argv[1:2] == ["--version"]:
    print("2.1.3 (Claude Code)")
    raise SystemExit(0)
if os.environ.get("ANTHROPIC_API_KEY"):
    print('{"type":"result","subtype":"success","is_error":false,"result":"OK (key)","total_cost_usd":0.001}')
    raise SystemExit(0)
print('{"type":"result","subtype":"success","is_error":true,"result":"Invalid API key \\\\u00b7 Please run /login"}')
raise SystemExit(1)
"""


@pytest.fixture
def fake_claude(home, tmp_path, monkeypatch):
    bin_ = tmp_path / "bin"
    c = progs.make_program(str(bin_), "claude", FAKE_CLAUDE)
    rest = os.environ["PATH"] if os.name == "nt" else "/usr/bin:/bin"     # Windows: keep Git on PATH
    monkeypatch.setenv("PATH", str(bin_) + os.pathsep + rest)
    claude_setup._version_cache.clear()
    return c


def test_claude_status_with_fake_claude(fake_claude, home):
    st = claude_setup.status()
    assert os.path.normcase(st.pop("path")) == os.path.normcase(fake_claude)
    assert st == {"installed": True, "version": "2.1.3", "auth": "account",
                  "api_key_set": False, "logged_in": None if sys.platform == "darwin" else False,
                  "git_bash": True, "git_help": ""}
    os.makedirs(os.path.join(os.environ["HOME"], ".claude"))
    with open(os.path.join(os.environ["HOME"], ".claude", ".credentials.json"), "w") as f:
        f.write("{}")
    assert claude_setup.status()["logged_in"] is True


def test_claude_not_installed(home, monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    st = claude_setup.status()
    assert st["installed"] is False and st["path"] == ""
    assert claude_setup.check()["ok"] is False


@pytest.mark.skipif(sys.platform.startswith("win"), reason="file modes")
def test_api_key_is_owner_only_and_used_by_check(fake_claude, home):
    bad = claude_setup.check()
    assert bad["ok"] is False and "isn't logged in" in bad["detail"]
    claude_setup.set_api_key("sk-ant-api03-" + "x" * 40)
    p = keys.path("api_key")
    assert stat.S_IMODE(os.stat(p).st_mode) == 0o600
    assert stat.S_IMODE(os.stat(os.path.dirname(p)).st_mode) == 0o700
    st = claude_setup.status()
    assert st["auth"] == "api_key" and st["api_key_set"] is True
    assert config.get("claude.auth") == "api_key"
    good = claude_setup.check()
    assert good == {"ok": True, "detail": "Claude answered: OK (key)"}
    claude_setup.clear_api_key()
    assert not os.path.exists(p) and claude_setup.status()["auth"] == "account"
    assert config.get("claude.auth") == "account"


def test_api_key_rejects_junk(home):
    from steward.install.net import UserError
    with pytest.raises(UserError):
        claude_setup.set_api_key("not a key; rm -rf /")


def test_login_help_and_install_command():
    assert "claude" in claude_setup.login_help() and "API key" in claude_setup.login_help()
    cmd = claude_setup.install_command()
    if sys.platform.startswith("win"):
        assert "https://claude.ai/install.ps1" in cmd[-1]
    elif cmd:
        assert cmd[-1] == "curl -fsSL https://claude.ai/install.sh | bash"


def test_windows_without_git_bash_says_so(monkeypatch):
    monkeypatch.setattr(claude_setup.os, "name", "nt")
    monkeypatch.delenv("CLAUDE_CODE_GIT_BASH_PATH", raising=False)
    for k in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        monkeypatch.setenv(k, "/nonexistent")
    monkeypatch.setattr(claude_setup.shutil, "which", lambda name: None)
    assert claude_setup.git_bash() == ""
    monkeypatch.setattr(claude_setup, "find", lambda: "/x/claude")
    r = claude_setup.check()
    assert not r["ok"] and "Git for Windows" in r["detail"]
