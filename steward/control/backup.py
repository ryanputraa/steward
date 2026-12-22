"""Incremental backups of the server: make, list, restore.

    steward backup                      the backups, newest first
    steward backup make [REASON]        make one now
    steward backup restore ID [--all]   put the world back as it was in backup ID (the server must be stopped);
                                        --all also puts back the configs and other files it holds
    steward backup prune                drop backups older than schedule.backup_keep_days (the newest 3 stay)

Each backup is a folder under Steward/backups/<server>/<ID>/files holding the world, the configs and the server's
other small files. A file that hasn't changed since the previous backup is a hard link to it, so it takes no space
(a plain copy on file systems without hard links). Logs, crash reports, the trash, flight recordings, libraries and
the mod jars themselves are left out; the list of mod jars is kept in the backup's meta.json. While the server runs,
saving is paused around the copy (save-off, save-all flush ... save-on).
"""
import json
import os
import shutil
import sys
import threading
import time

from steward import config, rcon
from steward import fsutil

SKIP_TOP = {"logs", "crash-reports", "backups", "backup", ".steward_trash", "libraries", "mods", "jfr",
            "cache", ".cache", "versions", "simplebackups", "ftbbackups", "ftbbackups2", ".fabric", ".quilt",
            "steward"}
SKIP_ANY = {"jfr", "__pycache__"}
SKIP_FILES = {"session.lock"}
SKIP_EXT = (".jar", ".log", ".log.gz", ".jfr", ".tmp", ".partial")
KEEP_NEWEST = 3
_busy = threading.Lock()


def _inst(inst=None):
    return inst or config.instance()


def _root(inst):
    return inst.backups_dir


def _new_id(inst, now):
    base = time.strftime("%Y-%m-%d_%H-%M-%S", time.localtime(now))
    bid, n = base, 1
    while os.path.exists(os.path.join(_root(inst), bid)):
        n += 1
        bid = f"{base}_{n}"
    return bid


