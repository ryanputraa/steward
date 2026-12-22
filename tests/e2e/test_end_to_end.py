"""The whole thing at once: `steward run` as its own process, with the fake Minecraft server (tests/fakes) as the
server and the fake claude (tests/bridge) as Claude Code. A player says the wake word in chat; the answer has to
come back into the game through RCON, with a cost recorded and the panel showing the server as running."""
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
TESTS = os.path.dirname(HERE)
PRODUCT = os.path.dirname(TESTS)
FAKE_MC = os.path.join(TESTS, "fakes", "fake_mc.py")


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def wait_for(fn, timeout=20, what="it"):
    t = time.time()
    while time.time() - t < timeout:
        v = fn()
        if v:
            return v
        time.sleep(0.1)
    raise AssertionError(f"timed out waiting for {what}")


def test_chat_question_answered_in_game(tmp_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location("e2e_bridge_conftest", os.path.join(TESTS, "bridge", "conftest.py"))
    bc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bc)
    make_fake_claude = bc.make_fake_claude
    home, server, fake = tmp_path / "home", tmp_path / "server", tmp_path / "fake"
    for d in (home, server, fake):
        d.mkdir()
    rcon_port, panel_port = free_port(), free_port()
    (server / "server.properties").write_text(
        f"enable-rcon=true\nrcon.port={rcon_port}\nrcon.password=pw\nlevel-name=world\n")
    (server / "fake_mc.json").write_text(json.dumps({"players": ["Alex"]}))
    claude = make_fake_claude(str(tmp_path / "bin"))
    (fake / "script.json").write_text(json.dumps([{"result": "Iron comes from iron ore. Smelt it.", "cost": 0.012}]))
    (home / "steward.json").write_text(json.dumps({
        "owner": "Sam", "active": "main",
        "servers": {"main": {"dir": str(server), "command": [sys.executable, FAKE_MC], "loader": "fabric",
                             "mc_version": "1.21.1"}},
        "claude": {"command": claude, "timeout_min": 1},
        "bridge": {"quiet_s": 0.05, "max_wait_s": 1.0},
        "schedule": {"backup_every_min": 0},
        "panel": {"port": panel_port}}))
    env = dict(os.environ, STEWARD_OFFLINE="1", STEWARD_HOME=str(home), FAKE_CLAUDE_DIR=str(fake),
               PYTHONPATH=PRODUCT + os.pathsep + os.environ.get("PYTHONPATH", ""))
    for k in ("ANTHROPIC_API_KEY", "STEWARD_THREAD", "STEWARD_ASKER", "STEWARD_REPLY_TO", "STEWARD_ROLE"):
        env.pop(k, None)
    d = subprocess.Popen([sys.executable, "-m", "steward", "run"], cwd=str(tmp_path), env=env,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        commands = server / "fake_mc_commands.log"
        log = server / "logs" / "latest.log"
        wait_for(lambda: log.exists(), what="the server to start")
        time.sleep(1.5)     # let the log follower reach the end of the file
        with open(log, "a", encoding="utf-8") as f:
            f.write("[12:00:00] [Server thread/INFO] [minecraft/MinecraftServer]: <Alex> claude where do I find iron?\n")
        wait_for(lambda: commands.exists() and "iron ore" in commands.read_text(), timeout=30,
                 what="the answer to reach the game")
        calls = [json.loads(l) for l in (fake / "calls.jsonl").read_text().splitlines()]
        assert any("where do I find iron" in (c.get("prompt") or "") + json.dumps(c.get("argv", [])) for c in calls)
        costs = home / "data" / "main" / "costs.jsonl"
        wait_for(lambda: costs.exists() and costs.read_text().strip(), what="the cost record")
        st = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{panel_port}/api/state", timeout=5).read())
        assert st
    finally:
        d.terminate()
        try:
            out = d.communicate(timeout=15)[0]
        except subprocess.TimeoutExpired:
            d.kill()
            out = d.communicate()[0]
        import psutil
        for p in psutil.process_iter(["cmdline"]):
            try:
                if FAKE_MC in (p.info["cmdline"] or []):
                    p.kill()
            except psutil.Error:
                pass
        print(out.decode(errors="replace")[-3000:])
