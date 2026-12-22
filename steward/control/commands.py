"""Start, stop, restart and status, for the panel and the steward command.

    steward start                       start the server
    steward stop [SECONDS]              warn, save and stop (default 30 s warning; none when nobody is on)
    steward status                      what's running and who's online
    steward settings                    all of Steward's settings
    steward settings get KEY            one setting, e.g. schedule.nightly_restart
    steward settings set KEY VALUE      change one; VALUE is read as JSON when it parses (true, 12, ["a"]),
                                        else as text
"""
import json
import os
import threading

from steward import config, detect, rcon, server

_threads = {}


def _inst():
    return config.instance()


def _busy_message(inst):
    from steward.control import restart
    cur = restart.running_action(inst)
    if cur:
        return f"A {cur.get('what', 'restart')} is already in progress."
    t = _threads.get(inst.name)
    if t and t.is_alive():
        return "A restart or stop is already in progress."
    return None


def _background(inst, target, **kw):
    t = threading.Thread(target=target, kwargs=dict(inst=inst, log=lambda m: None, **kw),
                         name=target.__name__, daemon=True)
    _threads[inst.name] = t
    t.start()
    return t


def start_server():
    inst = _inst()
    if server.find(inst):
        return "The server is already running."
    busy = _busy_message(inst)
    if busy:
        return busy
    try:
        server.start(inst)
    except Exception as e:
        return f"Couldn't start the server: {e}"
    return "Starting the server. It takes a minute or two before players can join."


def stop_server(warn_s=30):
    inst = _inst()
    if not server.find(inst):
        return "The server isn't running."
    busy = _busy_message(inst)
    if busy:
        return busy
    from steward.control import restart
    _background(inst, restart.stop, warn_s=warn_s, reason="stopped from the panel", asker="owner")
    return ("Stopping the server" + (f" after a {warn_s} second warning (none if nobody is on)." if warn_s else ".")
            + " It saves the world first.")


def restart_server(warn_s=30):
    inst = _inst()
    busy = _busy_message(inst)
    if busy:
        return busy
    from steward.control import restart
    _background(inst, restart.restart, warn_s=warn_s, reason="restarted from the panel", asker="owner")
    return ("Restarting the server" + (f" after a {warn_s} second warning (none if nobody is on)." if warn_s else ".")
            + " It takes a couple of minutes to come back.")


def status(args=None):
    """With no args: the dict the panel shows. From the steward command (args a list): prints it."""
    inst = _inst()
    out = {"running": False, "uptime_s": None, "players": [], "rcon_ok": False}
    proc = server.find(inst)
    out["running"] = proc is not None
    out["uptime_s"] = server.uptime(inst) if proc else None
    if proc:
        names = rcon.online_players(inst)
        out["rcon_ok"] = names is not None
        out["players"] = names or []
    info = detect.server(inst.server_dir) if os.path.isdir(inst.server_dir) else {}
    out["loader"] = inst.cfg.get("loader") or info.get("loader") or ""
    out["mc_version"] = inst.cfg.get("mc_version") or info.get("mc_version") or ""
    out["pack_name"] = (inst.cfg.get("pack") or {}).get("name") or ""
    out["memory_gb"] = inst.cfg.get("memory_gb") or None
    try:
        from steward.control import restart
        cur = restart.running_action(inst)
        out["action"] = cur.get("what") if cur else None
    except Exception:
        out["action"] = None
    if args is None:
        return out
    print(_status_text(inst, out))
    return 0


def _status_text(inst, st):
    lines = [f"Server {inst.name} ({inst.server_dir})"]
    what = " ".join(x for x in (st.get("pack_name"), st.get("loader"), st.get("mc_version")) if x)
    if what:
        lines.append(what)
    if st["running"]:
        up = st.get("uptime_s") or 0
        lines.append(f"Running for {int(up // 3600)} h {int(up % 3600 // 60)} min."
                     + ("" if st["rcon_ok"] else " Not answering RCON yet (starting, or RCON is off)."))
        if st["rcon_ok"]:
            lines.append(f"{len(st['players'])} online" + (": " + ", ".join(st["players"]) if st["players"] else "."))
    elif not detect_installed(inst):
        lines.append("No Minecraft server is installed yet. Set one up with  steward setup  or in the control panel "
                     "(steward panel), under Setup.")
    else:
        lines.append("Not running. Start it with  steward start.")
    if st.get("action"):
        lines.append(f"A {st['action']} is in progress.")
    try:
        from steward import runtime
        if runtime.started_at:
            lines.append("Steward's background process is running in this process.")
    except Exception:
        pass
    lock = os.path.join(config.runtime_dir(), "steward.pid")
    try:
        pid = int(open(lock).read().split()[0])
        from steward.world import background
        lines.append(f"Steward is running (process {pid})." if background.alive(pid)
                     else "Steward's background process isn't running (steward panel starts it).")
    except (OSError, ValueError, IndexError):
        lines.append("Steward's background process isn't running (steward panel starts it).")
    return "\n".join(lines)


def detect_installed(inst):
    """Whether the server folder holds a server Steward can start."""
    try:
        return bool(os.path.isdir(inst.server_dir) and (inst.cfg.get("command") or
                                                         detect.server(inst.server_dir).get("launch")))
    except Exception:
        return True


def start(args):
    msg = start_server()
    print(msg)
    return 1 if msg.startswith("Couldn't") else 0


def stop(args):
    from steward.control import restart
    warn = int(args[0]) if args and args[0].isdigit() else 30
    ok = restart.stop(warn_s=warn, reason="stopped with steward stop", asker=os.environ.get("STEWARD_ASKER") or "",
                      log=lambda m: print(m, flush=True))
    return 0 if ok else 1


def parse_value(text):
    try:
        return json.loads(text)
    except ValueError:
        return text


def settings(args):
    a = list(args or [])
    if not a:
        print(json.dumps(config.load(), indent=2))
        return 0
    if a[0] == "get" and len(a) == 2:
        v = config.get(a[1])
        if v is None:
            print(f"No setting {a[1]}.")
            return 1
        print(json.dumps(v, indent=2))
        return 0
    if a[0] == "set" and len(a) >= 3:
        key, value = a[1], parse_value(" ".join(a[2:]))
        if not all(key.split(".")):
            print("Give the setting as a dotted name, like schedule.nightly_restart.")
            return 2
        config.set_value(key, value)
        print(f"{key} = {json.dumps(value)}")
        return 0
    print(__doc__)
    return 2
