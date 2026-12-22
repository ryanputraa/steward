"""Who is running a steward command: the owner at a terminal, or a Claude run the bridge started (and as whom).

The role must not come from anything the model can set. Environment variables can be changed by the command line
Claude types (STEWARD_ROLE=owner steward chatlog), so they only count when no Claude run is involved.

How a run is recognised:
    Before starting `claude`, the bridge writes a run file in Steward's secrets folder (secrets/runs/TOKEN.json:
    role, asker, thread, reply_to, expiry, and the pid of the claude process once it has started) and passes only
    the random TOKEN in the environment (STEWARD_RUN). Nothing Claude can reach can read that folder: every role's
    settings deny it, and guests and ops have no shell.
    A steward command looks at its ancestors (the shell Claude started, Claude itself, ...) and reads each one's
    environment as it was when that process started, which nothing the model types can change. The nearest
    ancestor that carries a STEWARD_RUN token whose run file names that ancestor's own pid is the run, and the run
    file says who is asking. A token that was copied into some inner process doesn't match its pid, so it doesn't
    count.

The rules:
    a verified run                       the role, asker, thread and reply target from its run file
    a STEWARD_RUN token anywhere (ours or an ancestor's) that doesn't verify, or an expired run
                                         a guest with no conversation: the most restricted there is
    no token anywhere                    the owner at a terminal (or Steward's own process). STEWARD_ROLE in the
                                         environment can only lower that (tests use it), never raise it.
Where the ancestors can't be read (no psutil and no /proc), only our own STEWARD_RUN is checked, without the pid.

The per-role command gate (refusal) and the regular expression check (risky_regex) are here too.
"""
import json
import os
import re
import secrets as _secrets
import time

from steward import fsutil

RANK = {"guest": 0, "op": 1, "owner": 2}
TOKEN_RE = re.compile(r"[A-Za-z0-9_-]{20,80}")


class Ctx:
    def __init__(self, role="owner", asker="", thread="", reply_to="@a", source="terminal", started=None,
                 home=None, server=None):
        self.role, self.asker, self.thread, self.reply_to = role, asker, thread, reply_to
        self.source, self.started, self.home, self.server = source, started, home, server

    @property
    def in_run(self):
        return self.source != "terminal"

    def __repr__(self):
        return f"Ctx({self.role}, asker={self.asker!r}, thread={self.thread!r}, source={self.source})"


# ---------- run files (written by the bridge) ----------
def runs_dir(home=None):
    if home:
        return os.path.join(home, "secrets", "runs")
    from steward import config
    return os.path.join(config.secrets_dir(), "runs")


def _run_path(token, home=None):
    return os.path.join(runs_dir(home), token + ".json")


def issue(role, thread="", asker="", reply_to="#none", ttl=3600.0):
    """A new run: writes its file and returns the token."""
    from steward import config
    token = _secrets.token_urlsafe(24)
    d = runs_dir()
    from steward.install import keys
    keys.secure_dir(os.path.dirname(d))         # the secrets folder: 700, or owner-only rights on Windows
    keys.secure_dir(d)
    now = time.time()
    _write(token, {"role": role, "thread": thread or "", "asker": asker or "", "reply_to": reply_to or "#none",
                   "started": now, "expires": now + float(ttl), "ttl": float(ttl), "pid": None,
                   "server": config.instance().name})
    prune()
    return token


def _write(token, data):
    p = _run_path(token)
    tmp = p + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f)
    fsutil.replace(tmp, p)


