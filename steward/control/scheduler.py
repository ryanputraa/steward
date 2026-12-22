"""The scheduler: everything that happens on a timer. Steward's background process calls tick() every few seconds.

    backups              every schedule.backup_every_min while someone is or was on (or always, with
                         schedule.backup_when_empty)
    the restart plan     nightly restart, quiet restarts, "restart needed" (steward.control.plan)
    the when-empty queue (steward.control.queue)
    the world index      every schedule.world_index_every_min, in a low-priority background process
    pack knowledge       rebuilt in the background when the mods folder changes
    pregen               Chunky while nobody is on, with diagnostics.pregen_when_empty
    mod patches          a patch on trial is kept after 30 minutes without a crash
"""
import hashlib
import json
import logging
import os
import subprocess
import sys
import threading
import time

from steward import config, rcon, server
from steward import fsutil

log = logging.getLogger("steward.scheduler")

PLAYERS_EVERY = 15
PLAN_EVERY = 30
QUEUE_EVERY = 15
MODS_EVERY = 60
PATCH_EVERY = 60
PREGEN_EVERY = 30


class Scheduler:
    def __init__(self, inst=None, clock=time.time, spawn=None):
        self.inst = inst or config.instance()
        self.clock = clock
        self.spawn = spawn or self._spawn
        self.last = {}                  # job -> when it last ran
        self.players = None             # names online at the last look (None: server not answering)
        self.backup_thread = None
        self.procs = {}                 # job -> pid of a background process
        self.state = self._load()

    # ---------- state ----------
    def _state_path(self):
        return self.inst.data("scheduler.json")

    def _load(self):
        try:
            with open(self._state_path(), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def _save(self):
        try:
            os.makedirs(self.inst.data_dir, exist_ok=True)
            tmp = self._state_path() + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.state, f, indent=1)
            fsutil.replace(tmp, self._state_path())
        except OSError:
            pass

    def due(self, job, every, now):
        if now - self.last.get(job, -1e18) >= every:
            self.last[job] = now
            return True
        return False

    def _run(self, job, fn, *a):
        try:
            return fn(*a)
        except Exception:
            log.exception("scheduler: %s failed", job)
            return None

    # ---------- the tick ----------
    def tick(self, now=None):
        now = now if now is not None else self.clock()
        s = config.load()["schedule"]
        running = self._run("find", server.find, self.inst) is not None
        if running and self.due("players", PLAYERS_EVERY, now):
            self.players = rcon.online_players(self.inst)
            if self.players:
                self.state["last_seen_online"] = now
                self._save()
        elif not running:
            self.players = None
        self._run("backup", self.backups, now, s, running)
        if running and self.due("plan", PLAN_EVERY, now):
            self._run("plan", self.plan, now)
        if running and self.due("queue", QUEUE_EVERY, now):
            self._run("queue", self.queue, now)
        if self.due("world", max(1, float(s.get("world_index_every_min") or 10)) * 60, now):
            self._run("world", self.world_index)
        if self.due("mods", MODS_EVERY, now):
            self._run("knowledge", self.knowledge)
        if running and self.due("pregen", PREGEN_EVERY, now) and config.get("diagnostics.pregen_when_empty"):
            self._run("pregen", self.pregen)
        if self.due("patches", PATCH_EVERY, now):
            from steward import modpatch
            self._run("patches", modpatch.confirm_good, self.inst, now)

    # ---------- jobs ----------
    def backup_wanted(self, now, s, running):
        """Whether a backup is due now (by the rules, not counting one already running)."""
        every = max(1, float(s.get("backup_every_min") or 60)) * 60
        from steward.control import backup
        last = self.state.get("last_backup")
        if last is None:
            rows = backup.list_backups(self.inst)
            last = rows[0]["time"] if rows else None
            self.state["last_backup"] = last
        if last is not None and now - last < every:
            return False
        if not running:
            return False
        if self.players or s.get("backup_when_empty"):
            return True
        seen = self.state.get("last_seen_online")
        # nobody on: one backup since the last time someone was on is enough (nothing changes without players)
        return last is None or (seen is not None and seen > last)

    def backups(self, now, s, running):
        if self.backup_thread and self.backup_thread.is_alive():
            return
        if not self.backup_wanted(now, s, running):
            return
        self.state["last_backup"] = now
        self._save()
        from steward.control import backup

        def go():
            try:
                backup.run_scheduled(self.inst, log=log.info)
            except Exception:
                log.exception("scheduler: backup failed")
        self.backup_thread = threading.Thread(target=go, name="backup", daemon=True)
        self.backup_thread.start()

    def plan(self, now):
        from steward.control import plan
        return plan.tick(self.inst, now=now, players=self.players, uptime=server.uptime(self.inst), log=log.info)

    def queue(self, now):
        from steward.control import queue
        return queue.tick(self.inst, now=now, players=self.players, log=log.info)

    def _busy(self, job):
        from steward.world import background
        return background.alive(self.procs.get(job))

    def world_index(self):
        if not os.path.isdir(self.inst.world_dir) or self._busy("world"):
            return
        self.procs["world"] = self.spawn("world", ["world", "index", "--quiet"], self.inst.data("world", "index.log"))

    def mods_hash(self):
        h = hashlib.sha1()
        try:
            for f in sorted(os.listdir(self.inst.mods_dir)):
                p = os.path.join(self.inst.mods_dir, f)
                if f.endswith(".jar") and os.path.isfile(p):
                    st = os.stat(p)
                    h.update(f"{f}\0{st.st_size}\0{int(st.st_mtime)}\n".encode())
        except OSError:
            return None
        return h.hexdigest()

    def knowledge(self):
        if not config.get("knowledge.rebuild_on_pack_change", True):
            return
        cur = self.mods_hash()
        if cur is None:
            return
        old = self.state.get("mods_hash")
        if cur == old:
            return
        if self._busy("knowledge"):
            return                       # try again once the running build is done
        if old is None:
            try:
                from steward.knowledge import build
                if not build.needs_rebuild(self.inst):
                    self.state["mods_hash"] = cur
                    self._save()
                    return
            except Exception:
                pass
        self.state["mods_hash"] = cur
        self._save()
        log.info("scheduler: the mods changed, rebuilding the pack knowledge in the background")
        self.procs["knowledge"] = self.spawn("knowledge", ["knowledge", "build"],
                                             self.inst.data("knowledge_build.log"))

    def pregen(self):
        from steward.diag import pregen
        return pregen.tick(self.inst, self.players, log=log.info)

    # ---------- background processes ----------
    def _spawn(self, job, args, log_path):
        """`python -m steward ARGS` detached at low priority (the child lowers its own priority on every OS)."""
        from steward.world import background
        os.makedirs(os.path.dirname(log_path), exist_ok=True)
        code = ("import sys; from steward.world import background; background.lower_priority(); "
                "from steward.cli import main; sys.exit(main(sys.argv[1:]))")
        pkg_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        env = dict(os.environ)
        env["PYTHONPATH"] = pkg_root + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        with open(log_path, "a", encoding="utf-8") as out:
            kw = dict(cwd=pkg_root, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, env=env)
            if background.WIN:
                p = subprocess.Popen([sys.executable, "-c", code] + list(args),
                                     creationflags=background.IDLE_PRIORITY_CLASS | background.CREATE_NO_WINDOW, **kw)
            else:
                p = subprocess.Popen([sys.executable, "-c", code] + list(args), start_new_session=True, **kw)
        self._children = getattr(self, "_children", [])
        self._children = [c for c in self._children if c.poll() is None] + [p]   # reaps finished ones
        return p.pid
