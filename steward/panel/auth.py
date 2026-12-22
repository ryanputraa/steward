"""Who may use the panel.

On the computer Steward runs on (a request from 127.0.0.1 or ::1, to the panel's own address) no login is needed.
Every other device logs in with the panel password, which can only be set or cleared from the computer itself.
The password is kept as a PBKDF2-SHA256 hash in secrets/panel.json, with the logins (only a hash of each login
cookie is stored). Wrong passwords are rate limited per address and in total.
"""
import collections
import hashlib
import hmac
import json
import os
import secrets
import threading
import time

from steward import config
from steward import fsutil

ITERATIONS = 600_000
SESSION_DAYS = 30
COOKIE = "steward_sid"
# an address that gets the password wrong TRIES times in WINDOW seconds is refused for the rest of the window;
# when everyone together gets it wrong ALL times, logins from other devices pause for the window
TRIES, ALL, WINDOW = 5, 30, 15 * 60
LOCAL_ADDRESSES = {"127.0.0.1", "::1", "::ffff:127.0.0.1"}

_lock = threading.RLock()
_failures = collections.defaultdict(list)


def _file():
    return os.path.join(config.secrets_dir(), "panel.json")


def _load():
    try:
        with open(_file(), encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = {}
    d.setdefault("password", "")
    d.setdefault("sessions", {})
    return d


def _save(d):
    os.makedirs(config.secrets_dir(), exist_ok=True)
    tmp = _file() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, indent=1)
    if os.name != "nt":
        os.chmod(tmp, 0o600)
    fsutil.replace(tmp, _file())


def hash_password(pw, salt=None, iterations=None):
    iterations = iterations or ITERATIONS
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", pw.encode("utf-8"), salt.encode(), iterations).hex()
    return f"pbkdf2_sha256${iterations}${salt}${digest}"


def verify_password(pw, stored):
    try:
        algo, iterations, salt, _ = stored.split("$")
        if algo != "pbkdf2_sha256":
            return False
        return hmac.compare_digest(hash_password(pw, salt, int(iterations)), stored)
    except (ValueError, AttributeError):
        return False


def password_set():
    return bool(_load()["password"])


def set_password(pw):
    """Sets (or with an empty pw, turns off) the password. Either way everyone is logged out."""
    with _lock:
        d = _load()
        d["password"] = hash_password(pw) if pw else ""
        d["sessions"] = {}
        _save(d)


def _sid_key(sid):
    return hashlib.sha256(sid.encode()).hexdigest()


def new_session():
    sid = secrets.token_urlsafe(32)
    now = time.time()
    with _lock:
        d = _load()
        d["sessions"] = {k: v for k, v in d["sessions"].items() if v > now}
        d["sessions"][_sid_key(sid)] = now + SESSION_DAYS * 86400
        _save(d)
    return sid


def end_session(sid):
    if not sid:
        return
    with _lock:
        d = _load()
        if d["sessions"].pop(_sid_key(sid), None):
            _save(d)


def session_ok(sid):
    if not sid:
        return False
    exp = _load()["sessions"].get(_sid_key(sid))
    return bool(exp and exp > time.time())


def cookie_sid(cookie_header):
    for part in (cookie_header or "").split(";"):
        k, _, v = part.strip().partition("=")
        if k == COOKIE and v:
            return v
    return None


def is_local(ip):
    return ip in LOCAL_ADDRESSES


def local_host_ok(host, ports):
    """A request from this computer must name the panel's own address: a website open in the computer's browser
    could otherwise point a name of its own at 127.0.0.1 (DNS rebinding) and use the panel without a login."""
    host = (host or "").lower()
    names = ("127.0.0.1", "localhost", "[::1]")
    return any(host == f"{n}:{p}" for n in names for p in ports)


def access(ip, host, cookie_header, ports):
    """'ok', 'login' (needs to log in) or 'bad_host' for a request."""
    if is_local(ip):
        return "ok" if local_host_ok(host, ports) else "bad_host"
    return "ok" if session_ok(cookie_sid(cookie_header)) else "login"


def login(ip, password):
    """(ok, error, http status, sid)."""
    stored = _load()["password"]
    if not stored:
        return False, "Logging in from other devices is off. Set a password in the panel on the computer Steward runs on.", 403, None
    now = time.time()
    with _lock:
        for k in list(_failures):
            _failures[k] = [t for t in _failures[k] if now - t < WINDOW]
            if not _failures[k]:
                del _failures[k]
        if len(_failures.get(ip, ())) >= TRIES or sum(len(v) for v in _failures.values()) >= ALL:
            return False, "Too many wrong passwords. Try again in 15 minutes.", 429, None
    if not verify_password(password or "", stored):
        with _lock:
            _failures[ip].append(now)
        time.sleep(1)
        return False, "Wrong password.", 401, None
    with _lock:
        _failures.pop(ip, None)
    return True, "", 200, new_session()


def reset_failures():
    with _lock:
        _failures.clear()
