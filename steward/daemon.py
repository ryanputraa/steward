"""steward run: Steward's one background process.

    steward run [--no-panel] [--no-bridge] [--no-server]
    steward quit [--restart]     stop Steward's background process (the Minecraft server keeps running);
                                 --restart starts it again, which applies panel access and port changes

Starts the Minecraft server (schedule.start_server_with_steward) when it isn't running, then runs, each in its own
thread: the log follower (the server's logs/latest.log, across restarts, to the watchdog and Claude's bridge), the
tick loop (watchdog and scheduler), the control panel, and Claude's bridge (which runs its own loop). Only one copy
runs at a time (a lock file in Steward's runtime folder). Ctrl+C or SIGTERM stops Steward; the Minecraft server keeps
running (it is detached), and the next steward run picks it up again.

Logs: Steward/logs/steward.log.
"""
import logging
import logging.handlers
import os
import signal
import sys
import threading
import time

from steward import config, fsutil, runtime, server

log = logging.getLogger("steward")

TICK_S = 0.5
WATCH_EVERY = 5.0
SCHED_EVERY = 5.0
FOLLOW_EVERY = 0.25


# ---------- single instance ----------
def request_file():
    return os.path.join(config.runtime_dir(), "steward.request")


def request(what):
    """Asks the running background process to "stop" or "restart". It acts within a second or two."""
    os.makedirs(config.runtime_dir(), exist_ok=True)
    tmp = request_file() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(what)
    fsutil.replace(tmp, request_file())


def _take_request():
    try:
        with open(request_file(), encoding="utf-8") as f:
            what = f.read().strip()
        os.remove(request_file())
    except OSError:
        return None
    return what if what in ("stop", "restart") else None


