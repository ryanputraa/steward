"""Pregeneration with Chunky while nobody is online (diagnostics.pregen_when_empty, diagnostics.pregen_radius).

    steward lag pregen [status]     how far it is
    steward lag pregen start        start (or continue) now, whoever is online
    steward lag pregen pause        pause it

Generating terrain while players are on stalls the server; this fills in a square around the world spawn ahead of
time instead. Steward's scheduler checks every 30 seconds: nobody on, Chunky runs; someone joins, Chunky pauses
(Chunky keeps its place, also over restarts). Needs the Chunky mod or plugin in the pack. State:
data/<server>/pregen.json.
"""
import json
import os
import re
import time

from steward import config, rcon


def _path(inst):
    return inst.data("pregen.json")


def load(inst):
    try:
        with open(_path(inst), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save(inst, st):
    os.makedirs(inst.data_dir, exist_ok=True)
    with open(_path(inst), "w", encoding="utf-8") as f:
        json.dump(st, f, indent=1)


def chunky_installed(inst):
    try:
        return any("chunky" in f.lower() and f.endswith(".jar") for f in os.listdir(inst.mods_dir))
    except OSError:
        return False


def _cmd(inst, c):
    return re.sub("\u00a7.", "", rcon.run(c, inst) or "").strip()


def running(inst):
    out = _cmd(inst, "chunky progress")
    return bool(out) and "No tasks running" not in out and "no tasks" not in out.lower()


def generate(inst, st):
    """Starts the task the first time, continues it after that. Returns Chunky's reply, or None when finished."""
    if not st.get("started"):
        radius = int(config.get("diagnostics.pregen_radius") or 5000)
        for c in ("chunky world minecraft:overworld", "chunky shape square", "chunky spawn", f"chunky radius {radius}"):
            _cmd(inst, c)
        out = _cmd(inst, "chunky start")
        if "already" in out or "To continue" in out:
            out = _cmd(inst, "chunky continue")
        st.update(started=time.time(), radius=radius)
        save(inst, st)
        return out
    out = _cmd(inst, "chunky continue")
    return None if "No tasks to continue" in out or "no tasks" in out.lower() else out


def tick(inst=None, players=None, log=None):
    """One check (the scheduler's). Returns what it did, or None."""
    inst = inst or config.instance()
    log = log or (lambda m: None)
    st = load(inst)
    if st.get("finished") or players is None or not chunky_installed(inst):
        return None
    try:
        busy = running(inst)
        if not players and not busy:
            out = generate(inst, st)
            if out is None:
                st["finished"] = time.time()
                save(inst, st)
                log("pregen: finished, Chunky has nothing left to generate")
                return "finished"
            log("pregen: nobody online, generating: " + out[:200])
            return "started"
        if players and busy:
            log(f"pregen: {len(players)} online, pausing: " + _cmd(inst, "chunky pause")[:200])
            return "paused"
    except (OSError, rcon.RconError) as e:
        log(f"pregen: server not answering ({e})")
    return None


def main(args):
    inst = config.instance()
    a = args[:1]
    if not chunky_installed(inst):
        print("Chunky isn't in the mods folder, so there's nothing to pregenerate with.")
        return 1
    try:
        if a == ["start"]:
            print(generate(inst, load(inst)) or "Chunky has nothing left to generate.")
        elif a == ["pause"]:
            print(_cmd(inst, "chunky pause"))
        else:
            st = load(inst)
            print(_cmd(inst, "chunky progress") or "No answer from Chunky.")
            print("Pregen while nobody is on is " + ("on" if config.get("diagnostics.pregen_when_empty") else "off")
                  + (", finished." if st.get("finished") else "."))
    except (OSError, rcon.RconError) as e:
        print(f"The server didn't answer: {e}")
        return 1
    return 0
