"""Server commands to run the next time nobody is online: things that freeze or interrupt everyone, like /reload.

    steward queue add "COMMAND" ["COMMAND" ...] [--reason TEXT]
    steward queue list
    steward queue clear

They run once nobody has been online for a minute (Steward's scheduler checks), in the order they were added, and
each one goes into the action log with who asked. State: data/<server>/when_empty.json.
"""
import json
import os
import sys
import threading
import time

from steward import actions, config, rcon
from steward import fsutil

EMPTY_FOR_S = 60
_lock = threading.Lock()
_empty_since = {}            # server name -> when it was first seen empty


def _path(inst):
    return inst.data("when_empty.json")


def items(inst=None):
    inst = inst or config.instance()
    try:
        with open(_path(inst), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def _save(inst, rows):
    os.makedirs(inst.data_dir, exist_ok=True)
    if not rows:
        try:
            os.remove(_path(inst))
        except OSError:
            pass
        return
    tmp = _path(inst) + f".{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rows, f, indent=1)
    fsutil.replace(tmp, _path(inst))


def add(inst, commands, reason="", asker=""):
    inst = inst or config.instance()
    if isinstance(commands, str):
        commands = [commands]
    commands = [c.strip().lstrip("/") for c in commands if c and c.strip()]
    if not commands:
        raise ValueError("No commands to queue.")
    for c in commands:
        if len(c.encode("utf-8")) > rcon.MAX_BYTES:
            raise ValueError(f"Command too long for RCON: {c[:60]}...")
    with _lock:
        rows = items(inst)
        rows.append({"commands": commands, "reason": reason or "", "asker": asker or "steward", "added": time.time()})
        _save(inst, rows)
    return len(rows)


def clear(inst=None):
    inst = inst or config.instance()
    with _lock:
        n = len(items(inst))
        _save(inst, [])
    return n


def tick(inst=None, now=None, players=None, log=None):
    """Runs the queue when nobody has been online for a minute. players: the names online (None when the server
    doesn't answer), looked up when not given. Returns the commands run."""
    inst = inst or config.instance()
    now = now if now is not None else time.time()
    log = log or (lambda m: None)
    if not items(inst):
        _empty_since.pop(inst.name, None)
        return []
    if players is None:
        players = rcon.online_players(inst)
    if players is None:
        _empty_since.pop(inst.name, None)          # server down or starting: start counting again when it answers
        return []
    if players:
        _empty_since.pop(inst.name, None)
        return []
    since = _empty_since.setdefault(inst.name, now)
    if now - since < EMPTY_FOR_S:
        return []
    with _lock:
        rows = items(inst)
        _save(inst, [])
    ran = []
    for i, row in enumerate(rows):
        for c in row["commands"]:
            try:
                out = rcon.run(c, inst)
            except (OSError, rcon.RconError) as e:
                log(f"queue: couldn't run {c}: {e}; keeping the rest for later")
                with _lock:
                    left = [dict(row, commands=row["commands"][row["commands"].index(c):])] + rows[i + 1:]
                    _save(inst, left + items(inst))
                return ran
            actions.record("rcon", c, out, inst, asker=row.get("asker"), thread="when-empty queue")
            log(f"queue: ran while nobody was on: {c} -> {str(out)[:200]}")
            ran.append(c)
    return ran


def main(args):
    inst = config.instance()
    a = list(args)
    if a[:1] == ["add"]:
        reason = ""
        if "--reason" in a:
            i = a.index("--reason")
            reason = " ".join(a[i + 1:i + 2])
            del a[i:i + 2]
        from steward import runctx
        ctx = runctx.current()
        for c in a[1:]:
            why = rcon.refusal(c, ctx.role, players_online=[])     # it runs when nobody is on
            if why:
                print(f"Not queued: {why}")
                return 3
        try:
            n = add(inst, a[1:], reason, ctx.asker)
        except ValueError as e:
            print(e)
            return 1
        print(f"Queued. It runs the next time nobody has been online for a minute ({n} waiting).")
        return 0
    if a[:1] == ["clear"]:
        print(f"Cleared {clear(inst)} queued item(s).")
        return 0
    if not a or a[:1] == ["list"]:
        rows = items(inst)
        if not rows:
            print("Nothing is waiting for an empty server.")
        for r in rows:
            print(f"{time.strftime('%m-%d %H:%M', time.localtime(r['added']))} by {r.get('asker')}: "
                  + "; ".join("/" + c for c in r["commands"]) + (f"  ({r['reason']})" if r.get("reason") else ""))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    from steward import cli          # through the same per-role gate as `steward queue`
    sys.exit(cli.main(["queue"] + sys.argv[1:]))
