"""Diagnostics: the flight recorder lookback, the lag catcher, heap advice, and pregeneration while nobody is on."""
import os
import shutil
import subprocess
import sys

WIN = sys.platform.startswith("win")
NO_WINDOW = 0x08000000


def jdk_tool(name, inst=None):
    """Path to a JDK tool (jfr, jcmd) next to the java the server runs with, else on PATH, else None."""
    from steward import config, server
    inst = inst or config.instance()
    exe = name + (".exe" if WIN else "")
    try:
        java = server.java_path(inst)
    except Exception:
        java = None
    cands = []
    if java and os.path.isabs(java):
        cands.append(os.path.join(os.path.dirname(java), exe))
    elif java:
        found = shutil.which(java)
        if found:
            cands.append(os.path.join(os.path.dirname(os.path.realpath(found)), exe))
    for c in cands:
        if os.path.exists(c):
            return c
    return shutil.which(name)


def run(args, timeout=300):
    kw = {"creationflags": NO_WINDOW} if WIN else {}
    return subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                          **kw)
