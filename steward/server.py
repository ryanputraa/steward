"""The Minecraft server process: find it, start it, stop it.

The server runs detached from Steward (its own process group / session), so Steward can restart without
stopping the game. Its console output goes to data/<server>/console.log; Steward talks to it over RCON and
reads logs/latest.log.
"""
import os
import re
import shutil
import subprocess
import sys
import time

from steward import config, detect

try:
    import psutil
except ImportError:          # the installer always installs it; this keeps imports working in odd setups
    psutil = None

WIN = sys.platform.startswith("win")
NO_WINDOW = 0x08000000
NEW_GROUP = 0x00000200
BREAKAWAY = 0x01000000
PRIORITY = {"normal": 0, "above_normal": -5, "high": -10}


def _same_path(a, b):
    try:
        return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))
    except OSError:
        return False


def find(inst=None):
    """The running server's process (a java process whose working directory is the server folder), or None."""
    if psutil is None:
        return None
    inst = inst or config.instance()
    pid_file = inst.data("server.pid")
    try:
        with open(pid_file, encoding="utf-8") as f:
            pid, created = f.read().split()
        p = psutil.Process(int(pid))
        if abs(p.create_time() - float(created)) < 1 and alive(p):
            return p
    except (OSError, ValueError, psutil.Error):
        pass
    for p in psutil.process_iter(["name"]):
        try:
            if "java" in (p.info["name"] or "").lower() and _same_path(p.cwd(), inst.server_dir):
                _remember(inst, p)
                return p
        except (psutil.Error, OSError):
            continue
    return None


def alive(proc):
    """True while the process runs. A server Steward started and that has exited stays a zombie until reaped
    (psutil's is_running() still says True then), so a zombie child is reaped here and counts as gone."""
    try:
        if not proc.is_running():
            return False
        if proc.status() == psutil.STATUS_ZOMBIE:
            try:
                os.waitpid(proc.pid, os.WNOHANG)
            except (ChildProcessError, OSError, AttributeError):
                pass
            return False
        return True
    except psutil.Error:
        return False


def _remember(inst, p):
    try:
        os.makedirs(inst.data_dir, exist_ok=True)
        with open(inst.data("server.pid"), "w", encoding="utf-8") as f:
            f.write(f"{p.pid} {p.create_time()}")
    except (OSError, psutil.Error):
        pass


def java_path(inst):
    """The java to run this server with: the configured one, Steward's runtime for the version, or PATH."""
    if inst.cfg.get("java") and os.path.exists(inst.cfg["java"]):
        return inst.cfg["java"]
    from steward.install import java          # one place knows where Steward's Java lives and what it's called
    found = java.find(detect.java_major_for(inst.cfg.get("mc_version")))
    return found or shutil.which("java") or "java"


def heap_gb(inst):
    if inst.cfg.get("memory_gb"):
        return int(inst.cfg["memory_gb"])
    total = psutil.virtual_memory().total / 2 ** 30 if psutil else 8
    return detect.default_memory_gb(detect.count_mods(inst), total)


def jvm_flags(inst):
    """Steward's flags, added after the pack's own (the last -Xmx wins)."""
    flags = []
    if inst.cfg.get("memory_gb") or not _pack_sets_heap(inst):
        gb = heap_gb(inst)
        flags += [f"-Xms{max(1, gb // 2)}G", f"-Xmx{gb}G"]
    if config.get("diagnostics.flight_recorder", True):
        os.makedirs(inst.path("logs", "jfr"), exist_ok=True)
        flags += ["-XX:StartFlightRecording=name=steward,disk=true,maxage=1h,dumponexit=true,"
                  "filename=logs/jfr/last_run.jfr,settings=default",
                  "-XX:FlightRecorderOptions=repository=logs/jfr"]
    flags += list(inst.cfg.get("jvm_args") or [])
    return flags


def _pack_sets_heap(inst):
    try:
        with open(inst.path("user_jvm_args.txt"), encoding="utf-8", errors="replace") as f:
            return "-Xmx" in f.read()
    except OSError:
        return False


# JVM flags that run a command or load code on this computer outside the pack's own jars. Ops can't edit the
# argument files from the game (the bridge denies it), and this is the check behind that: a flag like these
# appearing in one of them stops the server from starting until the owner allows it (allow_jvm_hooks).
HOOK_FLAGS = ("-XX:OnError", "-XX:OnOutOfMemoryError", "-javaagent", "-agentlib", "-agentpath",
              "-XX:VMOptionsFile", "-XX:Flags=")


def _arg_files(inst, info):
    files = []
    if info.get("jvm_args_file"):
        files.append(info["jvm_args_file"])
    files += [w[1:] for w in info.get("launch") or [] if str(w).startswith("@")]
    return files


