import json
import os
import time

from steward import server
from steward.control import commands, plan, restart


def test_restart_when_empty_skips_warning_saves_stops_starts(fake_mc, home):
    fake_mc.start()
    first = fake_mc.wait_up()
    plan.need(home.inst, "a config change")
    out = []
    t = time.time()
    assert restart.restart(home.inst, warn_s=30, reason="test", log=out.append)
    assert time.time() - t < 8                       # no 30 second warning with nobody on
    assert "Nobody is online, so no warning." in out
    cmds = fake_mc.commands()
    assert not any(c.startswith("tellraw") for c in cmds)
    assert cmds.index("save-all flush") < cmds.index("stop")
    now = server.find(home.inst)
    assert now is not None and now.pid != first.pid
    assert plan.load(home.inst).get("needed") is None      # any restart clears "restart needed"
    assert not os.path.exists(home.inst.data("restart.lock"))


def test_restart_warns_players_first(fake_mc, home, monkeypatch):
    fake_mc.control(players=["Alex"])
    fake_mc.start()
    fake_mc.wait_up()
    slept = []
    monkeypatch.setattr(restart, "_sleep", lambda s: slept.append(s))
    assert restart.restart(home.inst, warn_s=70, log=lambda m: None)
    cmds = fake_mc.commands()
    tells = [c for c in cmds if c.startswith("tellraw")]
    # 70 s: a warning at the start, at 1 minute (schedule.warn_minutes) and at 10 seconds
    assert len(tells) == 3
    texts = [json.loads(c.split(" ", 2)[2])[1]["text"] for c in tells]
    assert texts[0].startswith("Restarting in 70 seconds") and "1 minute" in texts[1] and "10 seconds" in texts[2]
    assert cmds.index(tells[-1]) < cmds.index("save-all flush") < cmds.index("stop")
    assert sum(slept) >= 59


def test_hung_stop_is_detected_and_killed(fake_mc, home):
    fake_mc.control(hang_on_stop=True)
    fake_mc.start()
    proc = fake_mc.wait_up()
    out = []
    assert restart.stop(home.inst, warn_s=0, log=out.append)
    assert not server.alive(proc)
    assert any("hung" in m for m in out)
    assert "Server stopped." in out
    assert server.find(home.inst) is None


def test_second_restart_is_refused(home):
    with open(home.inst.data("restart.lock"), "w") as f:
        json.dump({"pid": os.getpid(), "what": "restart", "since": time.time()}, f)
    out = []
    assert restart.restart(home.inst, warn_s=0, log=out.append) is False
    assert "already in progress" in out[0]
    assert "already in progress" in commands.restart_server(0)
    os.remove(home.inst.data("restart.lock"))
    assert restart.running_action(home.inst) is None


def test_stale_lock_from_a_dead_process_is_ignored(home):
    with open(home.inst.data("restart.lock"), "w") as f:
        json.dump({"pid": 99999999, "what": "restart", "since": time.time()}, f)
    assert restart.running_action(home.inst) is None


def test_commands_status_and_start_stop(fake_mc, home):
    st = commands.status()
    assert set(st) >= {"running", "uptime_s", "players", "loader", "mc_version", "pack_name", "memory_gb", "rcon_ok"}
    assert st["running"] is False
    assert "Starting" in commands.start_server()
    fake_mc.wait_up()
    st = commands.status()
    assert st["running"] and st["rcon_ok"] and st["players"] == []
    assert "already running" in commands.start_server()
    msg = commands.stop_server(0)
    assert "Stopping" in msg
    fake_mc.wait_gone()
    commands._threads["main"].join(10)
    assert commands.status()["running"] is False


def test_settings_set_parses_json(home, capsys):
    from steward import config
    assert commands.settings(["set", "schedule.crash_restarts", "5"]) == 0
    assert commands.settings(["set", "schedule.nightly_restart", "05:30"]) == 0
    assert commands.settings(["set", "bridge.wake_words", '["claude", "steward"]']) == 0
    s = config.load()
    assert s["schedule"]["crash_restarts"] == 5
    assert s["schedule"]["nightly_restart"] == "05:30"
    assert s["bridge"]["wake_words"] == ["claude", "steward"]
    capsys.readouterr()
    assert commands.settings(["get", "schedule.crash_restarts"]) == 0
    assert capsys.readouterr().out.strip() == "5"
