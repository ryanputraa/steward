"""Small secrets in Steward/secrets/ (API keys, tokens), readable only by the user who runs Steward.

On macOS and Linux the files are created with mode 600. On Windows the secrets folder sits in the user's profile,
which other users can't read; icacls additionally removes inherited access from the file when it's available.
"""
import os
import re
import subprocess
import sys

from steward import config
from steward import fsutil

NAME = re.compile(r"[A-Za-z0-9_.\-]{1,60}")


def path(name):
    if not NAME.fullmatch(name) or name.startswith("."):
        raise ValueError(f"bad secret name {name!r}")
    return os.path.join(config.secrets_dir(), name)


def read(name):
    try:
        with open(path(name), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def write(name, value):
    d = config.secrets_dir()
    secure_dir(d)
    p = path(name)
    tmp = p + ".tmp"
    try:
        os.remove(tmp)
    except OSError:
        pass
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(value.strip() + "\n")
    fsutil.replace(tmp, p)
    if os.name != "nt":
        os.chmod(p, 0o600)
    else:
        restrict_windows(p)
    try:
        from steward import redact
        redact.forget()                  # the new value is hidden from chat and logs straight away
    except Exception:
        pass
    return p


def delete(name):
    try:
        os.remove(path(name))
        return True
    except OSError:
        return False


_secured = set()


def secure_dir(d):
    """Creates the secrets folder (or one inside it) readable only by this user: mode 700 on macOS and Linux; on
    Windows, once per process, inherited rights dropped and full control for this user, inherited by everything
    made in it later (run files, the TLS key). Under the user profile it is private anyway; elsewhere (STEWARD_HOME
    on another drive, where Authenticated Users can read new folders) this is what keeps it private."""
    os.makedirs(d, exist_ok=True)
    if os.name != "nt":
        try:
            os.chmod(d, 0o700)
        except OSError:
            pass
        return
    if d not in _secured:
        _secured.add(d)
        restrict_windows(d, folder=True)


def restrict_windows(p, folder=False):
    """Owner-only access on Windows (best effort): drop inherited rights, grant the current user full control
    (for a folder, inherited by what is in it)."""
    if not sys.platform.startswith("win"):
        return False
    user = os.environ.get("USERNAME")
    if not user:
        return False
    # DOMAIN\\user: a bare name can match a different (local) account on a computer joined to a domain
    domain = os.environ.get("USERDOMAIN")
    who = f"{domain}\\{user}" if domain else user
    try:
        r = subprocess.run(["icacls", p, "/inheritance:r", "/grant:r", f"{who}:" + ("(OI)(CI)F" if folder else "F")],
                           capture_output=True,
                           timeout=20, creationflags=0x08000000)
        return r.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False
