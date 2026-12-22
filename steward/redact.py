"""Keeps secrets out of everything Steward writes or posts: the game chat, the logs, the action log.

    redact.text("...")                the text with any secret in it replaced by [hidden]
    redact.text("...", loose=False)   for the game chat: known values and key shapes only

Two kinds of match: the shapes secrets come in (Anthropic API keys, "password=..." and the like, CurseForge
keys), and the exact values Steward itself keeps (every small file in the secrets folder: the API key, DDNS
tokens, the CurseForge key; and the active server's RCON password). The known values are re-read at most once
a minute. Nothing here raises: when something can't be read, the shapes still apply.
"""
import os
import re
import threading
import time

KEYS = re.compile(r"sk-ant-[A-Za-z0-9_\-]{8,}|\$2[aby]\$\d\d\$[./A-Za-z0-9]{40,}")
SHAPES = re.compile(
    r"sk-ant-[A-Za-z0-9_\-]{8,}"
    r"|\$2[aby]\$\d\d\$[./A-Za-z0-9]{40,}"                                   # CurseForge keys
    r"|(?P<k>(?:ANTHROPIC_API_KEY|ANTHROPIC_AUTH_TOKEN|STEWARD_RUN|rcon\.password|api[_-]?key|token|"
    r"password|passwd|secret)\s*[=:]\s*)\S+", re.I)
MIN_LEN = 8
_cache = {"at": 0.0, "values": ()}
_lock = threading.Lock()


def _read_small(path, limit=4096):
    try:
        if os.path.getsize(path) > limit:
            return ""
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return ""


def known(now=None):
    """The secret values Steward keeps, longest first (so a key that contains another is hidden whole)."""
    now = now or time.time()
    with _lock:
        if now - _cache["at"] < 60:
            return _cache["values"]
    values = set()
    try:
        from steward import config
        d = config.secrets_dir()
        for name in os.listdir(d):
            p = os.path.join(d, name)
            if os.path.isfile(p) and not name.endswith((".json", ".tmp", ".pem", ".crt", ".key")):
                v = _read_small(p)
                if v and "\n" not in v:
                    values.add(v)
        try:
            from steward import props
            pw = (props.read(config.instance().path("server.properties")) or {}).get("rcon.password") or ""
            if pw:
                values.add(pw)
        except Exception:
            pass
    except Exception:
        pass
    vals = tuple(sorted((v for v in values if len(v) >= MIN_LEN), key=len, reverse=True))
    with _lock:
        _cache.update(at=now, values=vals)
    return vals


def forget():
    """Re-read the known values next time (after a key was saved)."""
    with _lock:
        _cache["at"] = 0.0


def text(s, values=None, loose=True):
    """loose=False (for the game chat) skips the "password: ..." shapes, which ordinary talk can match."""
    s = str(s)
    for v in known() if values is None else values:
        if v in s:
            s = s.replace(v, "[hidden]")
    if not loose:
        return KEYS.sub("[hidden]", s)
    return SHAPES.sub(lambda m: (m.group("k") or "") + "[hidden]", s)
