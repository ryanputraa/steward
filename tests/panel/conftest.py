"""A Steward home in a temp folder with one server, and the panel running on a free port in a thread.

The parts of Steward the panel calls that may not exist yet (server control, Claude's runtime) are stubbed in
sys.modules, so these tests only exercise the panel.
"""
import json
import sys
import types

import pytest

from panel_helpers import PROPS, Client, free_port, start_panel, wait_up


@pytest.fixture
def stubs(monkeypatch):
    """Stand-ins for the modules other parts of Steward provide."""
    calls = []
    commands = types.ModuleType("steward.control.commands")
    commands.status = lambda: {"running": False, "uptime_s": None, "players": [], "loader": "fabric",
                               "mc_version": "1.21.1", "pack_name": "", "memory_gb": 4, "rcon_ok": False}
    commands.start_server = lambda: calls.append("start") or "Starting the server."
    commands.stop_server = lambda warn_s=30: calls.append(("stop", warn_s)) or "Stopping."
    commands.restart_server = lambda warn_s=30: calls.append(("restart", warn_s)) or "Restarting."
    control = types.ModuleType("steward.control")
    control.commands = commands
    runtime = types.ModuleType("steward.runtime")
    runtime.bridge = None
    monkeypatch.setitem(sys.modules, "steward.control", control)
    monkeypatch.setitem(sys.modules, "steward.control.commands", commands)
    monkeypatch.setitem(sys.modules, "steward.runtime", runtime)
    return types.SimpleNamespace(calls=calls, commands=commands, runtime=runtime, control=control)


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    server = tmp_path / "server"
    h.mkdir()
    server.mkdir()
    (server / "server.properties").write_text(PROPS, encoding="utf-8")
    port, https_port = free_port(), free_port()
    (h / "steward.json").write_text(json.dumps({
        "active": "main", "servers": {"main": {"dir": str(server)}},
        "panel": {"port": port, "https_port": https_port, "remote": False, "https": False}}), encoding="utf-8")
    monkeypatch.setenv("STEWARD_HOME", str(h))
    from steward.panel import auth
    monkeypatch.setattr(auth, "ITERATIONS", 1000)
    auth.reset_failures()
    return types.SimpleNamespace(home=h, server=server, port=port, https_port=https_port, tmp=tmp_path)


@pytest.fixture
def panel(home, stubs):
    stop, t = start_panel()
    wait_up(home.port)
    client = Client(home.port)
    yield types.SimpleNamespace(client=client, home=home, stubs=stubs, port=home.port)
    stop.set()
    t.join(5)
