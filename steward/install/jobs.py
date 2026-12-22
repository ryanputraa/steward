"""Installs that run in the background with progress the panel polls.

    job_id = jobs.start("pack", {"source": "modrinth", "id": "...", "version": "..."})
    jobs.start("loader", {"loader": "fabric", "mc_version": "1.21.1", "loader_version": "0.16.9"})
    jobs.start("java", {"major": 21})
    jobs.start("claude", {})
    jobs.status(job_id) -> {"state": "running"|"done"|"failed", "step", "progress" (0..1), "log": [lines]}

A pack or loader job installs the Java it needs, puts the server in a folder, and configures it: heap from the
pack size and this computer's memory, RCON on with a random password, and safe settings for a server strangers
may find (online-mode, white-list and enforce-whitelist on; spawn protection left as it is). It becomes the
active server. It doesn't accept the EULA and doesn't start the server.

The folder: the active server's folder when that holds no server yet (the one whose EULA the wizard asked about),
otherwise a new Steward/servers/<pack or loader name>/. An existing server is never overwritten.
"""
import json
import os
import re
import secrets
import shutil
import threading
import time
import traceback

from steward import config, detect, props
from steward.install import util
from steward.install.net import UserError

KINDS = ("pack", "loader", "java", "claude")
MARKER = ".steward-install"
MAX_LOG = 400

_jobs = {}
_lock = threading.RLock()


class Job:
    def __init__(self, kind, spec):
        self.id = f"{kind}-{int(time.time())}-{secrets.token_hex(3)}"
        self.kind, self.spec = kind, spec
        self.state, self.step, self.progress, self.log = "running", "Starting", 0.0, []
        self.result = {}
        self.thread = None

    def __call__(self, frac=None, msg=None):
        with _lock:
            if frac is not None:
                self.progress = max(0.0, min(1.0, float(frac)))
                if msg:
                    self.step = msg
            if msg:
                self.log.append(msg)
                del self.log[:-MAX_LOG]
        if msg:
            _append_log(self.id, msg)

    def snapshot(self):
        with _lock:
            return {"id": self.id, "kind": self.kind, "state": self.state, "step": self.step,
                    "progress": round(self.progress, 4), "log": list(self.log), "result": dict(self.result)}


def _jobs_dir():
    return os.path.join(config.logs_dir(), "install")


def _append_log(job_id, line):
    try:
        os.makedirs(_jobs_dir(), exist_ok=True)
        with open(os.path.join(_jobs_dir(), job_id + ".log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%H:%M:%S ") + line + "\n")
    except OSError:
        pass


def _persist(job):
    try:
        os.makedirs(_jobs_dir(), exist_ok=True)
        with open(os.path.join(_jobs_dir(), job.id + ".json"), "w", encoding="utf-8") as f:
            json.dump(job.snapshot(), f)
    except OSError:
        pass


# ---------- spec checks ----------
_ID = re.compile(r"[A-Za-z0-9_.\-]{1,100}")
_VER = re.compile(r"[A-Za-z0-9_.+\-]{1,60}")


def _clean(kind, spec):
    spec = dict(spec or {})
    if kind == "pack":
        src, pid, ver = spec.get("source"), str(spec.get("id") or ""), str(spec.get("version") or "")
        if src not in ("modrinth", "curseforge"):
            raise UserError("Pick Modrinth or CurseForge.")
        if not _ID.fullmatch(pid) or (ver and not _ID.fullmatch(ver)):
            raise UserError("Bad modpack details.")
        return {"source": src, "id": pid, "version": ver}
    if kind == "loader":
        from steward.install import loaders
        lo, mc, lv = spec.get("loader"), str(spec.get("mc_version") or ""), str(spec.get("loader_version") or "")
        if lo not in loaders.LOADERS:
            raise UserError("Unknown loader.")
        if not _VER.fullmatch(mc) or (lv and not _VER.fullmatch(lv)):
            raise UserError("Bad version.")
        return {"loader": lo, "mc_version": mc, "loader_version": lv}
    if kind == "java":
        try:
            major = int(spec.get("major"))
        except (TypeError, ValueError):
            raise UserError("Which Java? Give a number like 21.")
        if not 8 <= major <= 99:
            raise UserError("Which Java? Give a number like 21.")
        return {"major": major}
    if kind == "claude":
        return {}
    raise UserError("Unknown kind of install.")


