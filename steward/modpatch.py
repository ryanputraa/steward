"""Mod patches: a fixed or changed mod jar swapped in for the pack's own, with automatic rollback.

    steward patch list                          the patches and their state
    steward patch stage JAR REPLACES [NAME]     put JAR in place of the mod jar REPLACES (a file name in the mods
                                                folder) at the next server start
    steward patch revert NAME                   put the original jar back (now if the server is stopped, otherwise
                                                at the next start)

A running server holds its jars open, so a patch is staged (copied into Steward's data folder) and swapped in just
before the server next starts (apply_pending, called by server.start). The original jar is kept in
data/<server>/patches/originals/. A new patch is on trial: if the server crashes and the crash report names the
patched mod, or shows a mixin failure, the watchdog puts the original back before it restarts the server. Once the
server has run 30 minutes with the patch, it is kept.

The list lives in the server's settings ("patches"); each entry:
    {"name", "jar", "replaces", "staged": bool, "state": staged|trial|kept|revert_pending|reverted,
     "ids": [mod ids and mixin configs found in the jar], "staged_at", "applied_at"}
"""
import json
import os
import re
import shutil
import time
import zipfile

from steward import config
from steward import fsutil

CONFIRM_AFTER_S = 30 * 60
MIXIN_FAILURE = re.compile(r"Mixin(Apply|Transformer|Target|Prepare)?Error|InvalidMixinException|"
                           r"InvalidInjectionException|Mixin \[.*\] from phase|failed injection check|"
                           r"Critical injection failure|MixinApplyError")


def _inst(inst=None):
    return inst or config.instance()


def _dir(inst, *parts):
    return inst.data("patches", *parts)


def patches(inst=None):
    inst = _inst(inst)
    return [dict(p) for p in (inst.cfg.get("patches") or [])]


def _save(inst, rows):
    config.update({"servers": {inst.name: {"patches": rows}}})
    inst.cfg["patches"] = rows


