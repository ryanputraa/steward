"""The change journal: what Claude changed in the server's text files, run by run, and undo.

    steward changes list [N]               the latest runs that changed files (default 20)
    steward changes show RUN [PATH]        what one run changed, with the differences
    steward changes undo RUN               put those files back as they were before the run
    steward changes prune                  drop runs older than 30 days (done by itself every few hours)

Before each Claude run Steward notes every small text file in the server folder (configs, scripts, properties,
lists: config/, defaultconfigs/, kubejs/, scripts/ and *.properties, *.json, *.toml, *.txt, *.yml, *.yaml,
*.cfg anywhere, at most 6 folders deep and 1 MB each; never the world, logs, crash reports, mod jars or the
trash). After the run it looks again and records what changed. File contents are kept once each, named by their
SHA-256, under Steward's data folder for this server (journal/objects); the runs are in journal/journal.jsonl.

Undo puts each file back as it was before the run, unless it has changed again since (then it says which and
leaves it). A file the run created is moved to the server's .steward_trash. An undo is itself a run, so it can
be undone too.

Several conversations can run at once; a change another conversation made while a run was going shows up in
that run's record too.

In code:
    token = journal.begin(thread, asker)      before a run
    run = journal.finish(token)               after: the recorded run, or None when nothing changed
    journal.list_runs(n=50), journal.undo(run_id) -> message
"""
import difflib
import fnmatch
import hashlib
import json
import os
import re
import shutil
import sys
import threading
import time
import uuid

from steward import config
from steward import fsutil

TEXT_DIRS = ("config", "defaultconfigs", "kubejs", "scripts")
TEXT_EXT = (".properties", ".json", ".toml", ".txt", ".yml", ".yaml", ".cfg", ".json5", ".snbt", ".js", ".zs",
            ".ini", ".conf", ".mcmeta")
SKIP_DIRS = {"world", "logs", "crash-reports", ".steward_trash", "steward", "backups", "libraries", "versions",
             "cache", ".cache", ".fabric", ".git", "node_modules", "debug", "screenshots", "local"}
SKIP_PATHS = ("kubejs/exported", "kubejs/probe", "kubejs/.cache", "config/.cache")
SKIP_FILES = {"usercache.json", "usernamecache.json", "banned-ips.json.tmp"}
MAX_DEPTH = 6
MAX_SIZE = 1_000_000
KEEP_DAYS = 30                  # runs older than this are dropped...
MAX_STORE = 512 * 2 ** 20       # ...and the oldest go first while the stored contents are bigger than this
PRUNE_EVERY = 6 * 3600
# the RCON password is kept out of the journal: whoever can read Steward's data or `steward changes show` would
# otherwise see it. Undo puts the current password back in its place.
SECRET_LINE = re.compile(rb"^(\s*rcon\.password\s*[=:]).*$", re.M)
HIDDEN = b"<kept out of the change journal>"
_lock = threading.RLock()


def jdir(inst=None):
    return (inst or config.instance()).data("journal")


def _store(inst):
    d = jdir(inst)
    os.makedirs(os.path.join(d, "objects"), exist_ok=True)
    return d


# ---------- which files ----------
def _world_dirs(inst):
    out = set()
    try:
        from steward import props
        out.add((props.read(inst.props_file).get("level-name") or "world").replace("\\", "/").split("/")[0])
    except Exception:
        out.add("world")
    return out


def tracked(rel):
    """Is this path (relative, with /) one the journal follows?"""
    low = rel.lower()
    if os.path.basename(low) in SKIP_FILES or low.endswith((".jar", ".zip", ".tmp", ".bak", ".lock")):
        return False
    first = low.split("/")[0]
    return first in TEXT_DIRS or low.endswith(TEXT_EXT)


