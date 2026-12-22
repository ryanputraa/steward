"""A Steward home with one server, a fake RCON server on a free port and a fake `claude` command.

The fake RCON and fake claude live in this folder; they're loaded under names of their own (bridge_fake_rcon) so
they can't clash with other test folders' helpers.
"""
import importlib.util
import json
import os
import shutil
import stat
import sys
import types

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
PRODUCT = os.path.dirname(os.path.dirname(HERE))
OP_UUID = "0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0"
GUEST_UUID = "11111111-2222-3333-4444-555555555555"


def _load(name):
    spec = importlib.util.spec_from_file_location("bridge_" + name, os.path.join(HERE, name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules["bridge_" + name] = mod
    spec.loader.exec_module(mod)
    return mod


fake_rcon = _load("fake_rcon")

_spec = importlib.util.spec_from_file_location("bridge_progs", os.path.join(os.path.dirname(HERE), "fakes", "progs.py"))
progs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(progs)


def make_fake_claude(folder, effort=True):
    """Copies fake_claude.py into folder as an executable `claude` (claude.exe on Windows) that runs with this
    Python. effort=False makes one whose --help doesn't list --effort (an older Claude Code)."""
    with open(os.path.join(HERE, "fake_claude.py"), encoding="utf-8") as f:
        body = f.read()
    if not effort:
        body = body.replace("  --effort <level>                      Effort level\n", "")
    return progs.make_program(folder, "claude", body)


@pytest.fixture
def srv():
    s = fake_rcon.FakeRcon("pw").start()
    s.online = ["Oppy", "Guesty"]
    s.uuids = {"Oppy": OP_UUID, "Guesty": GUEST_UUID}
    yield s
    s.stop()


@pytest.fixture
def env(tmp_path, monkeypatch, srv):
    home = tmp_path / "home"
    server = tmp_path / "server"
    fake_dir = tmp_path / "fake"
    for d in (home, server, fake_dir):
        d.mkdir()
    claude = make_fake_claude(str(tmp_path / "bin"))
    settings = {"owner": "Sam", "active": "main",
                "servers": {"main": {"dir": str(server), "loader": "neoforge", "mc_version": "1.21.1",
                                     "pack": {"name": "Test Pack"}}},
                "claude": {"command": claude, "model": "sonnet", "timeout_min": 1, "max_parallel": 3},
                "bridge": {"quiet_s": 0.05, "max_wait_s": 1.0, "window_s": 3.0, "window_max_s": 20.0}}
    (home / "steward.json").write_text(json.dumps(settings))
    (server / "server.properties").write_text(f"enable-rcon=true\nrcon.port={srv.port}\nrcon.password=pw\n"
                                              "level-name=world\n")
    (server / "ops.json").write_text(json.dumps([{"uuid": OP_UUID, "name": "Oppy", "level": 4}]))
    (server / "usercache.json").write_text(json.dumps([{"name": "Oppy", "uuid": OP_UUID},
                                                       {"name": "Guesty", "uuid": GUEST_UUID}]))
    monkeypatch.setenv("STEWARD_HOME", str(home))
    monkeypatch.setenv("FAKE_CLAUDE_DIR", str(fake_dir))
    monkeypatch.setenv("PYTHONPATH", PRODUCT + os.pathsep + os.environ.get("PYTHONPATH", ""))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    for k in ("STEWARD_THREAD", "STEWARD_ASKER", "STEWARD_REPLY_TO", "STEWARD_ROLE"):
        monkeypatch.delenv(k, raising=False)

    def script(*steps):
        (fake_dir / "script.json").write_text(json.dumps(list(steps)))

    def calls():
        p = fake_dir / "calls.jsonl"
        return [json.loads(l) for l in p.read_text().splitlines()] if p.exists() else []

    def update(**sections):
        s = json.loads((home / "steward.json").read_text())
        for k, v in sections.items():
            if isinstance(v, dict):
                s.setdefault(k, {}).update(v)
            else:
                s[k] = v
        (home / "steward.json").write_text(json.dumps(s))

    def bridge():
        from steward import config
        from steward.bridge.service import Bridge
        b = Bridge(config.instance())
        b.post_tries, b.post_wait, b.retry_wait = 1, 0.0, 0.0
        b.indicator_on = False
        b.inbox_every = 0.0
        return b

    def sent():
        p = home / "data" / "main" / "chat_sent.jsonl"
        return [json.loads(l) for l in p.read_text().splitlines()] if p.exists() else []

    return types.SimpleNamespace(home=home, server=server, fake=fake_dir, srv=srv, claude=claude, script=script,
                                 calls=calls, update=update, bridge=bridge, sent=sent, tmp=tmp_path)