# ---------- the public API ----------
def start(kind, spec, wait=False):
    """Starts an install in the background and returns its id. A pack or loader install while another one is
    running returns the running one's id instead of starting a second."""
    if kind not in KINDS:
        raise UserError("Unknown kind of install.")
    spec = _clean(kind, spec)
    with _lock:
        for j in _jobs.values():
            if j.state == "running" and (j.kind == kind or {j.kind, kind} <= {"pack", "loader"}):
                return j.id
        job = Job(kind, spec)
        _jobs[job.id] = job
    job.thread = threading.Thread(target=_run, args=(job,), name=f"install-{job.id}", daemon=True)
    job.thread.start()
    if wait:
        job.thread.join()
    return job.id


def status(job_id):
    with _lock:
        job = _jobs.get(job_id)
    if job:
        snap = job.snapshot()
        snap.pop("id", None)
        return snap
    try:
        with open(os.path.join(_jobs_dir(), os.path.basename(job_id) + ".json"), encoding="utf-8") as f:
            d = json.load(f)
        d.pop("id", None)
        return d
    except (OSError, ValueError):
        return {"state": "failed", "step": "Steward doesn't know that install (it may have restarted). Try again.",
                "progress": 0, "log": []}


def wait(job_id, timeout=None):
    with _lock:
        job = _jobs.get(job_id)
    if job and job.thread:
        job.thread.join(timeout)
    return status(job_id)


def _run(job):
    try:
        runner = {"pack": _run_pack, "loader": _run_loader, "java": _run_java, "claude": _run_claude}[job.kind]
        final = runner(job, job.spec) or "Done."
        with _lock:
            job.state, job.step, job.progress = "done", final, 1.0
        job(None, final)
    except Exception as e:      # noqa: BLE001 - every failure ends the job with a plain message
        msg = str(e) if isinstance(e, UserError) else f"{type(e).__name__}: {e}"
        with _lock:
            job.state, job.step = "failed", msg
        job(None, "Failed: " + msg)
        if not isinstance(e, UserError):
            for line in traceback.format_exc().splitlines()[-12:]:
                _append_log(job.id, line)
    finally:
        _persist(job)


# ---------- runners ----------
def _run_java(job, spec):
    from steward.install import java
    path = java.ensure(spec["major"], job)
    job.result["java"] = path
    return f"Java {spec['major']} is ready."


def _run_claude(job, spec):
    from steward.install import claude_setup
    path = claude_setup.install(job)
    job.result["claude"] = path
    return "Claude Code is installed. Next: log in, or paste an API key."


def _run_loader(job, spec):
    from steward.install import java, loaders
    mc, lo = spec["mc_version"], spec["loader"]
    job(0.01, f"Getting Java {detect.java_major_for(mc)} for Minecraft {mc}")
    java_exe = java.ensure(detect.java_major_for(mc), util.scaled(job, 0.01, 0.3))
    name, server_dir = target(f"{lo}-{mc}")
    _mark(server_dir)
    job(0.3, f"Installing into {server_dir}")
    info = loaders.install(lo, mc, spec["loader_version"], server_dir, java_exe, util.scaled(job, 0.3, 0.92), name=name)
    configure(name, server_dir, info, pack={}, progress=job)
    _unmark(server_dir)
    job.result.update(name=name, server_dir=server_dir)
    return _final_note(server_dir, f"Installed {lo} for Minecraft {info.get('mc_version') or mc}.")