def hook_flags(inst, info=None):
    """[(file, flag)] for every flag in the server's JVM argument files that runs a command or loads an agent."""
    info = info if info is not None else detect.server(inst.server_dir)
    found = []
    for rel in _arg_files(inst, info):
        try:
            with open(os.path.join(inst.server_dir, rel), encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            continue
        for line in text.splitlines():
            line = line.strip()
            if line.startswith("#"):
                continue
            for word in line.replace('"', " ").replace("'", " ").split():
                if any(word.startswith(h) for h in HOOK_FLAGS):
                    name = word.split("=", 1)[0]
                    found.append((rel, name if name.startswith("-XX:") else name.split(":", 1)[0]))
    return found


def command(inst=None):
    """The full command line that starts the server."""
    inst = inst or config.instance()
    own = inst.cfg.get("command") or []
    if own:
        return [str(w) for w in own]
    info = detect.server(inst.server_dir)
    launch = info["launch"]
    if not launch:
        raise RuntimeError(f"No Minecraft server is installed in {inst.server_dir} yet. Set one up with  steward setup  "
                           "or in the control panel (steward panel), under Setup.")
    # the server's logs in UTF-8 everywhere: before Java 18 the default is the system code page (cp1252 on
    # Windows, ASCII under a bare systemd locale), which garbles chat in latest.log. Before the pack's own
    # args file, so a pack that sets an encoding keeps it.
    hooks = [] if inst.cfg.get("allow_jvm_hooks") else hook_flags(inst, info)
    if hooks:
        where = "; ".join(f"{flag} in {rel}" for rel, flag in hooks[:5])
        raise RuntimeError(f"Not starting: the server's JVM arguments run a command or load code on this computer "
                           f"({where}). If you put that there yourself, allow it in the control panel's settings "
                           f"(allow_jvm_hooks) or with  steward settings set servers.{inst.name}.allow_jvm_hooks "
                           f"true; otherwise remove it and check what changed (steward changes).")
    args = [java_path(inst), "-Dfile.encoding=UTF-8", "-Dsun.stdout.encoding=UTF-8", "-Dsun.stderr.encoding=UTF-8"]
    if info["jvm_args_file"]:
        args.append("@" + info["jvm_args_file"])
    args += jvm_flags(inst)
    args += launch
    args.append("nogui")
    return args


SECRET_ENV = re.compile(r"^(ANTHROPIC_|CLAUDE|STEWARD_RUN$|CURSEFORGE)|(API_?KEY|TOKEN|SECRET|PASSWORD|PASSWD)",
                        re.I)


def server_env(env=None):
    """The environment the Minecraft server starts with: this one without API keys, tokens or Claude's run
    token. The server can be started from inside a Claude run (steward restart), and Java Flight Recorder writes
    every environment variable into its recordings, which sit in the server folder."""
    env = os.environ if env is None else env
    return {k: v for k, v in env.items() if not SECRET_ENV.search(k)}


def start(inst=None):
    """Starts the server in the background. Returns its process (or the one already running)."""
    inst = inst or config.instance()
    running = find(inst)
    if running:
        return running
    from steward import modpatch
    modpatch.apply_pending(inst)
    os.makedirs(inst.data_dir, exist_ok=True)
    clear_intentional_stop(inst)
    args = command(inst)
    with open(inst.data("console.log"), "wb") as out:     # the child keeps its own handle; ours closes here
        p = popen_detached(args, cwd=inst.server_dir, stdin=subprocess.DEVNULL, stdout=out,
                           stderr=subprocess.STDOUT, env=server_env())
    if psutil is None:
        return p
    proc = psutil.Process(p.pid)
    _remember(inst, proc)
    set_priority(proc, inst.cfg.get("priority"))
    return proc


def detached_flags(breakaway=True):
    """Windows creation flags for a process that outlives Steward and shows no console window."""
    return NO_WINDOW | NEW_GROUP | (BREAKAWAY if breakaway else 0)


def popen_detached(args, win=None, popen=None, **kw):
    """Starts a process detached from this one: its own session on POSIX; on Windows no console window, its own
    process group, and out of this process's job when the job allows it. Steward may run inside a job that ends
    its processes when it closes (a terminal, Claude Code's shell, a scheduled task); breaking away keeps the
    Minecraft server alive then. A job that doesn't allow breakaway makes CreateProcess fail with access denied,
    so it is tried once more without."""
    win = WIN if win is None else win
    popen = popen or subprocess.Popen
    if not win:
        return popen(args, start_new_session=True, **kw)
    try:
        return popen(args, creationflags=detached_flags(True), **kw)
    except OSError:
        return popen(args, creationflags=detached_flags(False), **kw)


def set_priority(proc, name):
    if psutil is None:
        return
    try:
        if WIN:
            proc.nice({"normal": psutil.NORMAL_PRIORITY_CLASS, "high": psutil.HIGH_PRIORITY_CLASS}.get(
                name, psutil.ABOVE_NORMAL_PRIORITY_CLASS))
        else:
            proc.nice(max(proc.nice(), 0) + PRIORITY.get(name, -5)) if os.geteuid() == 0 else None
    except (psutil.Error, OSError):
        pass


def mark_intentional_stop(inst=None):
    """Tells the watchdog the next stop is on purpose, so it isn't treated as a crash."""
    inst = inst or config.instance()
    os.makedirs(inst.data_dir, exist_ok=True)
    with open(inst.data(".intentional_stop"), "w", encoding="utf-8") as f:
        f.write(str(time.time()))


def intentional_stop_recent(inst=None, within=300):
    inst = inst or config.instance()
    try:
        return time.time() - os.path.getmtime(inst.data(".intentional_stop")) < within
    except OSError:
        return False


def clear_intentional_stop(inst=None):
    inst = inst or config.instance()
    try:
        os.remove(inst.data(".intentional_stop"))
    except OSError:
        pass


def kill(proc):
    try:
        for c in proc.children(recursive=True):
            c.kill()
        proc.kill()
        proc.wait(30)
    except Exception:
        pass


def disk_writes(proc):
    try:
        return proc.io_counters().write_bytes
    except Exception:
        return None


def uptime(inst=None):
    p = find(inst)
    try:
        return time.time() - p.create_time() if p else None
    except Exception:
        return None