def _log(inst, line):
    try:
        os.makedirs(_dir(inst), exist_ok=True)
        with open(_dir(inst, "patches.log"), "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + line + "\n")
    except OSError:
        pass


def identifiers(jar_path):
    """Words that mean this mod in a crash report: its mod ids and mixin config names."""
    ids = set()
    try:
        with zipfile.ZipFile(jar_path) as z:
            names = z.namelist()
            for n in names:
                base = n.rsplit("/", 1)[-1]
                if base.endswith(".json") and "mixins" in base and "/" not in n.strip("/"):
                    ids.add(base)
            for toml in ("META-INF/neoforge.mods.toml", "META-INF/mods.toml"):
                if toml in names:
                    text = z.read(toml).decode("utf-8", errors="replace")
                    ids.update(re.findall(r'modId\s*=\s*"([^"]+)"', text))
                    ids.update(re.findall(r'config\s*=\s*"([^"]+\.json)"', text))
            if "fabric.mod.json" in names:
                try:
                    data = json.loads(z.read("fabric.mod.json").decode("utf-8", errors="replace"))
                    if data.get("id"):
                        ids.add(data["id"])
                    for m in data.get("mixins") or []:
                        ids.add(m if isinstance(m, str) else (m.get("config") or ""))
                except ValueError:
                    pass
    except (OSError, zipfile.BadZipFile):
        pass
    ids.discard("")
    ids.discard("minecraft")
    return sorted(ids)


def stage(inst, new_jar_path, replaces_name, name=None):
    """Copies the patched jar into Steward's data and records it, to be swapped in at the next start."""
    inst = _inst(inst)
    if not os.path.isfile(new_jar_path):
        raise FileNotFoundError(f"No such jar: {new_jar_path}")
    replaces_name = os.path.basename(replaces_name)
    jar = os.path.basename(new_jar_path)
    name = name or os.path.splitext(jar)[0]
    os.makedirs(_dir(inst, "staged"), exist_ok=True)
    shutil.copy2(new_jar_path, _dir(inst, "staged", jar))
    rows = [p for p in patches(inst) if p.get("name") != name]
    ids = identifiers(new_jar_path)
    stem = re.sub(r"[-_][\d.]+.*$", "", os.path.splitext(jar)[0])
    if stem:
        ids.append(stem)
    rows.append({"name": name, "jar": jar, "replaces": replaces_name, "staged": True, "state": "staged",
                 "ids": sorted(set(ids)), "staged_at": time.time(), "applied_at": None})
    _save(inst, rows)
    _log(inst, f"staged {name}: {jar} in place of {replaces_name}")
    return (f"Staged {jar} in place of {replaces_name}. It goes in at the next server start, on trial: if the "
            "server crashes because of it, the original comes back automatically.")


def _swap_in(inst, p):
    mods = inst.mods_dir
    os.makedirs(mods, exist_ok=True)
    os.makedirs(_dir(inst, "originals"), exist_ok=True)
    orig = os.path.join(mods, p["replaces"])
    if os.path.exists(orig) and p["replaces"] != p["jar"]:
        fsutil.replace(orig, _dir(inst, "originals", p["replaces"]))
    elif os.path.exists(orig):
        shutil.copy2(orig, _dir(inst, "originals", p["replaces"]))
    shutil.copy2(_dir(inst, "staged", p["jar"]), os.path.join(mods, p["jar"]))


def _swap_out(inst, p):
    """Takes the patched jar out of the mods folder and puts the original back."""
    mods = inst.mods_dir
    os.makedirs(_dir(inst, "reverted"), exist_ok=True)
    patched = os.path.join(mods, p["jar"])
    saved = _dir(inst, "originals", p["replaces"])
    if os.path.exists(patched):
        fsutil.replace(patched, _dir(inst, "reverted", p["jar"]))
    if os.path.exists(saved):
        fsutil.replace(saved, os.path.join(mods, p["replaces"]))


def apply_pending(inst=None):
    """Swaps staged jars in (and pending reverts out). Called with the server stopped, just before it starts.
    Never raises: a failed swap is logged and left for next time. Returns what was done."""
    try:
        inst = _inst(inst)
        rows = patches(inst)
    except Exception:
        return []
    done, changed = [], False
    for p in rows:
        try:
            if p.get("state") == "revert_pending":
                _swap_out(inst, p)
                p.update(state="reverted", staged=False)
                done.append(f"reverted {p['name']}")
                changed = True
            elif p.get("staged"):
                _swap_in(inst, p)
                p.update(staged=False, state="trial", applied_at=time.time())
                done.append(f"{p['replaces']} -> {p['jar']}")
                changed = True
        except (OSError, KeyError) as e:
            done.append(f"swap failed for {p.get('name')}: {e}")
    if changed:
        try:
            _save(inst, rows)
        except Exception as e:
            done.append(f"couldn't save the patch list: {e}")
    for line in done:
        _log(inst, line)
    return done


def revert(inst, name):
    """Puts the original jar back now when the server is stopped, else at the next start."""
    inst = _inst(inst)
    rows = patches(inst)
    p = next((r for r in rows if r.get("name") == name), None)
    if not p:
        return f"No patch called {name}."
    if p.get("staged"):
        p.update(staged=False, state="reverted")
        _save(inst, rows)
        _log(inst, f"unstaged {name}")
        return f"{name} was only staged; it won't go in."
    if p.get("state") == "reverted":
        return f"{name} is already reverted."
    from steward import server
    if server.find(inst):
        p["state"] = "revert_pending"
        _save(inst, rows)
        return f"The original of {name} goes back at the next server start (the running server holds its jars)."
    _swap_out(inst, p)
    p["state"] = "reverted"
    _save(inst, rows)
    _log(inst, f"reverted {name}")
    return f"Reverted {name}: {p['replaces']} is back in the mods folder."


def on_crash(inst, crash_text):
    """After a crash: reverts patches still on trial when the crash names the patched mod, or is a mixin failure.
    Returns a message saying what was done, or None."""
    inst = _inst(inst)
    text = crash_text or ""
    low = text.lower()
    mixin = bool(MIXIN_FAILURE.search(text))
    rows = patches(inst)
    msgs, changed = [], False
    for p in rows:
        if p.get("state") != "trial":
            continue
        words = [w for w in (p.get("ids") or []) + [p.get("jar") or ""] if w and len(w) > 2]
        named = any(w.lower() in low for w in words)
        if not (named or mixin):
            continue
        why = "names the patched mod" if named else "is a mixin failure"
        try:
            _swap_out(inst, p)
            p["state"] = "reverted"
            changed = True
            msgs.append(f"The crash {why}, so the patch {p['name']} was taken out and the original "
                        f"{p['replaces']} put back.")
            _log(inst, f"reverted {p['name']} after a crash ({why})")
        except OSError as e:
            msgs.append(f"The crash {why}, but putting the original {p['replaces']} back failed: {e}")
    if changed:
        _save(inst, rows)
    return " ".join(msgs) or None


def confirm_good(inst=None, now=None):
    """Patches on trial are kept once the server has run 30 minutes with them."""
    from steward import server
    inst = _inst(inst)
    now = now or time.time()
    rows = patches(inst)
    if not any(p.get("state") == "trial" for p in rows):
        return []
    proc = server.find(inst)
    if not proc:
        return []
    try:
        started = proc.create_time()
    except Exception:
        return []
    kept = []
    for p in rows:
        if p.get("state") == "trial" and (p.get("applied_at") or now) <= started + 60 and \
                now - started >= CONFIRM_AFTER_S:
            p["state"] = "kept"
            kept.append(p["name"])
            _log(inst, f"kept {p['name']} after 30 minutes without a crash")
    if kept:
        _save(inst, rows)
    return kept


def main(args):
    inst = config.instance()
    if not args or args[0] == "list":
        rows = patches(inst)
        if not rows:
            print("No mod patches.")
        for p in rows:
            print(f"{p['name']}: {p['jar']} in place of {p['replaces']} ({p.get('state')})")
        return 0
    if args[0] == "stage" and len(args) >= 3:
        try:
            print(stage(inst, args[1], args[2], args[3] if len(args) > 3 else None))
        except OSError as e:
            print(f"Couldn't stage it: {e}")
            return 1
        return 0
    if args[0] == "revert" and len(args) >= 2:
        print(revert(inst, args[1]))
        return 0
    print(__doc__)
    return 2
