"""Steward's settings and folders.

Everything Steward needs to know about this computer, this server and its owner lives in one file,
Steward/steward.json, with the defaults below filled in for anything missing. Nothing else in Steward hard codes a
path, a port, a loader, a version, a pack, a domain or a name.

    from steward import config
    s = config.load()                 # the settings, defaults merged in
    inst = config.instance()          # the active server: its folders and settings
    inst.server_dir, inst.data_dir, inst.log_file, inst.props_file ...

The home folder is ~/Steward (STEWARD_HOME overrides it, which the tests use).
"""
import copy
import json
import os
import sys
import threading

from steward import fsutil

DEFAULTS = {
    "owner": "",                     # the owner's name, as Claude should call them ("the owner" when empty)
    "active": "main",                # which entry of "servers" is the active server
    "servers": {},                   # name -> server settings (see SERVER_DEFAULTS)
    "claude": {
        "command": "",               # path to the claude CLI; empty = find it on PATH and in the usual places
        "auth": "account",           # "account" (the user's own Claude Code login) or "api_key" (secrets/api_key)
        "model": "sonnet",
        "effort": "medium",          # low was no faster when I tested it, and got things wrong
        "cache_ttl": "1h",           # with an API key Claude Code drops to a 5 minute cache unless asked
        "max_parallel": 3,           # conversations answering at the same time
        "timeout_min": 30,           # one request may run this long
        "session_max_tokens": 60000, # start a fresh session past this; notes and recent exchanges carry over
        "idle_reset_min": 15,        # and after this long without a request in that conversation
        "side_after_s": 45,          # public chat questions get answered on the side after the main run is busy this long
    },
    "bridge": {
        "enabled": True,
        "wake_words": ["claude"],    # a message that starts or ends with one of these wakes Claude in public chat
        "listening": True,
        "persona": "plain",
        "guard": "off",              # cheat guard: off, soft (ask first), hard (refuse)
        "ops_full_access": False,    # True: ops get the owner's full Claude Code access, not just the server's
        "quiet_s": 3.0,              # a burst of messages ends after this much quiet
        "max_wait_s": 10.0,          # and is sent at the latest this long after its first message
        "window_s": 45.0,            # follow-up window after an answer
        "window_max_s": 300.0,
        "history": 25,               # public chat lines sent along for context
        "recent": 6,                 # exchanges kept per conversation across session resets
        "op_per_hour": 60,
        "guest_per_hour": 20,
        "guest_per_day": 120,
        "total_per_hour": 300,
        # money caps for requests from the game, in US dollars (with a Claude account it's the API-price figure
        # Claude Code reports, which tracks how fast the plan's limits are used up). 0 turns a cap off.
        "guest_usd_per_day": 1.0,    # one guest, per day
        "op_usd_per_day": 5.0,       # one op, per day
        "game_usd_per_day": 10.0,    # everything asked from the game together, per day
        "guest_usd_per_run": 0.25,   # one answer stops when it costs this much (needs a Claude Code that can)
        "op_usd_per_run": 1.0,
        "guest_max_turns": 12,       # tool steps in one answer
        "op_max_turns": 40,
        "ops_web": False,            # True: ops' conversations may use WebFetch and WebSearch
        "watchdog_access": "op",     # what the watchdog's Claude may do: op (the server folder) or owner (everything)
        "name_color": "#D97757",     # Claude's name in chat
        "display_name": "Claude",
    },
    "schedule": {
        "auto_restart_on_crash": True,
        "crash_restarts": 3,         # at most this many automatic restarts...
        "crash_window_min": 30,      # ...within this many minutes, then Claude investigates instead
        "nightly_restart": "04:00",  # local time, "" for none
        "nightly_min_uptime_h": 12,  # skip the nightly restart if the server restarted within this many hours
        "quiet_restart_uptime_h": 20,# restart while nobody is on once it has been up this long
        "empty_for_min": 10,         # nobody online this long counts as quiet
        "max_delay_h": 3,            # how far players can push the nightly restart back
        "warn_minutes": [10, 5, 1],
        "backup_every_min": 60,
        "backup_keep_days": 14,
        "backup_when_empty": False,  # also back up while nobody is on (nothing changes, so off by default)
        "world_index_every_min": 10,
        "start_at_login": True,
        "start_server_with_steward": True,
    },
    "panel": {
        "port": 8765,
        "https_port": 8443,
        "remote": False,             # serve other devices (LAN, phones); needs a password
        "https": False,              # serve HTTPS on https_port too (for access from outside)
    },
    "hosting": {
        "public_address": "",        # a domain or IP players use; empty = LAN only
        "ddns": {"provider": "", "domain": "", "every_min": 15},   # duckdns, cloudflare, namecheap
        "upnp": False,               # ask the router to forward the game port
        "lets_encrypt": False,       # get a certificate for public_address (needs port 80 forwarded)
    },
    "knowledge": {
        "decompile": "off",          # off, on, or auto (when the computer has 12 GB of RAM or more). Some mods'
                                     # licences don't allow decompiling, so check before turning it on
        "rebuild_on_pack_change": True,
        "decompile_also": [],        # mod ids to decompile even when they look like libraries
    },
    "diagnostics": {
        "flight_recorder": True,     # Java Flight Recorder, last hour kept
        "lag_catcher": True,
        "pregen_when_empty": False,  # needs Chunky in the pack
        "pregen_radius": 5000,
    },
}