def read_run(token, home=None):
    if not token or not TOKEN_RE.fullmatch(token):
        return None
    try:
        with open(_run_path(token, home), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def bind(token, pid):
    """Records the pid of the claude process the run belongs to."""
    data = read_run(token)
    if data is not None:
        data["pid"] = int(pid) if pid else None
        now = time.time()
        data["started"] = now                    # a run may have waited for a free slot
        data["expires"] = now + float(data.get("ttl") or 3600)
        _write(token, data)


def revoke(token):
    try:
        os.remove(_run_path(token))
    except OSError:
        pass


def prune(now=None):
    """Deletes run files that expired more than an hour ago (left by a crash)."""
    now = now or time.time()
    d = runs_dir()
    try:
        names = os.listdir(d)
    except OSError:
        return
    for n in names:
        p = os.path.join(d, n)
        try:
            with open(p, encoding="utf-8") as f:
                exp = float((json.load(f) or {}).get("expires") or 0)
        except (OSError, ValueError, AttributeError, TypeError):
            exp = 0
        if exp < now - 3600:
            try:
                os.remove(p)
            except OSError:
                pass


# ---------- finding the run ----------
def _ancestors():
    """[(pid, environ dict)] from the parent outwards, or None when they can't be read."""
    try:
        import psutil
    except ImportError:
        psutil = None
    out = []
    if psutil is not None:
        try:
            p = psutil.Process(os.getpid()).parent()
            seen = set()
            while p is not None and p.pid not in seen and len(seen) < 64:
                seen.add(p.pid)
                try:
                    env = p.environ()
                except (psutil.Error, OSError):
                    env = None                       # not readable (another user's process, or the OS says no)
                out.append((p.pid, env))
                try:
                    p = p.parent()
                except psutil.Error:
                    break
            return out
        except Exception:
            pass
    if os.path.isdir("/proc/self"):
        pid, seen = os.getppid(), set()
        while pid > 0 and pid not in seen and len(seen) < 64:
            seen.add(pid)
            try:
                with open(f"/proc/{pid}/environ", "rb") as f:
                    raw = f.read().split(b"\0")
                env = dict(x.decode("utf-8", "replace").split("=", 1) for x in raw if b"=" in x)
            except OSError:
                env = None
            out.append((pid, env))
            try:
                with open(f"/proc/{pid}/stat", "rb") as f:
                    stat = f.read().decode("ascii", "replace")
                pid = int(stat.rsplit(")", 1)[1].split()[1])
            except (OSError, ValueError, IndexError):
                break
        return out
    return None


_ANCESTRY = {}


def _run_from_ancestry():
    """("run", data, home) for a verified run, ("bad",) when a token is around but doesn't verify, ("weak",) when
    a token is around but the process it should belong to can't be read (our own token is checked without the
    pid then), ("none",) when there's no token among the ancestors, or None when the ancestors can't be read at
    all. Cached: ancestors don't change."""
    pid = os.getpid()
    if pid in _ANCESTRY:
        return _ANCESTRY[pid]
    chain = _ancestors()
    if chain is None:
        res = None
    else:
        res, saw, blind = ("none",), False, False
        for apid, env in chain:
            if env is None:
                blind = True
                continue
            token = env.get("STEWARD_RUN")
            if not token:
                continue
            saw = True
            home = os.path.abspath(os.path.expanduser(env.get("STEWARD_HOME") or os.path.join("~", "Steward")))
            data = read_run(token, home)
            if data is not None and data.get("pid") == apid:
                res = ("run", data, home)
                break
        else:
            if saw:
                res = ("weak",) if blind else ("bad",)
    _ANCESTRY[pid] = res
    return res


GUEST_NOBODY = dict(role="guest", asker="", thread="", reply_to="#none", source="invalid")


def current():
    """The Ctx for this process."""
    found = _run_from_ancestry()
    own = os.environ.get("STEWARD_RUN") or ""
    data, home = None, None
    if found is not None and found[0] == "run":
        data, home = found[1], found[2]
    elif found is not None and found[0] == "bad":
        return Ctx(**GUEST_NOBODY)
    elif found is not None and found[0] == "weak":
        data = read_run(own) if own else None      # under a run for sure: no valid token of our own = a guest
        if data is None:
            return Ctx(**GUEST_NOBODY)
    elif own:
        if found is not None:
            return Ctx(**GUEST_NOBODY)        # a token no ancestor carries: made up or copied
        data = read_run(own)                  # ancestors unreadable: our own token, without the pid check
        if data is None:
            return Ctx(**GUEST_NOBODY)
    if data is not None:
        if float(data.get("expires") or 0) < time.time():
            return Ctx(**GUEST_NOBODY)
        role = data.get("role") if data.get("role") in RANK else "guest"
        return Ctx(role, str(data.get("asker") or ""), str(data.get("thread") or ""),
                   str(data.get("reply_to") or "#none"), "run", data.get("started"), home, data.get("server"))
    # the owner at a terminal, or Steward's own process: the environment may only lower the role
    env_role = os.environ.get("STEWARD_ROLE") or "owner"
    role = env_role if env_role in RANK else "guest"
    return Ctx(role, os.environ.get("STEWARD_ASKER") or "", os.environ.get("STEWARD_THREAD") or "",
               os.environ.get("STEWARD_REPLY_TO") or "@a", "terminal")


def export(ctx):
    """Puts the verified values in this process's environment, so every module (and anything it starts) reads
    the same ones."""
    if not ctx.in_run:
        return
    if ctx.home:
        os.environ["STEWARD_HOME"] = ctx.home
    os.environ.update(STEWARD_ROLE=ctx.role, STEWARD_ASKER=ctx.asker, STEWARD_THREAD=ctx.thread,
                      STEWARD_REPLY_TO=ctx.reply_to)


def at_least(ctx, role):
    return RANK.get(ctx.role, 0) >= RANK[role]


# ---------- which commands each role may run ----------
# Guests: read-only lookups only. Expensive builds (knowledge build, decompile, world index) and anything that
# writes are refused; memory writes only to their own private conversation's notes.
GUEST_TOOLS = {"lookup", "modinfo", "recipes", "loot", "quests", "source", "chatlog", "memory", "chat",
               "knowledge"}
# Ops: Steward's tools, but not the ones that change Steward itself, hand out more access, or run new code.
OP_REFUSED = {"hosting", "run", "quit", "panel", "setup", "install", "ask", "settings", "stop"}
OWNER_ONLY = "That's for {owner} only (from the control panel or a terminal), not from the game."
GUEST_ONLY_READ = "Guests only get the read-only lookups; an op can help with that."


def refusal(ctx, name, args):
    """None when ctx may run `steward NAME ARGS`, else the reason to print."""
    if ctx.role == "owner" or name in (None, "", "-h", "--help", "help", "-V", "--version", "version"):
        return None
    args = list(args or [])
    first = args[0] if args else ""
    if ctx.role == "op":
        if name in OP_REFUSED:
            return OWNER_ONLY
        if name == "backup" and first == "restore":
            return OWNER_ONLY
        if name == "patch" and first == "stage":
            return OWNER_ONLY
        return None
    # guest
    if name not in GUEST_TOOLS:
        return GUEST_ONLY_READ
    if name == "knowledge" and first not in ("", "status"):
        return GUEST_ONLY_READ
    if name in ("chatlog", "source"):
        pattern = " ".join(args[1:]) if first == "search" else ""
        bad = risky_regex(pattern) if pattern else None
        if bad:
            return bad
    return None


NESTED = re.compile(r"\((?:[^()\\]|\\.)*[+*}](?:[^()\\]|\\.)*\)\s*[+*{]")
BACKREF = re.compile(r"\\[1-9]|\(\?P=")


def risky_regex(pattern):
    """A reason to refuse a regular expression from a guest that could take minutes (nested repeats such as
    (a+)+, backreferences, or a very long one), else None."""
    if len(pattern) > 200:
        return "That pattern is too long; use a shorter one."
    if NESTED.search(pattern) or BACKREF.search(pattern):
        return "That pattern could take ages to run (a repeat inside a repeat); use a simpler one."
    return None
