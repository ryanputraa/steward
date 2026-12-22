"""A Steward home in a temp folder with one server, a fake Minecraft server process (tests/fakes/fake_mc.py) that
server.start launches in place of Java, and short timings everywhere."""
import json
import os
import socket
import sys
import time
import types

import pytest

FAKES = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "fakes")
if FAKES not in sys.path:
    sys.path.insert(0, FAKES)
FAKE_MC = os.path.join(FAKES, "fake_mc.py")


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    server_dir = tmp_path / "server"
    h.mkdir()
    server_dir.mkdir()
    port = free_port()
    (server_dir / "server.properties").write_text(
        f"level-name=world\nenable-rcon=true\nrcon.port={port}\nrcon.password=test\n", encoding="utf-8")
    (h / "steward.json").write_text(json.dumps({"active": "main", "servers": {"main": {"dir": str(server_dir)}}}),
                                    encoding="utf-8")
    monkeypatch.setenv("STEWARD_HOME", str(h))
    monkeypatch.delenv("STEWARD_ASKER", raising=False)
    monkeypatch.delenv("STEWARD_THREAD", raising=False)
    from steward import config
    inst = config.instance().ensure()
    return types.SimpleNamespace(home=h, server=server_dir, port=port, inst=inst, tmp=tmp_path)


@pytest.fixture
def fast(monkeypatch):
    from steward.control import restart, watchdog
    monkeypatch.setattr(restart, "STOP_WAIT", 1.0)
    monkeypatch.setattr(restart, "HANG_CHECK_S", 0.3)
    monkeypatch.setattr(restart, "START_WAIT", 10)
    monkeypatch.setattr(restart, "POLL", 0.05)
    monkeypatch.setattr(watchdog, "STARTUP_GRACE", 0)


class FakeMC:
    def __init__(self, home):
        self.home = home
        self.inst = home.inst

    def control(self, **kw):
        (self.home.server / "fake_mc.json").write_text(json.dumps(kw), encoding="utf-8")

    def commands(self):
        try:
            return (self.home.server / "fake_mc_commands.log").read_text(encoding="utf-8").splitlines()
        except OSError:
            return []

    def start(self):
        from steward import server
        return server.start(self.inst)

    def wait_up(self, timeout=10):
        from steward import rcon, server
        t = time.time()
        while time.time() - t < timeout:
            if server.find(self.inst) and rcon.available(self.inst):
                return server.find(self.inst)
            time.sleep(0.03)
        raise AssertionError("the fake server didn't come up")

    def wait_gone(self, timeout=10):
        from steward import server
        t = time.time()
        while time.time() - t < timeout:
            if not server.find(self.inst):
                return True
            time.sleep(0.03)
        raise AssertionError("the fake server didn't go away")


@pytest.fixture
def fake_mc(home, fast, monkeypatch):
    from steward import server
    monkeypatch.setattr(server, "command", lambda inst=None: [sys.executable, FAKE_MC])
    f = FakeMC(home)
    f.control()
    yield f
    import psutil
    for p in psutil.process_iter(["cmdline"]):
        try:
            if FAKE_MC in (p.info["cmdline"] or []) and os.path.samefile(p.cwd(), str(home.server)):
                p.kill()
                p.wait(5)
        except (psutil.Error, OSError):
            continue
