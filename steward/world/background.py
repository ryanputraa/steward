"""Running heavy work without getting in the server's way, on any OS.

    lower_priority()              this process: idle priority on Windows (with background mode: low disk and memory
                                  priority too), nice 19 and idle I/O on Linux and macOS
    wait_for_memory(gb, ...)      holds off while the computer has less free memory than that
    spawn(args, log_path)         starts a detached, low-priority copy of a steward command and returns at once

Used by the world index and the source decompiler, which read gigabytes while the server runs on the same laptop.
"""
import os
import subprocess
import sys
import time

try:
    import psutil
except ImportError:
    psutil = None

WIN = sys.platform.startswith("win")
IDLE_PRIORITY_CLASS = 0x00000040
PROCESS_MODE_BACKGROUND_BEGIN = 0x00100000
CREATE_NO_WINDOW = 0x08000000
DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200


def lower_priority():
    """Lowest CPU (and where the OS allows, disk) priority for this process. Never fails."""
    if WIN:
        try:
            import ctypes
            k = ctypes.windll.kernel32
            h = k.GetCurrentProcess()
            # background mode lowers processor, disk and memory priority; it implies idle CPU priority
            if not k.SetPriorityClass(h, PROCESS_MODE_BACKGROUND_BEGIN):
                k.SetPriorityClass(h, IDLE_PRIORITY_CLASS)
        except Exception:
            pass
        return
    try:
        os.nice(19 - os.nice(0))
    except (OSError, AttributeError):
        pass
    if psutil is not None:
        try:
            p = psutil.Process()
            if hasattr(psutil, "IOPRIO_CLASS_IDLE"):
                p.ionice(psutil.IOPRIO_CLASS_IDLE)
        except (psutil.Error, OSError, AttributeError, ValueError):
            pass


def free_gb():
    if psutil is None:
        return None
    try:
        return psutil.virtual_memory().available / 2 ** 30
    except Exception:
        return None


def total_gb():
    if psutil is None:
        return None
    try:
        return psutil.virtual_memory().total / 2 ** 30
    except Exception:
        return None


def wait_for_memory(gb=4.0, max_wait_s=1800, poll_s=5.0):
    """Waits until at least gb of memory is free (scaled down on small computers: never more than 15% of the
    total). Gives up after max_wait_s (None: waits for ever) and carries on. True if memory was there."""
    total = total_gb()
    if total:
        gb = min(gb, max(0.5, total * 0.15))
    t0 = time.time()
    while True:
        free = free_gb()
        if free is None or free >= gb:
            return True
        if max_wait_s is not None and time.time() - t0 >= max_wait_s:
            return False
        time.sleep(poll_s)


def spawn(args, log_path, cwd=None):
    """Runs `python -m steward ARGS...` detached, its output appended to log_path, and returns the process id.
    The child is in its own session / process group, so it outlives the caller. On Windows it starts at idle
    priority; elsewhere the command must call lower_priority() itself (the world index and decompiler do)."""
    os.makedirs(os.path.dirname(log_path), exist_ok=True)
    out = open(log_path, "a", encoding="utf-8")
    cmd = [sys.executable, "-m", "steward"] + list(args)
    pkg_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    env = dict(os.environ)
    env["PYTHONPATH"] = pkg_root + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    kw = dict(cwd=cwd or pkg_root, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, env=env)
    if WIN:
        p = subprocess.Popen(cmd, creationflags=IDLE_PRIORITY_CLASS | CREATE_NO_WINDOW | DETACHED_PROCESS
                             | CREATE_NEW_PROCESS_GROUP, **kw)
    else:
        # no preexec_fn (unsafe in a process with threads): the child lowers its own priority first thing
        p = subprocess.Popen(cmd, start_new_session=True, **kw)
    out.close()
    return p.pid


def alive(pid):
    if not pid:
        return False
    if psutil is not None:
        try:
            return psutil.pid_exists(int(pid)) and psutil.Process(int(pid)).status() != psutil.STATUS_ZOMBIE
        except (psutil.Error, ValueError):
            return False
    if WIN:
        return False
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError):
        return False