def _meta(path):
    try:
        with open(os.path.join(path, "meta.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def list_backups(inst=None):
    """[{id, time, size_bytes, kind, reason, total_bytes, files}] newest first. size_bytes is the space the
    backup itself takes (files that changed); total_bytes the size of everything in it."""
    inst = _inst(inst)
    out = []
    try:
        names = os.listdir(_root(inst))
    except OSError:
        return []
    for n in names:
        p = os.path.join(_root(inst), n)
        m = _meta(p) if os.path.isdir(p) and not n.endswith(".partial") else None
        if not m:
            continue
        out.append({"id": n, "time": m.get("time"), "size_bytes": m.get("size_bytes", 0), "kind": m.get("kind", ""),
                    "reason": m.get("reason", ""), "total_bytes": m.get("total_bytes", 0),
                    "files": m.get("files", 0)})
    out.sort(key=lambda r: r["time"] or 0, reverse=True)
    return out


def _is_link(p):
    """A symlink, or a Windows junction (which os.path.islink doesn't count): never followed, so a link to
    another drive can't pull it into the backup."""
    return os.path.islink(p) or (hasattr(os.path, "isjunction") and os.path.isjunction(p))


def _walk(server_dir):
    """(relative path, absolute path) of every file a backup holds."""
    for d, dirs, files in os.walk(server_dir):
        rel_d = os.path.relpath(d, server_dir)
        top = rel_d == "."
        dirs[:] = [x for x in dirs if x not in SKIP_ANY and not (top and x.lower() in SKIP_TOP)
                   and not _is_link(os.path.join(d, x))]
        for f in files:
            low = f.lower()
            if low in SKIP_FILES or low.endswith(SKIP_EXT) or low.startswith("hs_err_pid"):
                continue
            ap = os.path.join(d, f)
            if os.path.islink(ap):
                continue
            yield (f if top else os.path.join(rel_d, f)), ap


def _mods_list(inst):
    out = []
    try:
        for f in sorted(os.listdir(inst.mods_dir)):
            p = os.path.join(inst.mods_dir, f)
            if os.path.isfile(p):
                out.append({"name": f, "size": os.path.getsize(p)})
    except OSError:
        pass
    return out


def _same(a_stat, prev_path):
    try:
        b = os.stat(prev_path)
    except OSError:
        return False
    return b.st_size == a_stat.st_size and b.st_mtime_ns == a_stat.st_mtime_ns


def backup(inst=None, reason="", kind="manual", log=None):
    """Makes one backup now and returns its id. Raises RuntimeError when another backup is running."""
    inst = _inst(inst)
    log = log or (lambda m: None)
    if not _busy.acquire(blocking=False):
        raise RuntimeError("A backup is already being made.")
    paused = False
    try:
        os.makedirs(_root(inst), exist_ok=True)
        from steward import server
        if server.find(inst):
            try:
                rcon.run_many(["save-off", "save-all flush"], inst)
                paused = True
            except (OSError, rcon.RconError) as e:
                log(f"backup: couldn't pause saving ({e}); copying anyway")
        now = time.time()
        prev = list_backups(inst)
        # \\?\ paths on Windows: a backup sits deeper than the server folder, so a world file close to the
        # 260 character limit there would be past it here (and os.walk skips folders it can't open)
        L = fsutil.long_path
        prev_files = L(os.path.join(_root(inst), prev[0]["id"], "files")) if prev else None
        bid = _new_id(inst, now)
        work = os.path.join(_root(inst), bid + ".partial")
        shutil.rmtree(work, ignore_errors=True)
        dest_root = L(os.path.join(work, "files"))
        os.makedirs(dest_root)
        n = linked = 0
        new_bytes = total = 0
        errors = []
        for rel, src in _walk(L(inst.server_dir)):
            dst = os.path.join(dest_root, rel)
            try:
                st = os.stat(src)
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                done = False
                if prev_files:
                    old = os.path.join(prev_files, rel)
                    if _same(st, old):
                        try:
                            os.link(old, dst)
                            done = True
                            linked += 1
                        except OSError:
                            pass
                if not done:
                    shutil.copy2(src, dst)
                    new_bytes += st.st_size
                n += 1
                total += st.st_size
            except OSError as e:
                errors.append(f"{rel}: {e}")
        meta = {"id": bid, "time": now, "kind": kind, "reason": reason, "files": n, "linked": linked,
                "size_bytes": new_bytes, "total_bytes": total, "mods": _mods_list(inst),
                "level_name": os.path.basename(inst.world_dir), "errors": errors[:50]}
        with open(os.path.join(work, "meta.json"), "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=1)
        fsutil.replace(work, os.path.join(_root(inst), bid))
        log(f"backup {bid}: {n} files, {linked} unchanged, {new_bytes / 2 ** 20:.1f} MB new"
            + (f", {len(errors)} unreadable" if errors else ""))
        return bid
    finally:
        if paused:
            try:
                rcon.run("save-on", inst)
            except (OSError, rcon.RconError) as e:
                log(f"backup: couldn't turn saving back on: {e}")
        _busy.release()


def prune(inst=None, now=None, keep_days=None):
    """Drops backups older than keep_days, always keeping the newest 3. Returns the ids dropped."""
    inst = _inst(inst)
    now = now or time.time()
    if keep_days is None:
        keep_days = float(config.load()["schedule"].get("backup_keep_days") or 14)
    rows = list_backups(inst)
    dropped = []
    for r in rows[KEEP_NEWEST:]:
        if r["time"] and now - r["time"] > keep_days * 86400:
            shutil.rmtree(fsutil.long_path(os.path.join(_root(inst), r["id"])), ignore_errors=True)
            dropped.append(r["id"])
    for n in os.listdir(_root(inst)) if os.path.isdir(_root(inst)) else []:
        p = os.path.join(_root(inst), n)
        if n.endswith(".partial") and not _busy.locked() and now - os.path.getmtime(p) > 3600:
            shutil.rmtree(fsutil.long_path(p), ignore_errors=True)
    return dropped


def run_scheduled(inst=None, log=None):
    """A backup from the scheduler, then pruning."""
    inst = _inst(inst)
    bid = backup(inst, "scheduled", "auto", log)
    prune(inst)
    return bid


def make_backup(reason="panel", inst=None, wait=False):
    """Starts a backup (in the background unless wait) and says so. The panel calls this."""
    inst = _inst(inst)
    if _busy.locked():
        return "A backup is already being made."
    if wait:
        try:
            bid = backup(inst, reason, "manual")
        except RuntimeError as e:
            return str(e)
        prune(inst)
        return f"Backup {bid} made."

    def go():
        try:
            backup(inst, reason, "manual")
            prune(inst)
        except Exception:
            pass
    threading.Thread(target=go, name="backup", daemon=True).start()
    return "Backup started. It shows in the list when it's done."


def _world_dirs(inst):
    level = os.path.basename(inst.world_dir)
    out = [level]
    try:
        for n in os.listdir(inst.server_dir):
            if n.startswith(level + "_") and os.path.isdir(inst.path(n)):
                out.append(n)          # Paper / Bukkit keep the nether and the end beside the world
    except OSError:
        pass
    return out


def restore(id, inst=None, everything=False):
    """Puts backup id back. Refuses while the server runs. The current world is moved to the trash folder first."""
    inst = _inst(inst)
    from steward import server
    if server.find(inst):
        return "Stop the server first: a backup can only be restored while it's stopped."
    src = os.path.join(_root(inst), os.path.basename(str(id)), "files")
    if not os.path.isdir(src) or str(id).endswith(".partial"):
        return f"There's no backup {id}."
    stamp = time.strftime("%Y-%m-%d_%H-%M-%S")
    aside, n = inst.path(".steward_trash", f"before-restore-{stamp}"), 1
    while os.path.exists(aside):
        n += 1
        aside = inst.path(".steward_trash", f"before-restore-{stamp}_{n}")
    stamp = os.path.basename(aside)[len("before-restore-"):]
    level = os.path.basename(inst.world_dir)
    meta = _meta(os.path.join(_root(inst), os.path.basename(str(id)))) or {}
    snap_level = meta.get("level_name") or level
    moved = []
    os.makedirs(aside, exist_ok=True)
    for w in _world_dirs(inst):
        if os.path.exists(inst.path(w)):
            fsutil.replace(inst.path(w), os.path.join(aside, w))   # retried: an indexer may be reading it
            moved.append(w)
    n = 0
    L = fsutil.long_path
    src = L(src)
    for d, _, files in os.walk(src):
        rel_d = os.path.relpath(d, src)
        parts = [] if rel_d == "." else rel_d.split(os.sep)
        is_world = bool(parts) and (parts[0] == snap_level or parts[0].startswith(snap_level + "_"))
        if not is_world and not everything:
            continue
        if is_world and snap_level != level:
            parts = [level + parts[0][len(snap_level):]] + parts[1:]
        for f in files:
            rel = os.path.join(*parts, f)
            dst = L(inst.path(rel))
            if not is_world and os.path.exists(dst):
                keep = L(os.path.join(aside, rel))       # the file the restore replaces
                os.makedirs(os.path.dirname(keep), exist_ok=True)
                shutil.copy2(dst, keep)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(os.path.join(d, f), dst)
            n += 1
    from steward import actions
    actions.record("backup", f"restored {id}" + (" (everything)" if everything else " (world)"), inst=inst)
    return (f"Restored backup {id}: {n} files. The world as it was before is in .steward_trash/before-restore-{stamp}"
            + (" (with the files the restore replaced)." if everything else "."))


def main(args):
    inst = config.instance()
    a = list(args)
    if not a or a[0] == "list":
        rows = list_backups(inst)
        if not rows:
            print("No backups yet.")
        for r in rows:
            print(f"{r['id']}  {r['kind']:<7} {r['size_bytes'] / 2 ** 20:8.1f} MB new of "
                  f"{r['total_bytes'] / 2 ** 20:.1f} MB  {r['reason']}")
        return 0
    if a[0] == "make":
        try:
            bid = backup(inst, " ".join(a[1:]) or "made with steward backup", "manual", log=print)
        except RuntimeError as e:
            print(e)
            return 1
        prune(inst)
        print(f"Backup {bid} made.")
        return 0
    if a[0] == "restore" and len(a) >= 2:
        print(restore(a[1], inst, everything="--all" in a))
        return 0
    if a[0] == "prune":
        d = prune(inst)
        print(f"Dropped {len(d)} old backup(s).")
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    from steward import cli          # through the same per-role gate as `steward backup`
    sys.exit(cli.main(["backup"] + sys.argv[1:]))
