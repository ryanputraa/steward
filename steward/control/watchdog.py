"""The watchdog: crashes, a server that vanished, a server hung after a crash, lag and repeated errors.

Steward's background process feeds it every new line of the server log (on_log_line) and calls tick() every few
seconds. A crash (a crash report, or the process gone without a stop that was asked for) restarts the server, at
most schedule.crash_restarts times in schedule.crash_window_min minutes. Before the restart a mod patch still on
trial that the crash points at is rolled back (steward.modpatch). When the limit is hit, a restart fails, or errors
keep coming, notify(kind, text) is called: the background process hands that to Claude's watchdog conversation,
so Claude looks into it.
"""
import collections
import logging
import os
import re
import time

from steward import actions, config, server

log = logging.getLogger("steward.watchdog")

HUNG_AFTER_CRASH = 120      # seconds a crashed server may take to exit before it's killed
STARTUP_GRACE = 180         # a big pack always lags and logs errors while it loads
ALERT_COOLDOWN = 20 * 60    # between notifications of the same kind
LAG_MS = 10000              # one lag warning this bad is enough to look into
LAG_COUNT, LAG_WINDOW = 3, 600
ERROR_COUNT, ERROR_WINDOW = 5, 120

# These match the MESSAGE of a log line (after "[time] [thread/LEVEL] [logger]: "), from its start. Players' chat
# is in the same log, so a pattern searched anywhere in the line would let anyone fake a crash (and get the server
# killed as hung), a stop (and stop crash restarts), lag or errors (and start a Claude run with their text in it).
CRASH_LINE = re.compile(r"^This crash report has been saved to: (.+?)\s*$")
LAG_LINE = re.compile(r"^Can't keep up! Is the server overloaded\? Running (\d+)ms or (\d+) ticks behind")
DONE_LINE = re.compile(r"^Done \(\d")
STOPPING_LINE = re.compile(r"^Stopping (?:the )?server")
ERROR_LINE = re.compile(r"/(?:ERROR|FATAL)\]|\[(?:ERROR|FATAL)\]")      # lines in other formats
SCRIPT_ERROR = re.compile(r"KubeJS|kubejs|\.js[#:]\d|Exception caught during firing event|Error executing task|"
                          r"Exception in server tick loop|Encountered an unexpected exception|Unhandled exception",
                          re.I)


def crash_summary(text, max_head=12, max_suspects=10):
    """The first lines of a crash report (title, time, description, the exception) and its "Suspected Mods"."""
    lines = (text or "").splitlines()
    head, seen_ex = [], False
    for ln in lines:
        if not ln.strip():
            if seen_ex:
                break
            continue
        if ln.startswith("// "):
            continue
        head.append(ln.rstrip())
        if re.match(r"\s*(?:[\w.$]+(?:Exception|Error)\b|Caused by)", ln):
            seen_ex = True
        if len(head) >= max_head:
            break
    out = "\n".join(head)
    for i, ln in enumerate(lines):
        if re.match(r"\s*Suspected Mods?:", ln, re.I):
            sect = [ln.strip()]
            for nxt in lines[i + 1:]:
                if not nxt.strip():
                    break
                sect.append(nxt.rstrip())
                if len(sect) > max_suspects:
                    break
            out += "\n" + "\n".join(sect)
            break
    return out


