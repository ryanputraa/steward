"""Plays the Minecraft server's Java process in tests. Run with the server folder as the working directory:

    python fake_mc.py

It reads server.properties for the RCON port and password, writes logs/latest.log like a real server (rotating the
old one), creates a small world, answers RCON (list, save-all, save-off, save-on, stop, tellraw), and appends
every command to fake_mc_commands.log. fake_mc.json in the server folder steers it, re-read all the time:

    {"players": ["Alex"],          who `list` says is online
     "hang_on_stop": true,         after `stop`: log the save, then stay alive doing nothing
     "crash_after_s": 0.3,         write a crash report and exit 1 this long after starting
     "crash_now": true,            the same, now
     "crash_hang": true,           with a crash: stay alive instead of exiting
     "crash_text": "...",          the crash report's text
     "die_after_s": 0.3,           vanish this long after starting (no log, no report)
     "start_delay_s": 0.0}         wait this long before answering RCON
"""
import json
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fake_rcon import FakeRconServer  # noqa: E402

CONTROL = "fake_mc.json"
LOG = os.path.join("logs", "latest.log")
_log_lock = threading.Lock()

DEFAULT_CRASH = """---- Minecraft Crash Report ----
// Who set us up the TNT?

Time: 2026-12-17 04:00:00
Description: Exception in server tick loop

java.lang.NullPointerException: Cannot invoke "Object.toString()" because "thing" is null
\tat com.example.coolmod.CoolBlockEntity.tick(CoolBlockEntity.java:42)
\tat net.minecraft.server.MinecraftServer.tickServer(MinecraftServer.java:900)

A detailed walkthrough of the error, its code path and all known details is as follows:
---------------------------------------------------------------------------------------

-- System Details --
Suspected Mods:
\tCool Mod (coolmod), Version: 1.0
\t\tIssue tracker URL: https://example.invalid/issues
\tat TRANSFORMER/coolmod@1.0/com.example.coolmod.CoolBlockEntity.tick(CoolBlockEntity.java:42)

Details:
\tMinecraft Version: 1.21.1
"""


def control():
    try:
        with open(CONTROL, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def props():
    out = {}
    with open("server.properties", encoding="utf-8") as f:
        for line in f:
            if "=" in line and not line.startswith("#"):
                k, v = line.rstrip("\n").split("=", 1)
                out[k.strip()] = v.strip()
    return out


def log(msg, thread="Server thread", level="INFO", logger="minecraft/MinecraftServer"):
    with _log_lock, open(LOG, "a", encoding="utf-8") as f:
        f.write(f"[{time.strftime('%H:%M:%S')}] [{thread}/{level}] [{logger}]: {msg}\n")
        f.flush()


def record(cmd):
    with open("fake_mc_commands.log", "a", encoding="utf-8") as f:
        f.write(cmd + "\n")


def crash(c):
    os.makedirs("crash-reports", exist_ok=True)
    name = os.path.join("crash-reports", f"crash-{time.strftime('%Y-%m-%d_%H.%M.%S')}-{os.getpid()}-server.txt")
    with open(name, "w", encoding="utf-8") as f:
        f.write(c.get("crash_text") or DEFAULT_CRASH)
    log("Encountered an unexpected exception", level="ERROR")
    log(f"This crash report has been saved to: {os.path.abspath(name)}", level="ERROR",
        logger="minecraft/MinecraftServer")
    if c.get("crash_hang"):
        while True:
            time.sleep(1)
    os._exit(1)


def main():
    os.makedirs("logs", exist_ok=True)
    if os.path.exists(LOG):
        n = 1
        while os.path.exists(os.path.join("logs", f"old-{n}.log")):
            n += 1
        os.replace(LOG, os.path.join("logs", f"old-{n}.log"))
    started = time.time()
    log("Starting minecraft server version 1.21.1", logger="minecraft/DedicatedServer")
    os.makedirs(os.path.join("world", "region"), exist_ok=True)
    if not os.path.exists(os.path.join("world", "level.dat")):
        with open(os.path.join("world", "level.dat"), "wb") as f:
            f.write(b"level" * 100)
        with open(os.path.join("world", "region", "r.0.0.mca"), "wb") as f:
            f.write(b"\0" * 8192)
    c = control()
    if c.get("start_delay_s"):
        time.sleep(c["start_delay_s"])
    p = props()
    state = {"exit": False, "hang": False}

    def handler(cmd):
        record(cmd)
        word = cmd.split(" ", 1)[0]
        cc = control()
        if word == "list":
            names = cc.get("players") or []
            return f"There are {len(names)} of a max of 20 players online: {', '.join(names)}"
        if word == "save-all":
            log("Saving the game (this may take a moment!)")
            with open(os.path.join("world", "level.dat"), "ab") as f:
                f.write(b"s")
            log("Saved the game")
            return "Saving the game (this may take a moment!)Saved the game"
        if word == "stop":
            log("Stopping server")
            log("Saving worlds")
            log("All dimensions are saved")
            if cc.get("hang_on_stop"):
                state["hang"] = True
            else:
                state["exit"] = True
            return "Stopping the server"
        return srv.default_handler(cmd)

    srv = FakeRconServer(port=int(p.get("rcon.port") or 25575), password=p.get("rcon.password") or "", handler=handler)
    srv.start()
    log('Done (0.1s)! For help, type "help"', logger="minecraft/DedicatedServer")
    while True:
        c = control()
        up = time.time() - started
        if c.get("die_after_s") is not None and up >= c["die_after_s"]:
            os._exit(137)
        if c.get("crash_now") or (c.get("crash_after_s") is not None and up >= c["crash_after_s"]):
            srv.stop()
            crash(c)
        if state["exit"]:
            time.sleep(0.05)
            srv.stop()
            log("Server stopped", logger="minecraft/MinecraftServer")
            os._exit(0)
        if state["hang"]:
            srv.stop()
            while True:
                time.sleep(1)
        time.sleep(0.03)


if __name__ == "__main__":
    main()