SERVER_DEFAULTS = {
    "dir": "",                       # absolute path; default Steward/servers/<name>
    "loader": "",                    # vanilla, fabric, quilt, neoforge, forge, paper (detected when empty)
    "mc_version": "",
    "loader_version": "",
    "java": "",                      # path to java; empty = Steward's runtime for this Minecraft version
    "memory_gb": 0,                  # heap; 0 = pick from the computer's RAM and the pack size
    "jvm_args": [],                  # extra flags, added after the pack's own
    "priority": "above_normal",      # normal, above_normal, high
    "pack": {},                      # {"source": "modrinth"|"curseforge"|"manual", "id": ..., "version": ..., "name": ...}
    "patches": [],                   # mod patches: see steward/modpatch.py
    "allow_jvm_hooks": False,        # let the pack's JVM argument files use -javaagent, -agentlib/-agentpath,
                                     # -XX:OnError, -XX:OnOutOfMemoryError or -XX:VMOptionsFile (each runs code
                                     # or a command on this computer); off: the server won't start with them
    "command": [],                   # a start command of your own (list of words); empty = Steward builds one.
                                     # Steward's heap and Flight Recorder flags are NOT added to it.
}

_lock = threading.RLock()


def home():
    return os.path.abspath(os.path.expanduser(os.environ.get("STEWARD_HOME") or os.path.join("~", "Steward")))


def settings_file():
    return os.path.join(home(), "steward.json")


def secrets_dir():
    return os.path.join(home(), "secrets")


def runtime_dir():
    return os.path.join(home(), "runtime")


def logs_dir():
    return os.path.join(home(), "logs")


def _merge(base, over):
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict) and k != "servers":
            out[k] = _merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def load():
    """The settings, with defaults for anything missing."""
    with _lock:
        try:
            with open(settings_file(), encoding="utf-8") as f:
                saved = json.load(f)
        except (OSError, ValueError):
            saved = {}
        s = _merge(DEFAULTS, saved)
        s["servers"] = {n: _merge(SERVER_DEFAULTS, v) for n, v in (saved.get("servers") or {}).items()}
        return s


def save(s):
    """Writes the settings (atomically). Defaults are written too, so the file documents itself."""
    with _lock:
        os.makedirs(home(), exist_ok=True)
        tmp = settings_file() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(s, f, indent=2)
        fsutil.replace(tmp, settings_file())


def update(changes):
    """Merges changes (a nested dict) into the saved settings and returns the result."""
    with _lock:
        cur = load()
        changes = dict(changes)
        servers = changes.pop("servers", None)
        s = _merge(cur, changes)
        for n, v in (servers or {}).items():
            s["servers"][n] = _merge(cur["servers"].get(n) or SERVER_DEFAULTS, v)
        save(s)
        return s


def get(path, default=None):
    """One setting by dotted path, e.g. get("bridge.guard")."""
    cur = load()
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return cur


def set_value(path, value):
    parts = path.split(".")
    change = value
    for part in reversed(parts):
        change = {part: change}
    return update(change)


class Instance:
    """The active server: its folders and its settings."""

    def __init__(self, name=None, settings=None):
        s = settings or load()
        self.name = name or s.get("active") or "main"
        self.settings = s
        self.cfg = s["servers"].get(self.name) or _merge(SERVER_DEFAULTS, {})
        self.server_dir = os.path.abspath(self.cfg.get("dir") or os.path.join(home(), "servers", self.name))
        self.data_dir = os.path.join(home(), "data", self.name)
        self.sources_dir = os.path.join(home(), "sources", self.name)
        self.backups_dir = os.path.join(home(), "backups", self.name)

    # the server's own files
    def path(self, *parts):
        return os.path.join(self.server_dir, *parts)

    @property
    def log_file(self):
        return self.path("logs", "latest.log")

    @property
    def props_file(self):
        return self.path("server.properties")

    @property
    def mods_dir(self):
        return self.path("plugins") if self.cfg.get("loader") == "paper" else self.path("mods")

    @property
    def world_dir(self):
        from steward import props
        return self.path(props.read(self.props_file).get("level-name") or "world")

    @property
    def inbox_dir(self):
        """Where the companion mod drops /claude requests and its data dumps (relative to the server folder)."""
        return self.path("steward", "inbox")

    @property
    def dumps_dir(self):
        return self.path("steward", "dumps")

    # Steward's data about this server
    def data(self, *parts):
        return os.path.join(self.data_dir, *parts)

    @property
    def knowledge_dir(self):
        return self.data("knowledge")

    def ensure(self):
        for d in (self.server_dir, self.data_dir, self.knowledge_dir, self.data("memory"), self.backups_dir):
            os.makedirs(d, exist_ok=True)
        return self


def instance(name=None):
    return Instance(name)


def owner_name():
    return load().get("owner") or "the owner"


def is_windows():
    return sys.platform.startswith("win")


def is_mac():
    return sys.platform == "darwin"