def walk(inst=None):
    """{relative path: (mtime_ns, size)} for every tracked file."""
    inst = inst or config.instance()
    root = inst.server_dir
    skip_top = SKIP_DIRS | _world_dirs(inst)
    out = {}

    def scan(folder, rel, depth):
        try:
            entries = list(os.scandir(folder))
        except OSError:
            return
        if depth == 1 and any(e.name == "level.dat" for e in entries) and rel:
            return                                   # another world folder
        for e in entries:
            r = f"{rel}/{e.name}" if rel else e.name
            try:
                if getattr(e, "is_junction", lambda: False)():
                    continue                         # a Windows junction: never followed out of the folder
                if e.is_dir(follow_symlinks=False):
                    if depth == 0 and e.name.lower() in skip_top:
                        continue
                    if r.lower() in SKIP_PATHS or e.name.lower() in (".git", "node_modules", ".cache"):
                        continue
                    if depth + 1 < MAX_DEPTH:
                        scan(e.path, r, depth + 1)
                elif e.is_file(follow_symlinks=False):
                    if not tracked(r):
                        continue
                    st = e.stat()
                    if st.st_size <= MAX_SIZE:
                        out[r] = (st.st_mtime_ns, st.st_size)
            except OSError:
                continue
    scan(root, "", 0)
    return out


def _hash_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        data = f.read(MAX_SIZE + 1)
    if b"\x00" in data[:8192]:
        return None, None                         # not text
    if path.lower().endswith(".properties"):
        data = SECRET_LINE.sub(lambda m: m.group(1) + HIDDEN, data)
    h.update(data)
    return h.hexdigest(), data


def _unhide(data, target):
    """Old contents with the password placeholder: the password from the file as it is now goes back in."""
    if HIDDEN not in data:
        return data
    try:
        with open(target, "rb") as f:
            now = SECRET_LINE.search(f.read(MAX_SIZE + 1))
    except OSError:
        now = None
    if not now:
        return SECRET_LINE.sub(lambda m: m.group(1), data)
    return SECRET_LINE.sub(lambda m: now.group(0), data)


def _inside(root, path):
    return fsutil.within(root, path)          # links and junctions followed; case ignored on Windows