class InstanceLock:
    """An exclusive lock on runtime/steward.pid held for the life of the process (released by the OS if it dies).
    acquire() returns False when another copy holds it; holder() says which process that is.

    POSIX: flock on the whole file. Windows: msvcrt.locking on one byte far past the end of the file. Windows
    locks are mandatory, so locking the bytes that hold the pid would stop every other process (steward status,
    a second steward run) from reading it; a lock past the end blocks nobody's reads."""

    WIN_LOCK_AT = 1 << 20

    def __init__(self, path=None, win=None):
        self.path = path or os.path.join(config.runtime_dir(), "steward.pid")
        self.f = None
        self.win = sys.platform.startswith("win") if win is None else win

    def _lock(self, f):
        if self.win:
            import msvcrt
            f.flush()
            os.lseek(f.fileno(), self.WIN_LOCK_AT, os.SEEK_SET)    # msvcrt.locking starts at the file position
            try:
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            finally:
                f.seek(0)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(self, f):
        if self.win:
            import msvcrt
            f.flush()
            os.lseek(f.fileno(), self.WIN_LOCK_AT, os.SEEK_SET)
            msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)

    def acquire(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        # opened without truncating: the copy that holds the lock may have just written its pid
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o644)
        f = os.fdopen(fd, "r+", encoding="utf-8", newline="\n")
        try:
            self._lock(f)
        except OSError:
            f.close()
            return False
        f.seek(0)
        f.truncate()
        f.write(f"{os.getpid()}\n")
        f.flush()
        self.f = f
        return True

    def holder(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                return int(f.read().split()[0])
        except (OSError, ValueError, IndexError):
            return None

    def release(self):
        if not self.f:
            return
        try:
            self.f.seek(0)
            self.f.truncate()          # the file stays (deleting it could race another copy taking the lock)
            self.f.flush()
            self._unlock(self.f)
            self.f.close()
        except OSError:
            pass
        self.f = None


# ---------- logging ----------
def setup_logging(to_console=None):
    os.makedirs(config.logs_dir(), exist_ok=True)
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    fh = logging.handlers.RotatingFileHandler(os.path.join(config.logs_dir(), "steward.log"), maxBytes=5 * 2 ** 20,
                                              backupCount=3, encoding="utf-8")
    fh.setFormatter(fmt)
    root.addHandler(fh)
    if to_console if to_console is not None else (sys.stderr is not None and sys.stderr.isatty()):
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        root.addHandler(sh)
    return fh


# ---------- the server log ----------
class LogFollower:
    """Reads new complete lines from a log file that the server replaces on every start. Starts at the end."""

    def __init__(self, path):
        self.path = path
        self.pos = None
        self.ident = None

    def _ident(self, st):
        return (st.st_ino, st.st_dev) if st.st_ino else st.st_ctime

    def poll(self):
        try:
            st = os.stat(self.path)
        except OSError:
            if self.pos is None:
                self.pos, self.ident = 0, None                 # no log yet: read the new one from its start
            return []
        ident = self._ident(st)
        if self.pos is None:
            self.pos, self.ident = st.st_size, ident          # ignore what was there before Steward started
            return []
        if ident != self.ident or st.st_size < self.pos:
            self.pos, self.ident = 0, ident                    # the server started a new log
        if st.st_size <= self.pos:
            return []
        try:
            with open(self.path, "rb") as f:
                f.seek(self.pos)
                data = f.read(8 * 2 ** 20)
        except OSError:
            return []
        cut = data.rfind(b"\n") + 1
        self.pos += cut
        # UTF-8, or cp1252 line by line: Java before 18 on Windows writes the log in the ANSI code page
        return fsutil.decode_log(data[:cut]).splitlines()


HOSTING_EVERY = 300


def _hosting_tick():
    from steward import hosting
    for line in hosting.tick() or []:
        log.info("hosting: %s", line)


def _safe(what, fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except Exception:
        log.exception("%s failed", what)
        return None


class Daemon:
    def __init__(self, inst=None, panel=True, bridge=True, start_server=True):
        self.inst = inst or config.instance()
        self.stop_event = threading.Event()
        self.want_panel, self.want_bridge, self.want_server = panel, bridge, start_server
        self.threads = []
        self.follower = LogFollower(self.inst.log_file)
        self.after = None           # "restart" when asked to start again once stopped

    def notify(self, kind, text):
        b = runtime.bridge
        if b is not None and hasattr(b, "investigate"):
            _safe("bridge.investigate", b.investigate, kind, text)
        else:
            log.warning("watchdog (%s), no Claude to tell: %s", kind, text)

    def setup(self):
        from steward.control.scheduler import Scheduler
        from steward.control.watchdog import Watchdog
        runtime.started_at = time.time()
        runtime.stop_event = self.stop_event
        runtime.watchdog = Watchdog(self.inst, self.notify)
        runtime.scheduler = Scheduler(self.inst)
        self._lag_catcher()
        from steward.control import autostart
        _safe("start at login", autostart.sync)
        if self.want_server and config.get("schedule.start_server_with_steward", True) and not server.find(self.inst):
            if os.path.isdir(self.inst.server_dir) and config.load()["servers"]:
                log.info("starting the Minecraft server")
                _safe("starting the server", server.start, self.inst)
        if self.want_bridge:
            try:
                from steward.bridge.service import Bridge
            except Exception as e:
                log.warning("Claude's bridge isn't available: %s: %s", type(e).__name__, e)
            else:
                try:
                    runtime.bridge = Bridge(self.inst)
                    runtime.bridge.start(self.stop_event)
                except Exception:
                    log.exception("Claude's bridge failed to start")
                    runtime.bridge = None

    def _lag_catcher(self):
        if not config.get("diagnostics.lag_catcher", True):
            return
        try:
            from steward.diag import lagcatch
            runtime.watchdog.on_lag = lambda ms: lagcatch.trigger(self.inst, f"the server fell {ms} ms behind")
        except Exception:
            log.exception("lag catcher unavailable")

    def follow_loop(self):
        while not self.stop_event.is_set():
            lines = _safe("reading the server log", self.follower.poll) or []
            for line in lines:
                if runtime.watchdog is not None:
                    _safe("watchdog.on_log_line", runtime.watchdog.on_log_line, line)
                b = runtime.bridge
                if b is not None and hasattr(b, "on_log_line"):
                    _safe("bridge.on_log_line", b.on_log_line, line)
            self.stop_event.wait(FOLLOW_EVERY)

    def tick_loop(self):
        """Watchdog every few seconds, scheduler every minute, hosting (public IP, port forward, DNS,
        certificate) every few minutes."""
        last_w = last_s = last_h = 0.0
        while not self.stop_event.is_set():
            now = time.time()
            if runtime.watchdog is not None and now - last_w >= WATCH_EVERY:
                last_w = now
                _safe("watchdog.tick", runtime.watchdog.tick)
            if runtime.scheduler is not None and now - last_s >= SCHED_EVERY:
                last_s = now
                _safe("scheduler.tick", runtime.scheduler.tick)
            if now - last_h >= HOSTING_EVERY:
                last_h = now
                _safe("hosting.tick", _hosting_tick)
            # the bridge ticks itself: its start() runs its own loop on the same stop_event
            self.stop_event.wait(TICK_S)

    def panel_loop(self):
        try:
            from steward.panel import server as panel_server
        except Exception:
            log.exception("the control panel isn't available")
            return
        _safe("the control panel", panel_server.serve, self.stop_event)

    def start_threads(self):
        targets = [("log-follower", self.follow_loop), ("tick", self.tick_loop)]
        if self.want_panel:
            targets.append(("panel", self.panel_loop))
        for name, fn in targets:
            t = threading.Thread(target=fn, name=name, daemon=True)
            t.start()
            self.threads.append(t)

    def stop(self, *_):
        self.stop_event.set()

    def run(self):
        self.setup()
        self.start_threads()
        log.info("Steward is running (process %s)", os.getpid())
        _take_request()             # an old request left from before this start doesn't count
        try:
            while not self.stop_event.is_set():
                self.stop_event.wait(1.0)
                what = _take_request()
                if what:
                    log.info("asked to %s", what)
                    self.after = what
                    self.stop_event.set()
        except KeyboardInterrupt:
            self.stop_event.set()
        log.info("Steward is stopping; the Minecraft server keeps running")
        b = runtime.bridge
        for t in list(getattr(b, "threads", None) or []) + self.threads:   # the bridge shuts down on stop_event
            t.join(timeout=5)
        runtime.bridge = runtime.watchdog = runtime.scheduler = None
        runtime.started_at = None
        return 0


def main(args=None):
    a = list(args or [])
    if a[:1] in (["-h"], ["--help"]):
        print(__doc__)
        return 0
    lock = InstanceLock()
    if not lock.acquire():
        pid = lock.holder()
        print("Steward is already running" + (f" (process {pid})." if pid else ".") +
              " Open the panel with: steward panel")
        return 1
    handler = setup_logging()
    d = Daemon(panel="--no-panel" not in a, bridge="--no-bridge" not in a, start_server="--no-server" not in a)
    for sig in ("SIGINT", "SIGTERM", "SIGBREAK", "SIGHUP"):
        if hasattr(signal, sig):
            try:
                signal.signal(getattr(signal, sig), d.stop)
            except (ValueError, OSError):
                pass
    try:
        return d.run()
    finally:
        lock.release()
        logging.getLogger().removeHandler(handler)
        if d.after == "restart":
            try:
                from steward.panel import window
                window.start_background()
            except Exception:
                log.exception("couldn't start Steward again")


def quit_main(args=None):
    """steward quit [--restart]"""
    a = list(args or [])
    if a[:1] in (["-h"], ["--help"]):
        print("steward quit             stop Steward's background process (the Minecraft server keeps running)\n"
              "steward quit --restart   stop it and start it again (applies panel access and port changes)")
        return 0
    restart = "--restart" in a
    lock = InstanceLock()
    if lock.acquire():
        lock.release()
        if not restart:
            print("Steward isn't running.")
            return 0
        from steward.panel import window
        window.start_background()
        print("Steward wasn't running; started it.")
        return 0
    old = lock.holder()
    request("restart" if restart else "stop")
    end = time.time() + 30
    while time.time() < end:
        time.sleep(0.5)
        if restart:         # never take the lock here: the new copy needs it
            now = lock.holder()
            if now and now != old:
                break
        elif lock.acquire():
            lock.release()
            break
    else:
        print("Steward didn't stop within 30 seconds. Its log is in " + os.path.join(config.logs_dir(), "steward.log"))
        return 1
    if not restart:
        print("Steward has stopped. The Minecraft server keeps running; steward panel starts Steward again.")
        return 0
    from steward.panel import window
    if window.wait_for_panel(30):
        print("Steward has restarted.")
        return 0
    print("Steward stopped but didn't come back within 30 seconds. Start it with  steward panel.")
    return 1
