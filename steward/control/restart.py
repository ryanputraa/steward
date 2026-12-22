"""Restart the server safely: warn players, save, stop, start again, and wait until it answers.

    steward restart [SECONDS] [--reason TEXT]    warn for SECONDS first (default 30; no warning when nobody is on)

Prints what it is doing, so whoever runs it (Claude, mostly) can report back. Only one restart or stop runs at a
time (a lock file in Steward's data folder); a second one is refused. Any restart clears the "restart needed" flag
of the nightly plan.

A stop that hangs after the world is saved (a thread that won't exit, no disk activity while the process stays
alive) is ended by killing the process: the world is saved by then.
"""
import json
import os
import sys
import time

from steward import actions, config, rcon, server
from steward import fsutil

# timings (seconds); the tests shorten them
STOP_WAIT = 90          # a normal stop finishes within this
HANG_CHECK_S = 15       # no disk writes for this long after that means the stop hung
STOP_MAX = 690          # never wait longer than this for a stop
START_WAIT = 900        # the server must answer RCON within this after starting
POLL = 2.0
_sleep = time.sleep

STUCK_WORDS = ("attempting force stop", "failed to exit after", "stuck while trying to close")


class Busy(RuntimeError):
    """Another restart or stop is already running."""


def _lock_path(inst):
    return inst.data("restart.lock")


def running_action(inst=None):
    """What a restart or stop in progress is doing ({"pid", "what", "since"}), or None."""
    inst = inst or config.instance()
    try:
        with open(_lock_path(inst), encoding="utf-8") as f:
            info = json.load(f)
    except (OSError, ValueError):
        return None
    from steward.world import background
    if info.get("pid") == os.getpid() or background.alive(info.get("pid")):
        if time.time() - info.get("since", 0) < STOP_MAX + START_WAIT + 600:
            return info
    return None


class _Lock:
    def __init__(self, inst, what):
        self.inst, self.what = inst, what

    def __enter__(self):
        os.makedirs(self.inst.data_dir, exist_ok=True)
        cur = running_action(self.inst)
        if cur:
            raise Busy(f"A {cur.get('what', 'restart')} is already in progress.")
        tmp = _lock_path(self.inst) + f".{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"pid": os.getpid(), "what": self.what, "since": time.time()}, f)
        fsutil.replace(tmp, _lock_path(self.inst))
        return self

    def __exit__(self, *exc):
        try:
            os.remove(_lock_path(self.inst))
        except OSError:
            pass
        return False


def tell_all(inst, msg):
    command = "tellraw @a " + json.dumps([{"text": "[Server] ", "color": "yellow"}, {"text": msg}])
    try:
        rcon.run(command, inst)
    except (OSError, rcon.RconError):
        pass


def _log_size(inst):
    try:
        return os.path.getsize(inst.log_file)
    except OSError:
        return 0


def stuck_after_save(inst, start):
    """True when the log, since the stop, says every dimension is saved and then that a thread won't exit."""
    try:
        with open(inst.log_file, "rb") as f:
            size = os.path.getsize(inst.log_file)
            f.seek(start if start <= size else 0)
            text = f.read().decode("utf-8", errors="replace")
    except OSError:
        return False
    saved = text.find("All dimensions are saved")
    if saved < 0:
        return False
    return any(s in text[saved:] for s in STUCK_WORDS)


def _warn_points(warn_s, warn_minutes):
    pts = {int(warn_s)}
    pts |= {int(m) * 60 for m in warn_minutes or [] if 0 < int(m) * 60 < warn_s}
    if warn_s > 10:
        pts.add(10)
    return sorted(pts, reverse=True)


def _say_left(s):
    if s >= 60 and s % 60 == 0:
        m = s // 60
        return f"{m} minute{'s' if m != 1 else ''}"
    return f"{s} second{'s' if s != 1 else ''}"


def warn_players(inst, warn_s, word="Restarting", log=print):
    """Counts down in chat. Returns at once when nobody is online (nobody to warn)."""
    names = rcon.online_players(inst)
    if not names:
        if warn_s:
            log("Nobody is online, so no warning.")
        return 0
    sched = config.load()["schedule"]
    pts = _warn_points(warn_s, sched.get("warn_minutes"))
    t0 = time.time()
    back = " Back in about 2 minutes." if word == "Restarting" else ""
    for p in pts:
        wait = (warn_s - p) - (time.time() - t0)
        if wait > 0:
            _sleep(wait)
        tell_all(inst, f"{word} in {_say_left(p)}.{back if p == pts[0] else ''}")
    rest = warn_s - (time.time() - t0)
    if rest > 0:
        _sleep(rest)
    return warn_s


