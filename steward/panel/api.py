"""What the panel's JSON API reads and does. server.py maps URLs to these.

Steward's other parts (server control, backups, the change journal, Claude, the installer, hosting) are imported
when a page asks for them, so the panel keeps working when one of them is missing or fails: that page shows why.
"""
import glob
import importlib
import json
import os
import re
import socket
import time

from steward import config, props
from steward.panel import auth, fields, tls
from steward.panel.files import Browser

FRIENDLY = {
    "steward.control.commands": "Server control",
    "steward.control.backup": "The backup tool",
    "steward.journal": "The change journal",
    "steward.runtime": "Claude",
    "steward.bridge.costs": "Cost tracking",
    "steward.install.jobs": "The installer",
    "steward.install.packs": "Modpack search",
    "steward.install.loaders": "The loader list",
    "steward.install.eula": "The EULA check",
    "steward.install.claude_setup": "Claude setup",
    "steward.hosting": "The hosting tools",
    "steward.actions": "The activity log",
}


class Unavailable(Exception):
    """A part of Steward the request needs isn't there or failed; the message says which, in plain words."""


def lead(name):
    try:
        return importlib.import_module(name)
    except Exception as e:
        raise Unavailable(f"{FRIENDLY.get(name, name)} isn't available in this version of Steward yet "
                          f"({type(e).__name__}: {e}).")


def call(name, fn, *args, **kw):
    """Calls name.fn(*args), turning a missing module or function into Unavailable."""
    mod = lead(name)
    f = getattr(mod, fn, None)
    if f is None:
        raise Unavailable(f"{FRIENDLY.get(name, name)} isn't available in this version of Steward yet "
                          f"({name}.{fn} is missing).")
    return f(*args, **kw)


def inst():
    return config.instance()


