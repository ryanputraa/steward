import time

from steward import config, server
from steward.control import watchdog
from steward.control.watchdog import Watchdog, crash_summary
from steward.daemon import LogFollower


def run_until(w, cond, follower=None, timeout=15):
    t = time.time()
    while time.time() - t < timeout:
        if follower:
            for line in follower.poll():
                w.on_log_line(line)
        w.tick()
        if cond():
            return True
        time.sleep(0.03)
    raise AssertionError("timed out")


def test_crash_restarts_three_times_then_notifies(fake_mc, home):
    fake_mc.control(crash_after_s=0.3)
    notes, starts = [], []

    def start(inst):
        starts.append(time.time())
        return server.start(inst)

    w = Watchdog(home.inst, notify=lambda k, t: notes.append((k, t)), start=start)
    fake_mc.start()
    run_until(w, lambda: notes)
    assert len(starts) == 3                            # schedule.crash_restarts in schedule.crash_window_min
    kind, text = notes[0]
    assert kind == "crash"
    assert "not restarted" in text and "3 times" in text
    assert "Exception in server tick loop" in text      # the crash summary: first lines...
    assert "Suspected Mods" in text and "coolmod" in text   # ...and the suspected mods
    assert len([e for e in w.events if e["kind"] == "crash"]) == 4
    fake_mc.wait_gone()


def test_crash_after_window_counts_again(home):
    now = [1000.0]
    w = Watchdog(home.inst, clock=lambda: now[0], start=lambda inst: None)
    for _ in range(3):
        w.on_crash()
    assert len(w.restarts) == 3
    now[0] += 31 * 60
    notes = []
    w.notify_fn = lambda k, t: notes.append(k)
    w.on_crash()
    assert not notes and len(w.restarts) == 1


def test_hung_after_crash_is_killed(fake_mc, home, monkeypatch):
    monkeypatch.setattr(watchdog, "HUNG_AFTER_CRASH", 0.3)
    config.set_value("schedule.auto_restart_on_crash", False)
    fake_mc.control(crash_after_s=0.2, crash_hang=True)
    notes = []
    w = Watchdog(home.inst, notify=lambda k, t: notes.append((k, t)))
    follower = LogFollower(home.inst.log_file)
    follower.poll()                                     # no log yet: the follower reads the new one from its start
    proc = fake_mc.start()
    run_until(w, lambda: notes, follower)
    assert not server.alive(proc)
    kind, text = notes[0]
    assert kind == "crash" and "hung instead of exiting" in text and "not restarted" in text


def test_vanished_process_is_a_crash_and_restarts(fake_mc, home):
    fake_mc.control(die_after_s=0.3)
    starts = []
    w = Watchdog(home.inst, start=lambda inst: starts.append(1))
    fake_mc.start()
    run_until(w, lambda: starts)
    assert "no crash report" in w.events[-1]["text"]


def test_intentional_stop_is_not_a_crash(fake_mc, home):
    starts, notes = [], []
    w = Watchdog(home.inst, notify=lambda k, t: notes.append(k), start=lambda inst: starts.append(1))
    proc = fake_mc.start()
    fake_mc.wait_up()
    w.tick()
    server.mark_intentional_stop(home.inst)
    server.kill(proc)
    run_until(w, lambda: w.events)
    assert not starts and not notes
    assert w.events[-1]["kind"] == "stopped"


def test_log_lines_lag_and_errors(home):
    notes = []
    w = Watchdog(home.inst, notify=lambda k, t: notes.append(k))
    w.started_at = -1e9
    lag = "[12:00:00] [Server thread/WARN] [minecraft/MinecraftServer]: Can't keep up! Is the server overloaded? " \
          "Running {}ms or {} ticks behind"
    w.on_log_line(lag.format(2500, 50))
    assert not notes
    w.on_log_line(lag.format(12000, 240))
    assert notes == ["lag"]
    for i in range(5):
        w.on_log_line(f"[12:00:0{i}] [Server thread/ERROR] [minecraft/Something]: something broke {i}")
    assert notes == ["lag", "errors"]
    w.on_log_line("[12:00:09] [Server thread/INFO] [minecraft/MinecraftServer]: Stopping server")
    assert w.saw_stopping


def test_crash_summary_picks_head_and_suspects():
    from fake_mc import DEFAULT_CRASH
    s = crash_summary(DEFAULT_CRASH)
    assert s.splitlines()[0] == "---- Minecraft Crash Report ----"
    assert "NullPointerException" in s and "Who set us up" not in s
    assert "Suspected Mods:" in s and "Cool Mod (coolmod)" in s
    assert "Minecraft Version" not in s
