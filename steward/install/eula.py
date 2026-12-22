"""The Minecraft EULA. Steward never accepts it on its own: accept() is only called when the user ticks
"I accept the Minecraft EULA" in the setup wizard, or answers yes in `steward setup`. Installs leave eula.txt alone.
"""
import os
import re
import time

from steward import fsutil

EULA_URL = "https://aka.ms/MinecraftEULA"


def _file(inst):
    base = inst if isinstance(inst, str) else inst.server_dir
    return os.path.join(base, "eula.txt")


def accepted(inst):
    """True when the server folder's eula.txt says eula=true."""
    try:
        with open(_file(inst), encoding="utf-8", errors="replace") as f:
            return bool(re.search(r"^\s*eula\s*=\s*true\s*$", f.read(), re.M | re.I))
    except OSError:
        return False


def accept(inst):
    """Writes eula=true, noting that the user accepted it in Steward and when. Call only on the user's own action."""
    path = _file(inst)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    text = (f"#By changing the setting below to TRUE you are indicating your agreement to our EULA ({EULA_URL}).\n"
            f"#The user accepted the Minecraft EULA in Steward on {time.strftime('%Y-%m-%d %H:%M:%S %z').strip()}\n"
            "eula=true\n")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    fsutil.replace(tmp, path)
    return path