def jload(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def browser():
    i = inst()
    os.makedirs(i.server_dir, exist_ok=True)
    return Browser(i.server_dir)


# ---------- status ----------
_transition = {"kind": None, "at": 0.0}      # what the panel last asked for: starting or stopping


def _fallback_status(i):
    from steward import detect, rcon, server
    out = {"running": False, "uptime_s": None, "players": [], "rcon_ok": False}
    try:
        proc = server.find(i)
        out["running"] = proc is not None
        out["uptime_s"] = server.uptime(i)
    except Exception:
        pass
    if out["running"]:
        names = rcon.online_players(i)
        out["rcon_ok"] = names is not None
        out["players"] = names or []
    info = detect.server(i.server_dir) if os.path.isdir(i.server_dir) else {}
    out["loader"] = i.cfg.get("loader") or info.get("loader") or ""
    out["mc_version"] = i.cfg.get("mc_version") or info.get("mc_version") or ""
    out["pack_name"] = (i.cfg.get("pack") or {}).get("name") or ""
    out["memory_gb"] = i.cfg.get("memory_gb") or None
    return out


def state():
    i = inst()
    s = config.load()
    out = {"server_name": i.name, "server_dir": i.server_dir, "configured": bool(s["servers"]), "notices": []}
    try:
        st = call("steward.control.commands", "status")
        out.update(st or {})
    except Unavailable as e:
        out["notices"].append(str(e))
        out.update(_fallback_status(i))
    except Exception as e:
        out["notices"].append(f"Couldn't read the server's state: {e}")
        out.update(_fallback_status(i))
    running, rcon_ok = bool(out.get("running")), bool(out.get("rcon_ok"))
    now = time.time()
    t = _transition
    if not running:
        status = "starting" if t["kind"] == "starting" and now - t["at"] < 30 else "offline"
        if status == "offline":
            t["kind"] = None
    elif t["kind"] == "stopping" and now - t["at"] < 600:
        status = "stopping"
    elif rcon_ok:
        status = "online"
        if t["kind"] == "starting":
            t["kind"] = None
    else:
        status = "starting"
    out["status"] = status
    out["players"] = out.get("players") or []
    out["claude"] = claude_status()
    out["setup_needed"] = setup_needed()
    out["public_address"] = s["hosting"].get("public_address") or ""
    return out


def claude_status():
    """How the bridge is: running, busy, how many conversations Claude keeps, and the last thing that went wrong
    (with what to do about it), from the bridge's own log."""
    try:
        rt = lead("steward.runtime")
    except Unavailable as e:
        return {"running": False, "error": str(e), "conversations": 0, "last_error": None}
    b = getattr(rt, "bridge", None)
    if b is None:
        why = ("Claude's bridge didn't start in Steward's background process (see Steward's log), or Steward was "
               "started with --no-bridge." if getattr(rt, "started_at", None) else
               "Claude isn't running: it runs inside Steward's background process (steward run).")
        return {"running": False, "conversations": 0, "last_error": _bridge_last_error(), "error": why}
    try:
        st = dict(b.status() or {})
    except Exception as e:
        return {"running": True, "error": f"Claude didn't say how it is: {e}", "conversations": 0,
                "last_error": _bridge_last_error()}
    threads = [t for t in getattr(b, "threads", []) or [] if hasattr(t, "is_alive")]
    st["running"] = not threads or threads[0].is_alive()
    if not st["running"]:
        st["error"] = "Claude's worker stopped. Restart Steward to start it again (Hosting, then Restart Steward); details are in logs/bridge.log."
    try:
        saved = b.state.threads()
        st["conversations"] = sum(1 for t in saved.values() if isinstance(t, dict) and t.get("session"))
    except Exception:
        st["conversations"] = 0
    st["last_error"] = _bridge_last_error()
    bs = config.load()["bridge"]
    st.setdefault("persona", bs.get("persona"))
    st.setdefault("guard", bs.get("guard"))
    st.setdefault("listening", bs.get("listening"))
    return st


# What to do about each kind of failed run (steward.bridge.runner.ERROR_KINDS), in plain words.
FIXES = {
    "login": "Claude Code isn't logged in on this computer. Open a terminal, type  claude , then  /login  and "
             "finish in the browser. Or save an API key in Setup. Then press \"Check that Claude works\" in Setup.",
    "missing": "Install Claude Code from Setup (the first step), then press \"Check that Claude works\".",
    "limit": "Nothing to fix: the Claude usage limit resets by itself after a while. An API key in Setup avoids "
             "the plan's limits (it's billed instead).",
    "busy": "Nothing to fix: Claude's service was busy or unreachable. Ask again in a minute, and check this "
            "computer's internet connection if it keeps happening.",
    "refused": "Nothing to fix: ask in other words. A fresh conversation was started.",
    "timeout": "Ask for a smaller piece at a time.",
    "broken": "Something unexpected broke. The details are in Steward's bridge log (logs/bridge.log in Steward's "
              "folder); restarting Steward often helps.",
}
_err_cache = {"key": None, "value": None}


def _error_kind(text):
    try:
        from steward.bridge.runner import ERROR_FOR_PANEL
    except Exception:
        ERROR_FOR_PANEL = {}
    for kind, words in ERROR_FOR_PANEL.items():
        if words and words in text:
            return kind, words
    if "the bridge itself broke" in text:
        return "broken", ERROR_FOR_PANEL.get("broken") or "Something unexpected broke in Claude's bridge."
    return "broken", text.strip()[:300]


def _bridge_last_error():
    """The last run that failed, from logs/bridge.log, unless an answer came after it:
    {kind, text, fix, at} or None."""
    path = os.path.join(config.logs_dir(), "bridge.log")
    try:
        st = os.stat(path)
    except OSError:
        return None
    key = (path, st.st_size, st.st_mtime_ns)
    if _err_cache["key"] == key:
        return _err_cache["value"]
    try:
        with open(path, "rb") as f:
            f.seek(max(0, st.st_size - 200_000))
            lines = f.read().decode("utf-8", errors="replace").splitlines()
    except OSError:
        return None
    found = None
    for line in lines:
        m = re.match(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) (.*)$", line)
        if not m:
            continue
        msg = m.group(2)
        if re.match(r"error: \[[^\]]*\] ", msg):
            found = (m.group(1), re.sub(r"^error: \[[^\]]*\] ", "", msg))
        elif msg.startswith("ANSWER [") or msg.startswith("cancelled ["):
            found = None
    value = None
    if found:
        try:
            at = time.mktime(time.strptime(found[0], "%Y-%m-%d %H:%M:%S"))
        except ValueError:
            at = None
        kind, text = _error_kind(found[1])
        value = {"kind": kind, "text": text, "fix": FIXES.get(kind, FIXES["broken"]), "at": at}
    _err_cache.update(key=key, value=value)
    return value


def server_action(body):
    action = body.get("action")
    try:
        warn = max(0, min(600, int(body.get("warn_s", 30))))
    except (TypeError, ValueError):
        warn = 30
    if action == "start":
        msg = call("steward.control.commands", "start_server")
        _transition.update(kind="starting", at=time.time())
    elif action == "stop":
        msg = call("steward.control.commands", "stop_server", warn_s=warn)
        _transition.update(kind="stopping", at=time.time())
    elif action == "restart":
        msg = call("steward.control.commands", "restart_server", warn_s=warn)
        _transition.update(kind="stopping", at=time.time())
    elif action == "kill":
        from steward import server
        proc = server.find(inst())
        if not proc:
            return {"ok": False, "error": "The server isn't running."}
        server.mark_intentional_stop(inst())
        server.kill(proc)
        msg = "Force stopped. Anything since the last save is lost."
    else:
        return {"ok": False, "error": "Unknown action."}
    return {"ok": True, "reply": msg or "Done."}


def command(body):
    from steward import rcon
    cmd = (body.get("command") or "").strip().lstrip("/")
    if not cmd:
        return {"ok": False, "error": "Type a command."}
    if "\n" in cmd or "\r" in cmd:
        return {"ok": False, "error": "One command at a time."}
    try:
        reply = rcon.run(cmd, inst(), log=True)
    except (OSError, rcon.RconError) as e:
        return {"ok": False, "error": f"The server didn't answer: {e}"}
    return {"ok": True, "reply": reply}


# ---------- setup ----------
def eula_accepted(i=None):
    i = i or inst()
    try:
        return bool(call("steward.install.eula", "accepted", i))
    except Unavailable:
        txt = jread_text(i.path("eula.txt"))
        return bool(re.search(r"^\s*eula\s*=\s*true\s*$", txt, re.M | re.I))


def jread_text(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def server_installed(i=None):
    from steward import detect
    i = i or inst()
    return os.path.isdir(i.server_dir) and bool(detect.server(i.server_dir).get("launch"))


def setup_needed():
    try:
        return not config.load()["servers"] or not server_installed() or not eula_accepted()
    except Exception:
        return True


def setup_get():
    i = inst()
    out = {"configured": bool(config.load()["servers"]), "installed": server_installed(i),
           "eula": eula_accepted(i), "server_dir": i.server_dir, "needed": setup_needed(), "errors": {}}
    try:
        out["claude"] = call("steward.install.claude_setup", "status")
    except Exception as e:
        out["claude"] = None
        out["errors"]["claude"] = str(e)
    try:
        out["login_help"] = call("steward.install.claude_setup", "login_help")
    except Exception:
        out["login_help"] = ("Open a terminal (Command Prompt, Terminal) and run:  claude\n"
                             "Then type /login and follow the steps in your browser.")
    out["curseforge_key"] = _secret_state("steward.install.packs", "curseforge_key")
    out["curseforge_key_url"] = CURSEFORGE_KEY_URL
    try:
        out["eula_url"] = lead("steward.install.eula").EULA_URL
    except Exception:
        out["eula_url"] = "https://aka.ms/MinecraftEULA"
    try:
        st = state()
        out["running"], out["rcon_ok"] = bool(st.get("running")), bool(st.get("rcon_ok"))
    except Exception:
        out["running"], out["rcon_ok"] = False, False
    return out


def setup_post(body):
    a = body.get("action")
    if a == "set_key":
        key = (body.get("key") or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_\-]{20,300}", key):
            return {"ok": False, "error": "That doesn't look like an API key. Copy the whole key from the Claude Console."}
        call("steward.install.claude_setup", "set_api_key", key)
        return {"ok": True, "status": call("steward.install.claude_setup", "status")}
    if a == "clear_key":
        call("steward.install.claude_setup", "clear_api_key")
        return {"ok": True, "status": call("steward.install.claude_setup", "status")}
    if a == "check":
        r = call("steward.install.claude_setup", "check") or {}
        return {"ok": True, "check": r, "status": call("steward.install.claude_setup", "status")}
    if a == "set_curseforge_key":
        call("steward.install.packs", "set_curseforge_key", str(body.get("key") or ""))
        return {"ok": True, "curseforge_key": "set"}
    if a == "clear_curseforge_key":
        call("steward.install.keys", "delete", "curseforge_key")
        return {"ok": True, "curseforge_key": "not set"}
    if a == "accept_eula":
        if body.get("accept") is not True:
            return {"ok": False, "error": "Tick \"I accept the Minecraft EULA\" first."}
        call("steward.install.eula", "accept", inst())
        return {"ok": True}
    if a == "install":
        kind = body.get("kind")
        if kind not in ("pack", "loader", "java", "claude"):
            return {"ok": False, "error": "Unknown kind of install."}
        spec = body.get("spec") or {}
        if not isinstance(spec, dict):
            return {"ok": False, "error": "Bad install details."}
        spec = {k: v for k, v in spec.items() if isinstance(v, (str, int, float, bool)) or v is None}
        if kind in ("pack", "loader") and not eula_accepted():
            return {"ok": False, "error": "Accept the Minecraft EULA first."}
        job = call("steward.install.jobs", "start", kind, spec)
        return {"ok": True, "job": job}
    return {"ok": False, "error": "Unknown action."}


def job_status(job_id):
    if not re.fullmatch(r"[A-Za-z0-9_.\-]{1,80}", job_id or ""):
        return {"ok": False, "error": "No such job."}
    st = call("steward.install.jobs", "status", job_id)
    return dict(st or {}, ok=True)


CURSEFORGE_KEY_URL = "https://console.curseforge.com/"
NEED_CF_KEY = ("CurseForge needs an API key of your own (Steward doesn't ship one). Get one free at "
               "https://console.curseforge.com/ (sign in, then API keys) and paste it here. Modrinth needs none.")


def _secret_state(module, fn):
    """"set" or "not set" for a saved secret; never the secret itself."""
    try:
        return "set" if call(module, fn) else "not set"
    except Exception:
        return "not set"


def _need_cf_key(source):
    if source == "curseforge" and _secret_state("steward.install.packs", "curseforge_key") != "set":
        return {"ok": False, "error": NEED_CF_KEY, "need_key": True, "key_url": CURSEFORGE_KEY_URL}
    return None


def pack_search(source, query, limit=20):
    if source not in ("modrinth", "curseforge"):
        return {"ok": False, "error": "Pick Modrinth or CurseForge."}
    if _need_cf_key(source):
        return _need_cf_key(source)
    return {"ok": True, "results": call("steward.install.packs", "search", source, query[:100], limit=limit)}


def pack_versions(source, pid):
    if source not in ("modrinth", "curseforge"):
        return {"ok": False, "error": "Pick Modrinth or CurseForge."}
    if _need_cf_key(source):
        return _need_cf_key(source)
    return {"ok": True, "versions": call("steward.install.packs", "versions", source, pid[:100])}


def mc_versions(loader):
    return {"ok": True, "versions": call("steward.install.loaders", "mc_versions", loader)}


def loader_versions(loader, mc):
    return {"ok": True, "versions": call("steward.install.loaders", "loader_versions", loader, mc)}


# ---------- settings ----------
def personas():
    names = set()
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    for d in (os.path.join(here, "bridge", "prompts", "personas"), os.path.join(config.home(), "personas")):
        names.update(os.path.splitext(os.path.basename(p))[0] for p in glob.glob(os.path.join(d, "*.md")))
    names.add(config.get("bridge.persona") or "plain")
    names.add("plain")
    return sorted(names)


def _steward_value(path, s, i):
    if path.startswith("server."):
        return i.cfg.get(path[7:])
    cur = s
    for part in path.split("."):
        cur = cur.get(part) if isinstance(cur, dict) else None
    return cur


def total_ram_gb():
    try:
        import psutil
        return round(psutil.virtual_memory().total / 2 ** 30)
    except Exception:
        return None


def settings_get():
    i = inst()
    s = config.load()
    p = props.read(i.props_file)
    known = set(fields.PROPS) | fields.HIDDEN
    sections = fields.as_json(fields.STEWARD_SECTIONS)
    for sec in sections:
        for f in sec["fields"]:
            if f[0] == "bridge.persona":
                f[3] = personas()
    return {
        "props_file": os.path.exists(i.props_file),
        "props": {k: v for k, v in p.items() if k not in fields.HIDDEN},
        "sections": fields.as_json(fields.PROP_SECTIONS),
        "other": sorted(k for k in p if k not in known),
        "steward": {f[0]: _steward_value(f[0], s, i) for _, fs in fields.STEWARD_SECTIONS for f in fs},
        "steward_sections": sections,
        "total_ram": total_ram_gb(),
    }


def _nest(path, value):
    out = value
    for part in reversed(path.split(".")):
        out = {part: out}
    return out


def _deep_merge(a, b):
    for k, v in b.items():
        if isinstance(v, dict) and isinstance(a.get(k), dict):
            _deep_merge(a[k], v)
        else:
            a[k] = v
    return a


def settings_post(body):
    i = inst()
    errors, prop_changes, steward_changes = [], {}, {}
    current = props.read(i.props_file)
    for k, v in (body.get("props") or {}).items():
        try:
            val = fields.check_prop(k, v)
        except ValueError as e:
            errors.append(str(e))
            continue
        if val != current.get(k):
            prop_changes[k] = val
    s = config.load()
    for path, v in (body.get("steward") or {}).items():
        f = fields.STEWARD.get(path)
        if not f:
            errors.append(f"{path} can't be changed here.")
            continue
        if path == "bridge.persona":
            f = (f[0], f[1], f[2], personas(), f[4])
        if path == "server.memory_gb":
            top = max(1, (total_ram_gb() or 512) - 2)
            f = (f[0], f[1], f[2], (0, top), f[4])
        try:
            val = fields.check(f, v)
        except ValueError as e:
            errors.append(str(e))
            continue
        if val != _steward_value(path, s, i):
            steward_changes[path] = val
    if errors:
        return {"ok": False, "errors": errors, "error": "\n".join(errors)}

    running = False
    try:
        from steward import server
        running = server.find(i) is not None
    except Exception:
        pass
    needs_restart, notes = [], []
    if prop_changes:
        props.write(i.props_file, prop_changes)
        for k, v in prop_changes.items():
            label = fields.PROPS[k][1] if k in fields.PROPS else k
            if running and k in fields.LIVE:
                try:
                    from steward import rcon
                    if k == "difficulty":
                        rcon.run(f"difficulty {v}", i, log=True)
                    else:
                        rcon.run(f"whitelist {'on' if v == 'true' else 'off'}", i, log=True)
                    continue
                except Exception:
                    pass
            needs_restart.append(label)
    if steward_changes:
        change = {}
        for path, v in steward_changes.items():
            if path.startswith("server."):
                _deep_merge(change, {"servers": {i.name: {path[7:]: v}}})
            else:
                _deep_merge(change, _nest(path, v))
        config.update(change)
        for path in steward_changes:
            if path in fields.NEEDS_SERVER_RESTART:
                needs_restart.append(fields.STEWARD[path][1])
        if "schedule.start_at_login" in steward_changes:
            try:
                from steward.control import autostart
                autostart.sync()
            except Exception:
                notes.append("Couldn't change whether Steward starts when you log in.")
        if "server.priority" in steward_changes and running:
            try:
                from steward import server
                server.set_priority(server.find(i), steward_changes["server.priority"])
            except Exception:
                pass
    return {"ok": True, "needs_restart": needs_restart if running else [], "notes": notes,
            "changed": list(prop_changes) + list(steward_changes)}


# ---------- players ----------
SAFE_NAME = re.compile(r"^[.*]?[A-Za-z0-9_]{1,16}$")


def _names_from(path):
    return [e.get("name") for e in jload(path, []) if isinstance(e, dict) and e.get("name")]


def players():
    from steward import rcon
    i = inst()
    online = None
    try:
        from steward import server
        if server.find(i):
            online = rcon.online_players(i)
    except Exception:
        online = None
    ops = {n.lower() for n in _names_from(i.path("ops.json"))}
    times = {}
    try:
        stats_dir = os.path.join(i.world_dir, "stats")
    except Exception:
        stats_dir = ""
    for e in jload(i.path("usercache.json"), []):
        if not isinstance(e, dict) or not e.get("name"):
            continue
        st = jload(os.path.join(stats_dir, f"{e.get('uuid')}.json"), {}) if stats_dir else {}
        ticks = (st.get("stats") or {}).get("minecraft:custom", {}).get("minecraft:play_time", 0) if isinstance(st, dict) else 0
        key = e["name"].lower()
        if key not in times or times[key]["ticks"] < ticks:
            times[key] = {"name": e["name"], "ticks": ticks}
    on = online or []
    on_lower = {n.lower() for n in on}
    return {
        "running": online is not None,
        "online": [{"name": n, "op": n.lower() in ops, "playtime": times.get(n.lower(), {}).get("ticks", 0)} for n in on],
        "ops": sorted(_names_from(i.path("ops.json")), key=str.lower),
        "whitelist": sorted(_names_from(i.path("whitelist.json")), key=str.lower),
        "banned": sorted(_names_from(i.path("banned-players.json")), key=str.lower),
        "banned_ips": [e.get("ip") for e in jload(i.path("banned-ips.json"), []) if isinstance(e, dict)],
        "known": [{"name": k["name"], "playtime": k["ticks"], "online": k["name"].lower() in on_lower,
                   "op": k["name"].lower() in ops} for k in sorted(times.values(), key=lambda x: -x["ticks"])],
        "whitelist_on": props.read(i.props_file).get("white-list", "false") == "true",
    }


def _clean_reason(s, default):
    s = re.sub(r"[\r\n\x00-\x1f]", " ", (s or "").strip())[:200]
    return s or default


def player_action(body):
    from steward import rcon
    name, action = (body.get("name") or "").strip(), body.get("action") or ""
    if not SAFE_NAME.match(name):
        return {"ok": False, "error": "That's not a valid player name."}
    arg = body.get("arg") or ""
    cmds = {
        "op": f"op {name}", "deop": f"deop {name}",
        "kick": f"kick {name} {_clean_reason(arg, 'Kicked from the control panel')}",
        "ban": f"ban {name} {_clean_reason(arg, 'Banned from the control panel')}",
        "pardon": f"pardon {name}",
        "whitelist_add": f"whitelist add {name}", "whitelist_remove": f"whitelist remove {name}",
        "survival": f"gamemode survival {name}", "creative": f"gamemode creative {name}",
        "adventure": f"gamemode adventure {name}", "spectator": f"gamemode spectator {name}",
    }
    if action == "message":
        text = _clean_reason(arg, "")
        if not text:
            return {"ok": False, "error": "Type a message."}
        cmds["message"] = "tellraw " + name + " " + json.dumps(["", {"text": "[Server] ", "color": "yellow"}, {"text": text}])
    if action not in cmds:
        return {"ok": False, "error": "Unknown action."}
    try:
        reply = rcon.run(cmds[action], inst(), log=True)
    except (OSError, rcon.RconError):
        return {"ok": False, "error": "The server isn't running, or isn't answering yet. Player changes go through the running server."}
    if action == "message":
        _record_sent(name, text)
    return {"ok": True, "reply": reply or "Done."}


def _record_sent(to, text):
    try:
        i = inst()
        os.makedirs(i.data_dir, exist_ok=True)
        with open(i.data("chat_sent.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": round(time.time(), 3), "to": to, "by": "server", "lines": ["[Server] " + text]},
                               ensure_ascii=False) + "\n")
    except OSError:
        pass


# ---------- console ----------
NOISE = ("Thread RCON Client", "Rcon connection from", "RCON Listener", "[Rcon: ", "Saving sub-levels for level")
# NeoForge/Forge:  [06Dec2026 13:46:52.564] [Server thread/INFO] [net.minecraft.server.MinecraftServer/]: msg
# vanilla, Fabric, Paper:  [13:46:52] [Server thread/INFO]: msg
LINE_RE = re.compile(r"^\[([^\]]*?)(\d\d:\d\d:\d\d)(?:\.\d+)?\] \[([^\]]*)/(\w+)\](?: \[([^\]]*)\])?: ?(.*)$")
_names_cache = {"mtime": None, "set": set()}


def _player_names(i):
    path = i.path("usercache.json")
    try:
        m = os.path.getmtime(path)
    except OSError:
        return _names_cache["set"]
    if m != _names_cache["mtime"]:
        _names_cache.update(mtime=m, set={e.get("name") for e in jload(path, []) if isinstance(e, dict)})
    return _names_cache["set"]


def _line_kind(logger, lvl, msg, i):
    if re.match(r"^(\[Not Secure\] )?(<[^>]+>|\[(Rcon|Server)\]) ", msg):
        return "chat"
    if re.search(r" (joined|left) the game$", msg):
        return "join"
    if lvl == "INFO" and ("MinecraftServer" in (logger or "") or not logger):
        first = re.match(r"^\[?([A-Za-z0-9_]{3,16})[ :]", msg)
        if first and first.group(1) in _player_names(i):
            return "game"
    return ""


def _sent_lines(path, start):
    try:
        size = os.path.getsize(path)
    except OSError:
        return [], 0
    if start > size:
        start = 0
    first_look = start == 0 and size > 500_000
    if first_look:
        start = size - 500_000
    with open(path, "rb") as f:
        f.seek(start)
        data = f.read()
    if first_look:
        skip = data.find(b"\n") + 1
        data, start = data[skip:], start + skip
    cut = data.rfind(b"\n") + 1
    out = []
    for raw in data[:cut].decode("utf-8", errors="replace").splitlines():
        try:
            e = json.loads(raw)
            ts = float(e["ts"])
        except (ValueError, KeyError, TypeError):
            continue
        private = e.get("to") not in (None, "@a")
        for n, text in enumerate(e.get("lines") or []):
            out.append({"t": time.strftime("%H:%M:%S", time.localtime(ts)), "lvl": "", "msg": str(text),
                        "kind": "server" if e.get("by") in ("server", "script") else "claude",
                        "to": e["to"] if private else "", "at": ts + n * 1e-3})
    return out, start + cut


def _line_time(stamp, clock, file_mtime):
    try:
        if stamp.strip():
            return time.mktime(time.strptime(stamp.strip() + " " + clock, "%d%b%Y %H:%M:%S"))
    except ValueError:
        pass
    try:      # only a clock: the log's own day
        day = time.strftime("%Y-%m-%d", time.localtime(file_mtime))
        return time.mktime(time.strptime(day + " " + clock, "%Y-%m-%d %H:%M:%S"))
    except ValueError:
        return None


def _file_id(st):
    """Which file the log is: Minecraft starts a new latest.log at every start and at midnight. (st_ctime is the
    creation time only on Windows; elsewhere it changes with every write.)"""
    return f"{st.st_ino}-{getattr(st, 'st_birthtime', '') or ''}".replace(":", "")


def log_lines(cursor):
    """New console lines since cursor ('ctime:logpos:sentpos'); without one, the last 2000. Messages Steward
    sent with tellraw never reach the server log, so they come from data/chat_sent.jsonl, slotted in by time."""
    i = inst()
    log, sent_file = i.log_file, i.data("chat_sent.jsonl")
    ctime, pos, spos = (cursor.split(":") + ["", "", ""])[:3] if cursor else ("", "", "")
    try:
        pos, spos = int(pos or 0), int(spos or 0)
    except ValueError:
        cursor, pos, spos = "", 0, 0
    try:
        st = os.stat(log)
    except OSError:
        sent, spos2 = _sent_lines(sent_file, spos if cursor else 0)
        for l in sent:
            l.pop("at", None)
        return {"cursor": f"none:0:{spos2}", "lines": sent[-2000:], "reset": not cursor, "missing": True}
    fid = _file_id(st)
    if not cursor or ctime != fid or pos > st.st_size:
        start, tail, spos = max(0, st.st_size - 1_500_000), True, 0
    else:
        start, tail = pos, False
    with open(log, "rb") as f:
        f.seek(start)
        data = f.read(2_000_000)
    cut = data.rfind(b"\n") + 1
    text = data[:cut].decode("utf-8", errors="replace").splitlines()
    if tail:
        text = (text[1:] if start else text)[-2000:]
    out = []
    for raw in text:
        if not raw.strip() or any(n in raw for n in NOISE):
            continue
        m = LINE_RE.match(raw)
        if not m:
            out.append({"t": "", "lvl": "TRACE" if raw.startswith(("\tat ", "Caused by")) else "", "msg": raw,
                        "kind": "", "at": None})
            continue
        stamp, clock, _thread, lvl, logger, msg = m.groups()
        out.append({"t": clock, "lvl": lvl, "msg": msg, "kind": _line_kind(logger, lvl, msg, i),
                    "at": _line_time(stamp, clock, st.st_mtime)})
    sent, spos = _sent_lines(sent_file, spos)
    if tail:
        first = next((l["at"] for l in out if l["at"] is not None), None)
        sent = [l for l in sent if first is None or l["at"] >= first]
    if sent:
        merged, si = [], 0
        for l in out:
            if l["at"] is not None:
                while si < len(sent) and sent[si]["at"] < l["at"] + 1:
                    merged.append(sent[si])
                    si += 1
            merged.append(l)
        out = merged + sent[si:]
    for l in out:
        l.pop("at", None)
    return {"cursor": f"{fid}:{start + cut}:{spos}", "lines": out, "reset": tail}


# ---------- Claude ----------
def _bridge():
    rt = lead("steward.runtime")
    return getattr(rt, "bridge", None)


NOT_RUNNING = ("Claude isn't running right now. It runs inside Steward's background process (steward run), and "
               "needs Claude Code installed and logged in: see Setup.")


def claude_get(n=80):
    b = _bridge()
    if b is None:
        return {"ok": True, "running": False, "message": NOT_RUNNING, "history": [], "status": claude_status()}
    return {"ok": True, "running": True, "status": claude_status(), "history": b.panel_history(n) or []}


def claude_post(body):
    b = _bridge()
    if b is None:
        return {"ok": False, "error": NOT_RUNNING}
    a = body.get("action")
    if a == "ask":
        text = (body.get("text") or "").strip()
        if not text:
            return {"ok": False, "error": "Type something first."}
        if len(text) > 20000:
            return {"ok": False, "error": "That's too long for one message."}
        r = b.panel_ask(text)
    elif a == "stop":
        r = b.panel_stop()
    elif a == "forget":
        r = b.panel_forget()
    else:
        return {"ok": False, "error": "Unknown action."}
    return {"ok": True, "reply": r if isinstance(r, str) else ""}


# ---------- backups, changes, activity, costs ----------
def backups_get():
    rows = call("steward.control.backup", "list_backups") or []
    s = config.load()["schedule"]
    return {"ok": True, "backups": rows, "total": sum((r.get("size_bytes") or 0) for r in rows),
            "every_min": s.get("backup_every_min"), "keep_days": s.get("backup_keep_days")}


def backups_post(body):
    a = body.get("action")
    if a == "make":
        return {"ok": True, "reply": call("steward.control.backup", "make_backup", reason="panel") or "Backup started."}
    if a == "restore":
        bid = str(body.get("id") or "")
        if not bid:
            return {"ok": False, "error": "Pick a backup."}
        if body.get("confirm") is not True:
            return {"ok": False, "error": "Restoring needs a confirmation."}
        try:
            from steward import server
            if server.find(inst()):
                return {"ok": False, "error": "Stop the server first: a backup can only be restored while it's stopped."}
        except Exception:
            pass
        return {"ok": True, "reply": call("steward.control.backup", "restore", bid) or "Restored."}
    return {"ok": False, "error": "Unknown action."}


def changes_get(n=50):
    return {"ok": True, "runs": call("steward.journal", "list_runs", n=n) or []}


def changes_post(body):
    if body.get("action") != "undo":
        return {"ok": False, "error": "Unknown action."}
    rid = str(body.get("id") or "")
    if not rid:
        return {"ok": False, "error": "Pick a change."}
    return {"ok": True, "reply": call("steward.journal", "undo", rid) or "Undone."}


def activity_get(n=300):
    rows = call("steward.actions", "recent", n, inst())
    return {"ok": True, "rows": list(reversed(rows or []))}


def costs_get(days=30):
    return dict(call("steward.bridge.costs", "summary", days=days) or {}, ok=True)


# ---------- hosting and access ----------
def lan_ips():
    out = set()
    try:
        import psutil
        for addrs in psutil.net_if_addrs().values():
            for a in addrs:
                if a.family == socket.AF_INET and not a.address.startswith(("127.", "169.254.")):
                    out.add(a.address)
    except Exception:
        pass
    return sorted(out)


def panel_urls():
    p = config.load()["panel"]
    urls = [f"http://127.0.0.1:{p['port']}"]
    if p.get("remote"):
        urls += [f"http://{ip}:{p['port']}" for ip in lan_ips()]
    if p.get("https") and tls.STATUS.get("running"):
        hosts = ["127.0.0.1"] + (lan_ips() if p.get("remote") else [])
        urls += [f"https://{h}:{p['https_port']}" for h in hosts]
        pub = config.get("hosting.public_address")
        if pub and p.get("remote"):
            urls.append(f"https://{pub}:{p['https_port']}")
    return urls


def hosting_get():
    s = config.load()
    out = {"ok": True, "hosting": s["hosting"], "panel": s["panel"], "tls": dict(tls.STATUS, self_signed=tls.self_signed()),
           "password_set": auth.password_set(), "panel_urls": panel_urls(), "lan_ips": lan_ips()}
    try:
        out["status"] = call("steward.hosting", "status")
    except Exception as e:
        out["status"] = None
        out["status_error"] = str(e)
    provider = (s["hosting"].get("ddns") or {}).get("provider") or ""
    token = "not set"
    if provider:
        try:
            token = "set" if call("steward.hosting", "ddns_token", provider) else "not set"
        except Exception:
            pass
    out["secrets"] = {"ddns_token": token, "curseforge_key": _secret_state("steward.install.packs", "curseforge_key")}
    accepted = s["hosting"].get("lets_encrypt_terms_accepted") or False
    le = {"terms_url": LE_TERMS, "terms_accepted": accepted, "error": ""}
    try:
        le["error"] = ((call("steward.hosting", "load_state") or {}).get("cert") or {}).get("error") or ""
    except Exception:
        pass
    out["lets_encrypt"] = le
    out["curseforge_key_url"] = CURSEFORGE_KEY_URL
    return out


DDNS_PROVIDERS = ("", "duckdns", "cloudflare", "namecheap")
LE_TERMS = "https://letsencrypt.org/repository/"
LE_NEEDS_TERMS = ("Let's Encrypt asks you to accept its Subscriber Agreement first: read it, tick \"I accept\" "
                  "and save, then turn this on.")


def hosting_post(body, local):
    if body.get("restart_steward"):
        from steward import daemon
        daemon.request("restart")
        return {"ok": True, "note": "Restarting Steward. The panel is back in a few seconds; the Minecraft server keeps running."}
    h, p = body.get("hosting") or {}, body.get("panel") or {}
    change, errors = {}, []
    cur = config.load()["hosting"]
    accept = body.get("accept_le_terms")
    if accept is not None and not isinstance(accept, bool):
        errors.append("Tick \"I accept\" to accept Let's Encrypt's Subscriber Agreement.")
    if h:
        hc = {}
        if "public_address" in h:
            v = str(h["public_address"]).strip()
            if v and not re.fullmatch(r"[A-Za-z0-9.\-:\[\]]{1,253}", v):
                errors.append("The public address should be a domain name or an IP address.")
            hc["public_address"] = v
        for k in ("upnp", "lets_encrypt"):
            if k in h:
                hc[k] = bool(h[k])
        if hc.get("lets_encrypt") and not (accept is True or (accept is None and cur.get("lets_encrypt_terms_accepted"))):
            errors.append(LE_NEEDS_TERMS)
        if isinstance(h.get("ddns"), dict):
            d, dc = h["ddns"], {}
            if "provider" in d:
                if d["provider"] not in DDNS_PROVIDERS:
                    errors.append("Unknown dynamic DNS provider.")
                dc["provider"] = d["provider"]
            if "domain" in d:
                v = str(d["domain"]).strip()
                if v and not re.fullmatch(r"[A-Za-z0-9.\-]{1,253}", v):
                    errors.append("The dynamic DNS domain should be a domain name.")
                dc["domain"] = v
            if "every_min" in d:
                try:
                    dc["every_min"] = max(5, min(1440, int(d["every_min"])))
                except (TypeError, ValueError):
                    errors.append("Update every: a number of minutes.")
            hc["ddns"] = dc
        change["hosting"] = hc
    provider = ((change.get("hosting") or {}).get("ddns") or {}).get("provider", (cur.get("ddns") or {}).get("provider"))
    token = body.get("ddns_token")
    if token is not None and str(token).strip() and not provider:
        errors.append("Pick a dynamic DNS provider first: the token belongs to one.")
    if p:
        if not local:
            return {"ok": False, "error": "Access settings can only be changed on the computer Steward runs on."}
        pc = {}
        for k in ("remote", "https"):
            if k in p:
                pc[k] = bool(p[k])
        for k in ("port", "https_port"):
            if k in p:
                try:
                    n = int(p[k])
                    assert 1024 <= n <= 65535
                    pc[k] = n
                except (TypeError, ValueError, AssertionError):
                    errors.append("Ports must be numbers from 1024 to 65535.")
        if pc.get("remote") and not auth.password_set():
            errors.append("Set a panel password first: other devices need it to log in.")
        change["panel"] = pc
    if errors:
        return {"ok": False, "error": "\n".join(errors)}
    # the secret first: if it's refused, nothing else is saved
    if token is not None and str(token).strip():
        call("steward.hosting", "set_ddns_token", provider, str(token))
    if body.get("clear_ddns_token") and provider:
        call("steward.install.keys", "delete", f"ddns_{provider}")
    if accept is True:
        change.setdefault("hosting", {})["lets_encrypt_terms_accepted"] = time.strftime("%Y-%m-%d")
    elif accept is False:
        change.setdefault("hosting", {}).update(lets_encrypt_terms_accepted=False, lets_encrypt=False)
    if change:
        config.update(change)
    return {"ok": True, "note": "Saved. Access changes apply when Steward restarts (Restart Steward, below)." if p else ""}


def password_post(body, local):
    if not local:
        return {"ok": False, "error": "The password can only be set on the computer Steward runs on."}
    if body.get("clear"):
        auth.set_password("")
        if config.get("panel.remote"):
            config.update({"panel": {"remote": False}})
        return {"ok": True}
    pw = body.get("password") or ""
    if len(pw) < 8:
        return {"ok": False, "error": "Use at least 8 characters."}
    if len(pw) > 200:
        return {"ok": False, "error": "That's too long."}
    auth.set_password(pw)
    return {"ok": True}