class Watchdog:
    def __init__(self, inst=None, notify=None, clock=time.time, start=None):
        self.inst = inst or config.instance()
        self.notify_fn = notify or (lambda kind, text: None)
        self.clock = clock
        self.start_fn = start or server.start
        self.crash_report = None
        self.crash_at = 0.0
        self.saw_stopping = False
        self.started_at = clock()
        self.lag_events = collections.deque()
        self.errors = collections.deque()
        self.restarts = collections.deque()
        self.last_alert = {}
        self.server_was_running = None
        self.pid = None
        self.proc_started = None
        self.hung_killed = False
        self.events = collections.deque(maxlen=50)      # what happened, for the panel and status
        self.on_lag = None                              # callback(ms) for the lag catcher

    # ---------- notifications ----------
    def notify(self, kind, text, cooldown=True):
        now = self.clock()
        if cooldown and now - self.last_alert.get(kind, -1e18) < ALERT_COOLDOWN:
            return False
        self.last_alert[kind] = now
        log.warning("watchdog %s: %s", kind, text)
        self.events.append({"t": now, "kind": kind, "text": text})
        try:
            self.notify_fn(kind, text)
        except Exception:
            log.exception("watchdog: notify failed")
        return True

    def note(self, kind, text):
        log.info("watchdog %s: %s", kind, text)
        self.events.append({"t": self.clock(), "kind": kind, "text": text})

    # ---------- the log ----------
    @staticmethod
    def _split(line):
        """(message, level, is_chat) for a log line. Lines that aren't in the log's format (stack traces) come back
        as their own message with no level; chat lines are marked so nothing a player types counts."""
        from steward import chatlog
        parsed = chatlog.parse_line(line)
        if not parsed:
            return line.strip(), "", False
        _stamp, _clock, thread, level, logger, msg = parsed
        # chat is logged at INFO; an ERROR line never comes from a player typing
        is_chat = level.upper() == "INFO" and chatlog.chat_logger(logger, thread) and (
            chatlog.parse_chat(msg) is not None or msg.lstrip().startswith(("<", "* ")))
        return msg, level.upper(), is_chat

    def on_log_line(self, line):
        now = self.clock()
        msg, level, is_chat = self._split(line)
        if is_chat:
            return
        if not level:
            # not in the log's own format: only an error marker in another format counts, never the markers
            # below, which the server always writes with a header
            if ERROR_LINE.search(line) and now - self.started_at >= STARTUP_GRACE:
                self._error(now, line)
            return
        if DONE_LINE.search(msg):
            self.started_at, self.saw_stopping, self.crash_report = now, False, None
            self.lag_events.clear()
            self.errors.clear()
            return
        if STOPPING_LINE.search(msg):
            self.saw_stopping = True
            return
        m = CRASH_LINE.search(msg)
        if m:
            if self._crash_path(m.group(1).strip()):       # a real report in crash-reports, or it doesn't count
                self.crash_report, self.crash_at = m.group(1).strip(), now
            return
        m = LAG_LINE.search(msg)
        if m:
            if now - self.started_at < STARTUP_GRACE:
                return
            ms = int(m.group(1))
            self.lag_events.append(now)
            while self.lag_events and self.lag_events[0] < now - LAG_WINDOW:
                self.lag_events.popleft()
            if self.on_lag:
                try:
                    self.on_lag(ms)
                except Exception:
                    log.exception("watchdog: lag catcher failed")
            if ms >= LAG_MS or len(self.lag_events) >= LAG_COUNT:
                self.notify("lag", f"The server fell {ms} ms behind at {time.strftime('%H:%M')}, with "
                                   f"{len(self.lag_events)} lag warning(s) in the last 10 minutes. "
                                   "`steward lag` shows what it was doing.")
            return
        if level in ("ERROR", "FATAL") and now - self.started_at >= STARTUP_GRACE:
            self._error(now, line)

    def _error(self, now, line):
        self.errors.append((now, line.strip()[:400]))
        while self.errors and self.errors[0][0] < now - ERROR_WINDOW:
            self.errors.popleft()
        script = SCRIPT_ERROR.search(line)
        if script or len(self.errors) >= ERROR_COUNT:
            sample = "\n".join(r for _, r in list(self.errors)[-5:])
            kind = "script" if script else "errors"
            if len(self.errors) >= (2 if script else ERROR_COUNT):
                self.notify(kind, f"Errors keep appearing in logs/latest.log:\n{sample}")

    # ---------- the process ----------
    def _crash_path(self, report):
        """The crash report's path, only when it's a file in the server's crash-reports folder."""
        if not report:
            return None
        p = report if os.path.isabs(report) else self.inst.path(report)
        folder = os.path.realpath(self.inst.path("crash-reports"))
        real = os.path.realpath(p)
        if os.path.normcase(os.path.dirname(real)) != os.path.normcase(folder) or not real.lower().endswith(".txt"):
            log.warning("watchdog: ignoring a crash report outside crash-reports: %s", report)
            return None
        return real

    def _newest_crash_report(self, since):
        folder = self.inst.path("crash-reports")
        try:
            reports = [os.path.join(folder, f) for f in os.listdir(folder) if f.endswith(".txt")]
        except OSError:
            return None
        reports = [r for r in reports if os.path.getmtime(r) >= since - 1]
        return max(reports, key=os.path.getmtime) if reports else None

    def tick(self):
        now = self.clock()
        proc = server.find(self.inst)
        running = proc is not None
        if self.server_was_running is None:
            # first look: a crash report written after the running server started means it crashed while Steward
            # wasn't watching, so a hung server still gets killed
            if proc:
                try:
                    started = proc.create_time()
                    rep = self._newest_crash_report(started)
                    if rep:
                        self.crash_report, self.crash_at = rep, os.path.getmtime(rep)
                except Exception:
                    pass
        if running:
            try:
                created = proc.create_time()
            except Exception:
                created = None
            if self.pid is not None and (proc.pid != self.pid or created != self.proc_started):
                # a new server process since the last look (a restart in between): not a crash
                self.saw_stopping = False
            self.pid, self.proc_started = proc.pid, created
        # Some crashes break the save on the way out and Java hangs instead of exiting: a crash report plus a
        # process still alive HUNG_AFTER_CRASH later means it's stuck.
        if running and self.crash_report and now - self.crash_at > HUNG_AFTER_CRASH:
            log.warning("watchdog: server still running %ss after a crash report: killing it", HUNG_AFTER_CRASH)
            server.mark_intentional_stop(self.inst)
            server.kill(proc)
            self.hung_killed = True
            running = server.find(self.inst) is not None
            self.server_was_running = True
        if self.server_was_running and not running:
            intentional = server.intentional_stop_recent(self.inst) and not self.hung_killed
            if not self.crash_report and not intentional:
                rep = self._newest_crash_report(self.proc_started or (now - 3600))
                if rep:
                    self.crash_report = rep
            if self.crash_report or (not self.saw_stopping and not intentional):
                self.on_crash()
            else:
                self.note("stopped", "The server stopped" + (" (asked for)." if intentional else "."))
            self.saw_stopping = False
            self.pid = None
        self.server_was_running = running

    def _restart_in_progress(self):
        try:
            from steward.control import restart
            return restart.running_action(self.inst) is not None
        except Exception:
            return False

    def on_crash(self):
        now = self.clock()
        s = config.load()["schedule"]
        report, self.crash_report = self.crash_report, None
        hung, self.hung_killed = self.hung_killed, False
        window = float(s.get("crash_window_min", 30)) * 60
        limit = int(s.get("crash_restarts", 3))
        while self.restarts and self.restarts[0] < now - window:
            self.restarts.popleft()
        text = ""
        path = self._crash_path(report)
        if path:
            try:
                with open(path, encoding="utf-8", errors="replace") as f:
                    text = f.read()
            except OSError:
                text = ""
        t = time.strftime("%H:%M", time.localtime(now))
        if report:
            what = f"The server crashed at {t}. Crash report: {report}."
            if hung:
                what += " It hung instead of exiting, so it was killed; anything since the last autosave is lost."
            summary = crash_summary(text)
            if summary:
                what += "\n" + summary
        else:
            what = (f"The server stopped unexpectedly at {t} with no crash report (killed, out of memory, or the JVM "
                    "died). Check the end of logs/latest.log and any hs_err_pid*.log in the server folder.")
        try:
            from steward import modpatch
            reverted = modpatch.on_crash(self.inst, text)
        except Exception as e:
            reverted = f"Checking the mod patches failed: {e}"
        if reverted:
            what += "\n" + reverted
        actions.record("watchdog", "crash" + (f": {report}" if report else ": no crash report"), inst=self.inst,
                       thread="watchdog")
        if self._restart_in_progress():
            self.note("crash", what + "\nA restart was already in progress, so the watchdog left it to that.")
            return
        if not s.get("auto_restart_on_crash", True):
            self.notify("crash", what + "\nIt was not restarted: automatic restart after a crash is off "
                                        "(schedule.auto_restart_on_crash).", cooldown=False)
            return
        if len(self.restarts) >= limit:
            self.notify("crash", what + f"\nIt was not restarted: it already crashed {len(self.restarts)} times in "
                                        f"{window / 60:g} minutes, so something needs fixing first.", cooldown=False)
            return
        self.restarts.append(now)
        try:
            self.start_fn(self.inst)
            self.note("crash", what + "\nRestarted automatically.")
        except Exception as e:
            self.notify("crash", what + f"\nRestarting it failed: {e}", cooldown=False)

    def status(self):
        return {"restarts_in_window": len(self.restarts), "events": list(self.events)[-10:]}