def _stop_process(inst, proc, warn_s, word, log):
    log_start = _log_size(inst)
    server.mark_intentional_stop(inst)          # so the watchdog doesn't count this as a crash
    try:
        warn_players(inst, warn_s, word, log)
        rcon.run("save-all flush", inst)
        log("World saved.")
        log_start = _log_size(inst)
        rcon.run("stop", inst)
        log("Stop sent.")
    except (OSError, rcon.RconError) as e:
        log(f"The server did not answer RCON ({e}); it may already be stopping.")
    t = time.time()
    while server.alive(proc) and time.time() - t < STOP_WAIT:
        _sleep(POLL)
    killed = False
    while server.alive(proc):
        if stuck_after_save(inst, log_start):
            log("The stop hung after the world was saved (a thread that won't exit), ending the process.")
            break
        w1 = server.disk_writes(proc)
        _sleep(HANG_CHECK_S)
        w2 = server.disk_writes(proc)
        if server.alive(proc) and w1 == w2:
            log("The stop hung after the save with no disk activity, ending the process.")
            break
        if time.time() - t > STOP_MAX:
            log(f"Still not stopped after {STOP_MAX // 60} minutes, ending the process.")
            break
    if server.alive(proc):
        server.mark_intentional_stop(inst)
        server.kill(proc)
        killed = True
    log("Server stopped.")
    return killed


def _wait_up(inst, log):
    t = time.time()
    while time.time() - t < START_WAIT:
        proc = server.find(inst)
        if proc is None and time.time() - t > 30:
            log("The server exited while starting. Check logs/latest.log.")
            return False
        if proc is not None and rcon.available(inst):
            log(f"The server is back up after {int(time.time() - t)} seconds.")
            return True
        _sleep(POLL)
    log(f"The server did not answer within {START_WAIT // 60} minutes. Check logs/latest.log.")
    return False


def restart(inst=None, warn_s=30, reason="", asker="", log=print, wait_up=True):
    """The whole restart. Returns True when the server is back (or started, with wait_up False)."""
    inst = inst or config.instance()
    try:
        with _Lock(inst, "restart"):
            actions.record("restart", reason or "restart", inst=inst, asker=asker or None)
            proc = server.find(inst)
            if proc:
                _stop_process(inst, proc, int(warn_s or 0), "Restarting", log)
            else:
                log("The server was not running.")
            try:
                from steward.control import plan
                plan.mark_restarted(inst, reason or "restart")
            except Exception as e:
                log(f"Couldn't update the restart plan: {e}")
            try:
                server.start(inst)
            except Exception as e:
                log(f"Starting the server failed: {e}")
                return False
            log("Starting...")
            return _wait_up(inst, log) if wait_up else True
    except Busy as e:
        log(str(e))
        return False


def stop(inst=None, warn_s=30, reason="", asker="", log=print):
    """Warn, save and stop. Returns True when the server is stopped."""
    inst = inst or config.instance()
    try:
        with _Lock(inst, "stop"):
            proc = server.find(inst)
            if not proc:
                log("The server is not running.")
                return True
            actions.record("stop", reason or "stop", inst=inst, asker=asker or None)
            _stop_process(inst, proc, int(warn_s or 0), "Stopping the server", log)
            return True
    except Busy as e:
        log(str(e))
        return False


def main(args):
    warn, reason = 30, "restart run with steward restart"
    rest = list(args)
    if "--reason" in rest:
        i = rest.index("--reason")
        reason = " ".join(rest[i + 1:i + 2]) or reason
        del rest[i:i + 2]
    if rest and rest[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    if rest and rest[0].isdigit():
        warn = int(rest[0])
    ok = restart(warn_s=warn, reason=reason, asker=os.environ.get("STEWARD_ASKER") or "",
                 log=lambda m: print(m, flush=True))
    return 0 if ok else 1


if __name__ == "__main__":
    from steward import cli          # through the same per-role gate as `steward restart`
    sys.exit(cli.main(["restart"] + sys.argv[1:]))