def _load_cache(inst):
    try:
        with open(os.path.join(jdir(inst), "cache.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save_cache(inst, cache):
    d = _store(inst)
    tmp = os.path.join(d, "cache.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cache, f)
    fsutil.replace(tmp, os.path.join(d, "cache.json"))


def snapshot(inst=None):
    """{relative path: sha256} of every tracked text file, storing the contents of any not stored yet. Files whose
    modification time and size haven't changed since the last look aren't read again."""
    inst = inst or config.instance()
    with _lock:
        d = _store(inst)
        cache = _load_cache(inst)
        files = walk(inst)
        out, new_cache = {}, {}
        for rel, (mtime, size) in files.items():
            hit = cache.get(rel)
            if hit and hit[0] == mtime and hit[1] == size:
                if not hit[2]:
                    new_cache[rel] = hit                  # not a text file: skipped until it changes
                    continue
                if os.path.exists(os.path.join(d, "objects", hit[2])):
                    out[rel] = hit[2]
                    new_cache[rel] = hit
                    continue
            try:
                sha, data = _hash_file(os.path.join(inst.server_dir, rel))
            except OSError:
                continue
            if not sha:
                new_cache[rel] = [mtime, size, ""]
                continue
            obj = os.path.join(d, "objects", sha)
            if not os.path.exists(obj):
                tmp = obj + "." + uuid.uuid4().hex[:8] + ".tmp"
                with open(tmp, "wb") as f:
                    f.write(data)
                fsutil.replace(tmp, obj)
            out[rel] = sha
            new_cache[rel] = [mtime, size, sha]
        _save_cache(inst, new_cache)
        return out


def diff(before, after):
    files = []
    for rel in sorted(set(before) | set(after)):
        b, a = before.get(rel), after.get(rel)
        if b == a:
            continue
        files.append({"path": rel, "change": "added" if b is None else "deleted" if a is None else "modified",
                      "before": b, "after": a})
    return files


# ---------- runs ----------
def _new_id():
    return time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]


def _append(inst, run):
    d = _store(inst)
    with _lock, open(os.path.join(d, "journal.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(run, ensure_ascii=False) + "\n")


def begin(thread="", asker="", inst=None):
    """Notes the files before a run. Returns a token for finish()."""
    inst = inst or config.instance()
    return {"inst": inst, "thread": thread, "asker": asker, "ts": time.time(), "before": snapshot(inst)}


def finish(token, inst=None):
    """Notes the files after the run and records what changed. Returns the run, or None when nothing changed."""
    inst = inst or token.get("inst") or config.instance()
    files = diff(token["before"], snapshot(inst))
    if not files:
        return None
    run = {"id": _new_id(), "ts": round(time.time(), 3), "started": round(token.get("ts") or time.time(), 3),
           "thread": token.get("thread") or "", "asker": token.get("asker") or "", "files": files}
    _append(inst, run)
    try:
        maybe_prune(inst)
    except Exception:
        pass
    return run


# ---------- pruning ----------
def maybe_prune(inst=None, now=None):
    """prune() at most every PRUNE_EVERY seconds (a stamp file in the journal folder says when it last ran)."""
    inst = inst or config.instance()
    now = now or time.time()
    stamp = os.path.join(_store(inst), "pruned")
    try:
        if now - os.path.getmtime(stamp) < PRUNE_EVERY:
            return None
    except OSError:
        pass
    result = prune(inst, now=now)
    with open(stamp, "w", encoding="utf-8") as f:
        f.write(str(now))
    return result


def prune(inst=None, keep_days=KEEP_DAYS, max_bytes=MAX_STORE, now=None):
    """Drops runs older than keep_days, then the oldest while the stored contents are over max_bytes, and deletes
    the contents nothing refers to any more (neither a kept run nor the current files). Returns
    {"runs": dropped, "objects": deleted, "bytes": left}."""
    inst = inst or config.instance()
    now = now or time.time()
    with _lock:
        d = _store(inst)
        runs = all_runs(inst)
        kept = [r for r in runs if float(r.get("ts") or 0) >= now - keep_days * 86400]
        objects = os.path.join(d, "objects")
        sizes = {}
        for name in os.listdir(objects):
            try:
                sizes[name] = os.path.getsize(os.path.join(objects, name))
            except OSError:
                pass
        current = {v[2] for v in _load_cache(inst).values() if isinstance(v, list) and len(v) > 2 and v[2]}

        def used(rows):
            refs = set(current)
            for r in rows:
                for f in r.get("files") or []:
                    refs.update(x for x in (f.get("before"), f.get("after")) if x)
            return refs

        refs = used(kept)
        while kept and sum(sizes.get(x, 0) for x in refs) > max_bytes:
            kept = kept[1:]                          # the oldest first
            refs = used(kept)
        if len(kept) != len(runs):
            tmp = os.path.join(d, "journal.jsonl.tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                for r in kept:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
            fsutil.replace(tmp, os.path.join(d, "journal.jsonl"))
        deleted = 0
        for name in list(sizes):
            if name in refs or name.endswith(".tmp") and now - _mtime(os.path.join(objects, name)) < 3600:
                continue
            try:
                os.remove(os.path.join(objects, name))
                deleted += 1
                sizes.pop(name)
            except OSError:
                pass
        return {"runs": len(runs) - len(kept), "objects": deleted, "bytes": sum(sizes.values())}


def _mtime(p):
    try:
        return os.path.getmtime(p)
    except OSError:
        return 0


def all_runs(inst=None):
    try:
        with open(os.path.join(jdir(inst), "journal.jsonl"), encoding="utf-8") as f:
            rows = []
            for l in f:
                try:
                    rows.append(json.loads(l))
                except ValueError:
                    pass
            return rows
    except OSError:
        return []


def list_runs(n=50, inst=None):
    """The latest n runs that changed files, newest first."""
    return list(reversed(all_runs(inst)[-max(1, int(n)):]))


def get(run_id, inst=None):
    for r in reversed(all_runs(inst)):
        if r.get("id") == run_id or (len(run_id) >= 6 and str(r.get("id", "")).startswith(run_id)):
            return r
    return None


def read_object(sha, inst=None):
    if not sha:
        return None
    try:
        with open(os.path.join(jdir(inst), "objects", sha), "rb") as f:
            return f.read()
    except OSError:
        return None


def _current(inst, rel):
    try:
        return _hash_file(os.path.join(inst.server_dir, rel))[0]
    except OSError:
        return None


def undo(run_id, inst=None, thread="undo", asker=""):
    """Puts the files a run changed back as they were before it. Returns what was done, in plain words."""
    inst = inst or config.instance()
    run = get(str(run_id), inst)
    if not run:
        return f"No change with the id {run_id}."
    with _lock:
        token = begin(thread, asker or "undo of " + run["id"], inst)
        done, skipped, failed = [], [], []
        for f in run.get("files") or []:
            rel = f["path"]
            if os.path.isabs(rel) or ".." in rel.replace("\\", "/").split("/"):
                failed.append(rel)
                continue
            target = os.path.join(inst.server_dir, rel)
            if not _inside(inst.server_dir, target):
                failed.append(rel)                      # a link out of the server folder: never follow it
                continue
            now = _current(inst, rel)
            if now != f.get("after"):
                skipped.append(rel)
                continue
            try:
                if f.get("before") is None:
                    trash = os.path.join(inst.server_dir, ".steward_trash", time.strftime("%Y%m%d-%H%M%S"), rel)
                    os.makedirs(os.path.dirname(trash), exist_ok=True)
                    shutil.move(target, trash)
                else:
                    data = read_object(f["before"], inst)
                    if data is None:
                        failed.append(rel)
                        continue
                    os.makedirs(os.path.dirname(target), exist_ok=True)
                    data = _unhide(data, target)
                    tmp = target + ".steward.tmp"
                    with open(tmp, "wb") as out:
                        out.write(data)
                    fsutil.replace(tmp, target)
                done.append(rel)
            except OSError:
                failed.append(rel)
        finish(token, inst)
    parts = []
    if done:
        parts.append(f"Put back {len(done)} file{'s' if len(done) != 1 else ''}: " + ", ".join(done) + ".")
    if skipped:
        parts.append("Left alone because they changed again since: " + ", ".join(skipped) + ".")
    if failed:
        parts.append("Couldn't put back: " + ", ".join(failed) + ".")
    if done:
        parts.append("Some changes only take effect after a reload or a restart.")
    return " ".join(parts) or "Nothing to undo."


def text_diff(f, inst=None, max_lines=80):
    def lines(sha):
        data = read_object(sha, inst)
        return [] if data is None else data.decode("utf-8", errors="replace").splitlines()
    out = list(difflib.unified_diff(lines(f.get("before")), lines(f.get("after")), "before/" + f["path"],
                                    "after/" + f["path"], lineterm="", n=2))
    if len(out) > max_lines:
        out = out[:max_lines] + [f"... ({len(out) - max_lines} more lines)"]
    return "\n".join(out)


def describe(run):
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(run.get("ts", 0)))
    who = f", asked by {run['asker']}" if run.get("asker") else ""
    files = run.get("files") or []
    head = f"{run.get('id')}  {when}  [{run.get('thread') or '?'}{who}]  {len(files)} file{'s' if len(files) != 1 else ''}"
    return head + "".join(f"\n    {f['change']}: {f['path']}" for f in files[:12]) + \
        (f"\n    ... and {len(files) - 12} more" if len(files) > 12 else "")


def main(a):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    a = list(a)
    cmd = a[0] if a else "list"
    if cmd == "list":
        n = int(a[1]) if len(a) > 1 and a[1].isdigit() else 20
        runs = list_runs(n)
        print("\n".join(describe(r) for r in runs) if runs else "No changes recorded yet.")
        return 0
    if cmd == "show" and len(a) > 1:
        run = get(a[1])
        if not run:
            print(f"No change with the id {a[1]}.")
            return 1
        print(describe(run))
        for f in run.get("files") or []:
            if len(a) > 2 and not fnmatch.fnmatch(f["path"], a[2]) and a[2] not in f["path"]:
                continue
            d = text_diff(f)
            if d:
                print("\n" + d)
        return 0
    if cmd == "undo" and len(a) > 1:
        from steward import runctx
        print(undo(a[1], asker=runctx.current().asker))
        return 0
    if cmd == "prune":
        r = prune()
        print(f"Dropped {r['runs']} old run(s) and {r['objects']} stored file(s); "
              f"{r['bytes'] / 2 ** 20:.1f} MB kept.")
        return 0
    print(__doc__)
    return 2
