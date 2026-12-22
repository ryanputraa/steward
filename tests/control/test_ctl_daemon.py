import os
import subprocess
import sys

from steward import daemon, runtime
from steward.daemon import InstanceLock, LogFollower


def test_single_instance_lock(home, capsys):
    a = InstanceLock()
    assert a.acquire()
    assert a.holder() == os.getpid()
    b = InstanceLock()
    assert not b.acquire()                         # a second copy in this process
    assert daemon.main([]) == 1                    # steward run while one is running
    assert f"already running (process {os.getpid()})" in capsys.readouterr().out
    code = ("import sys; from steward.daemon import InstanceLock; sys.exit(0 if InstanceLock().acquire() else 3)")
    env = dict(os.environ, PYTHONPATH=os.path.dirname(os.path.dirname(daemon.__file__)))
    assert subprocess.run([sys.executable, "-c", code], env=env).returncode == 3    # another process
    a.release()
    assert b.acquire()
    b.release()


def test_log_follower_reads_new_lines_across_rotation(tmp_path):
    log = tmp_path / "latest.log"
    log.write_text("old line\n")
    f = LogFollower(str(log))
    assert f.poll() == []                          # starts at the end
    with open(log, "a") as fh:
        fh.write("one\ntwo\npart")
    assert f.poll() == ["one", "two"]              # only complete lines
    with open(log, "a") as fh:
        fh.write("ial\n")
    assert f.poll() == ["partial"]
    os.replace(log, tmp_path / "old.log")          # the server starts a new log
    log.write_text("new 1\n")
    assert f.poll() == ["new 1"]


def test_daemon_runs_and_stops_with_parts_missing(home, monkeypatch):
    """The loops run with no bridge (its import fails here or it is skipped) and stop cleanly; a failing part
    doesn't stop the loop."""
    monkeypatch.setattr(daemon, "TICK_S", 0.01)
    monkeypatch.setattr(daemon, "WATCH_EVERY", 0.01)
    monkeypatch.setattr(daemon, "SCHED_EVERY", 0.01)
    d = daemon.Daemon(home.inst, panel=False, bridge=False, start_server=False)
    d.setup()
    calls = []

    def boom():
        calls.append(1)
        raise RuntimeError("boom")
    runtime.scheduler.tick = boom
    d.start_threads()
    import time
    t = time.time()
    while len(calls) < 3 and time.time() - t < 5:
        time.sleep(0.01)
    assert len(calls) >= 3                         # kept ticking after the exception
    d.stop()
    for t_ in d.threads:
        t_.join(2)
    assert not any(t_.is_alive() for t_ in d.threads)
    runtime.bridge = runtime.watchdog = runtime.scheduler = None
    runtime.started_at = None


def test_a_stop_request_ends_run(home, monkeypatch):
    import threading
    import time
    d = daemon.Daemon(home.inst, panel=False, bridge=False, start_server=False)
    daemon.request("stop")                          # left over from before: ignored at start
    out = {}
    t = threading.Thread(target=lambda: out.setdefault("code", d.run()), daemon=True)
    t.start()
    time.sleep(1.5)
    assert t.is_alive() and d.after is None
    daemon.request("restart")
    t.join(10)
    assert not t.is_alive() and out["code"] == 0 and d.after == "restart"
    assert not os.path.exists(daemon.request_file())


def test_quit_when_steward_isnt_running(home, capsys):
    assert daemon.quit_main([]) == 0
    assert "isn't running" in capsys.readouterr().out