def _run_pack(job, spec):
    from steward.install import java, packs
    work = os.path.join(config.home(), "downloads", job.id)
    try:
        job(0.0, "Looking up the modpack")
        plan = packs.resolve(spec["source"], spec["id"], spec["version"], work, util.scaled(job, 0.0, 0.15))
        major = detect.java_major_for(plan["mc_version"])
        job(0.15, f"{plan['title']} {plan.get('version_name') or ''}: Minecraft {plan['mc_version']}, "
                  f"{plan['loader'] or 'vanilla'} {plan['loader_version']}. Getting Java {major}")
        java_exe = java.ensure(major, util.scaled(job, 0.15, 0.3))
        name, server_dir = target(plan["slug"] or plan["id"])
        _mark(server_dir)
        job(0.3, f"Installing into {server_dir}")
        res = packs.install(plan, server_dir, java_exe, util.scaled(job, 0.3, 0.93))
        configure(name, server_dir, res.get("info") or {}, progress=job,
                  pack={"source": plan["source"], "id": plan["id"], "version": plan["version"],
                        "name": plan["title"], "version_name": plan.get("version_name") or ""})
        _unmark(server_dir)
        job.result.update(name=name, server_dir=server_dir, manual=res.get("manual") or [],
                          skipped=len(res.get("skipped") or []))
        msg = f"Installed {plan['title']}."
        if res.get("manual"):
            from steward.install.packs import MANUAL_FILE
            msg += (f" {len(res['manual'])} mod(s) have to be downloaded by hand (their authors don't allow other "
                    f"apps to): the list is in {MANUAL_FILE} in the server folder.")
        return _final_note(server_dir, msg)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _final_note(server_dir, msg):
    from steward.install import eula
    if not eula.accepted(server_dir):
        msg += " Accept the Minecraft EULA for this server before the first start."
    return msg + " The white-list is on: add your players under Players before they join."


# ---------- the server folder ----------
def slugify(text):
    s = re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")
    return s[:40] or "server"


def _reusable(d):
    """A folder Steward may install into: missing, empty, only an eula.txt, or a failed Steward install."""
    try:
        items = set(os.listdir(d))
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return items <= {"eula.txt"} or MARKER in items


def target(slug):
    """(settings name, folder) for a new install."""
    s = config.load()
    cur = config.Instance(settings=s)
    if _reusable(cur.server_dir):
        return cur.name, cur.server_dir
    base = slugify(slug)
    name, i = base, 2
    root = os.path.join(config.home(), "servers")
    while name in s["servers"] or not _reusable(os.path.join(root, name)):
        name, i = f"{base}-{i}", i + 1
    return name, os.path.join(root, name)


def _mark(d):
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, MARKER), "w", encoding="utf-8") as f:
        f.write("Steward is installing a server here. If this file stays, the install didn't finish.\n")


def _unmark(d):
    try:
        os.remove(os.path.join(d, MARKER))
    except OSError:
        pass


def _total_ram_gb():
    try:
        import psutil
        return psutil.virtual_memory().total / 2 ** 30
    except Exception:
        return 8.0


def secure_properties(path):
    """RCON on with a fresh random password, and the settings a server reachable by strangers should have."""
    changes = {"online-mode": True, "white-list": True, "enforce-whitelist": True, "enable-rcon": True,
               "rcon.password": secrets.token_urlsafe(24)}
    if not props.read(path).get("rcon.port"):
        changes["rcon.port"] = 25575
    props.write(path, changes)
    return changes


def configure(name, server_dir, info, pack=None, progress=None):
    """Settings for a freshly installed server: loader, versions, heap, pack; RCON and safe defaults; active."""
    info = info if info.get("launch") else detect.server(server_dir)
    mods_dir = os.path.join(server_dir, "plugins" if info.get("loader") == "paper" else "mods")
    try:
        mods = len([f for f in os.listdir(mods_dir) if f.endswith(".jar")])
    except OSError:
        mods = 0
    gb = detect.default_memory_gb(mods, _total_ram_gb())
    entry = {"dir": server_dir, "loader": info.get("loader") or "", "mc_version": info.get("mc_version") or "",
             "loader_version": info.get("loader_version") or "", "memory_gb": gb}
    if pack is not None:
        entry["pack"] = pack
    config.update({"servers": {name: entry}, "active": name})
    secure_properties(os.path.join(server_dir, "server.properties"))
    util.report(progress, None, f"Settings: {gb} GB of memory for {mods} mods, RCON on, online-mode, white-list "
                                "and enforce-whitelist on. This is now the active server.")
    return entry
