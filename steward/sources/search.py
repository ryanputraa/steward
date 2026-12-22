"""Search the mods' real code and data: every content mod is decompiled ahead of time (steward decompile), with its
data files (loot tables, worldgen, recipes, configs) alongside.

    steward source search REGEX [--mod NAME] [--n 40]   matching lines, with file and line number
    steward source files NAME [WORD]                    a mod's files, filtered by WORD
    steward source show FILE[:LINE] [--around N]        a file from 10 lines above LINE to 70 below
    steward source mods                                 which mods are decompiled

Good for exact numbers and hidden mechanics the guides don't give: ranges, durations, chances, modifier lists,
what a config option really does. Where the main decompiler failed on part of a class (a comment says
"$VF: Couldn't be decompiled"), a second decompile sits next to it as Name.cfr.java: read that one instead.
Search for the item or block's id or class name first, e.g. search "class .*SourceJar" --mod ars_nouveau, then
show the file. Paths are printed as modid/com/.../Thing.java or modid/_files/data/...; give them to show as
printed.

The decompiled code stays on this computer, in Steward's sources folder for this server. Each mod is packed into
code.txt and data.txt with an index.tsv saying where each original file starts, and has a trigram index: a search
looks up which files contain every 3 letter sequence the pattern needs and reads only those, so searching
hundreds of mods takes well under a second. Results put definitions and registrations (class X, register(...))
and matches in a file's own name first.
"""
import bisect
import os
import re
import shutil
import subprocess

from steward import config
from steward.sources import index as tri

PER_FILE = 5          # matching lines shown per original file


class Problem(Exception):
    pass


def src_dir(inst=None):
    return (inst or config.instance()).sources_dir


def mod_dirs(inst=None):
    root = src_dir(inst)
    try:
        return sorted(d for d in os.listdir(root) if os.path.isdir(os.path.join(root, d)) and not d.startswith((".", "_")))
    except OSError:
        return []


def mod_dir(name, inst=None):
    n = name.lower()
    dirs = mod_dirs(inst)
    if n in dirs:
        return n
    hits = [d for d in dirs if n.replace(" ", "_") in d or n.replace(" ", "") in d]
    return sorted(hits, key=len)[0] if hits else None


_index = {}


def index(mid, inst=None):
    """{kind: (sorted first lines, rows)} for a packed mod, or None if it's still loose files.
    rows are (first line, line count, byte offset, path relative to the mod)."""
    key = (src_dir(inst), mid)
    if key in _index:
        return _index[key]
    p = os.path.join(src_dir(inst), mid, "index.tsv")
    if not os.path.exists(p):
        return None
    out = {"code": ([], []), "data": ([], [])}
    with open(p, encoding="utf-8") as f:
        for line in f:
            kind, first, n, off, rel = line.rstrip("\n").split("\t", 4)
            starts, rows = out[kind]
            starts.append(int(first))
            rows.append((int(first), int(n), int(off), rel))
    _index[key] = out
    return out


def where_in_pack(mid, kind, lineno, inst=None):
    """(path relative to the mod, line in that file) for a line of a pack, or None for a header line."""
    starts, rows = index(mid, inst)[kind]
    i = bisect.bisect_right(starts, lineno) - 1
    if i < 0:
        return None
    first, n, _, rel = rows[i]
    if lineno < first or lineno >= first + n:
        return None
    return rel, lineno - first + 1


def opts(a, *names):
    out, rest, i = {}, [], 0
    while i < len(a):
        if a[i].startswith("--") and a[i][2:] in names and i + 1 < len(a):
            out[a[i][2:]] = a[i + 1]
            i += 2
        else:
            rest.append(a[i])
            i += 1
    return out, rest


# ---------- what a regex needs ----------
def required(pattern):
    """What any match of the regex must contain, as a tree: ("and", [...]) / ("or", [...]) / a lowercase literal
    string / None (no requirement). Only files holding the right 3 letter sequences can match."""
    try:
        import re._parser as sp
    except ImportError:                       # Python before 3.11
        import sre_parse as sp
    C = getattr(sp, "_constants", None) or sp
    try:
        tree = sp.parse(pattern, re.IGNORECASE)
    except Exception:
        return None

    def seq(items):
        out, run = [], []

        def flush():
            if run:
                out.append("".join(run))
                run.clear()
        for op, av in items:
            if op is C.LITERAL and av < 128:      # the index lowercases plain ASCII only
                run.append(chr(av).lower())
            elif op is C.AT:
                continue                          # \b, ^, $: take no characters
            elif op is C.SUBPATTERN:
                r = seq(list(av[-1]))
                if isinstance(r, str):
                    run.append(r)
                    continue
                flush()
                if r is not None:
                    out.append(r)
            elif op is C.BRANCH:
                flush()
                alts = [seq(list(b)) for b in av[1]]
                out.append(None if any(x is None for x in alts) else ("or", alts))
            elif op in (C.MAX_REPEAT, C.MIN_REPEAT):
                lo, _, sub = av
                flush()
                if lo >= 1:
                    r = seq(list(sub))
                    if r is not None:
                        out.append(r)
            else:
                flush()                           # a class, a dot, a backreference: no fixed letters
        flush()
        out = [x for x in out if x is not None and (not isinstance(x, str) or len(x) >= 3)]
        if not out:
            return None
        if len(out) == 1:
            return out[0]
        return ("and", out)
    return seq(list(tree))


def literals(req):
    if req is None:
        return []
    if isinstance(req, str):
        return [req]
    return [x for p in req[1] for x in literals(p)]


_tri = {}


def tri_index(mid, inst=None):
    """The mod's trigram index (index.Index), or None if it isn't indexed yet."""
    dest = os.path.join(src_dir(inst), mid)
    key = dest
    try:
        stamp = os.path.getmtime(os.path.join(dest, "tri_files.tsv"))
    except OSError:
        return None
    hit = _tri.get(key)
    if hit and hit[0] == stamp:
        return hit[1]
    try:
        ix = tri.Index(dest)
    except (OSError, ValueError):
        return None
    _tri[key] = (stamp, ix)
    return ix


def candidates(ix, req, f):
    """File numbers in the mod that can match, or None for every file."""
    def ev(node):
        if node is None:
            return None
        if isinstance(node, str):
            return ix.files_with(node, f)
        op, parts = node
        res = [ev(p) for p in parts]
        if op == "and":
            known = [r for r in res if r is not None]
            if not known:
                return None
            out = known[0]
            for r in known[1:]:
                out = out & r
            return out
        if any(r is None for r in res):
            return None
        return set().union(*res)
    return ev(req)


DEFINES = re.compile(r"\b(class|interface|enum|record)\s+\w|\bregister\w*\s*\(|\b(public|protected|private|static)\b[^=;(]*\(")


def rank(line, path, lits):
    """Higher first: where something is defined or registered beats where it's used; a match in the file's own
    name beats one in passing; code beats data."""
    s = 0
    low = line.lower()
    if DEFINES.search(line) and any(x in low for x in lits):
        s += 3
    if any(x in path.lower() for x in lits):
        s += 2
    if path.endswith(".java"):
        s += 1
    return s


def search_packed(mid, rx, req, hits, inst=None):
    """Matching lines of an indexed mod, read from only the files the index allows."""
    ix = tri_index(mid, inst)
    dest = os.path.join(src_dir(inst), mid)
    with open(ix.post_path, "rb") as pf:
        cand = candidates(ix, req, pf)
    ids = range(len(ix.files)) if cand is None else sorted(cand)
    handles = {}
    try:
        for fid in ids:
            kind, off, length, first, rel = ix.files[fid]
            f = handles.get(kind) or handles.setdefault(kind, open(os.path.join(dest, kind + ".txt"), "rb"))
            f.seek(off)
            text = f.read(length).decode("utf-8", errors="replace")
            found = 0
            for n, line in enumerate(text.split("\n"), 1):
                if rx.search(line):
                    hits.append((f"{mid}/{rel}", n, line.rstrip("\r")[:220]))
                    found += 1
                    if found >= 50:
                        break
    finally:
        for f in handles.values():
            f.close()


def search_plain(mid, rx, hits, inst=None):
    """A mod that isn't indexed yet: its packs (or loose files) read line by line."""
    dest = os.path.join(src_dir(inst), mid)
    if index(mid, inst):
        for kind in ("code", "data"):
            p = os.path.join(dest, kind + ".txt")
            if not os.path.exists(p):
                continue
            with open(p, encoding="utf-8", errors="replace", newline="\n") as f:
                for lineno, line in enumerate(f, 1):
                    if rx.search(line):
                        w = where_in_pack(mid, kind, lineno, inst)
                        if w:
                            hits.append((f"{mid}/{w[0]}", w[1], line.rstrip("\r\n")[:220]))
        return
    for root, _, files in os.walk(dest):
        for name in files:
            if name.startswith(".") or name.startswith("tri_"):
                continue
            p = os.path.join(root, name)
            rel = os.path.relpath(p, dest).replace(os.sep, "/")
            try:
                with open(p, encoding="utf-8", errors="replace") as f:
                    for lineno, line in enumerate(f, 1):
                        if rx.search(line):
                            hits.append((f"{mid}/{rel}", lineno, line.rstrip("\r\n")[:220]))
            except OSError:
                continue


def search_with_rg(mods, pattern, hits, inst=None):
    """A pattern Python's re can't read: ripgrep reads it, when it is installed."""
    rg = shutil.which("rg")
    if not rg:
        raise Problem("That pattern isn't a regular expression Python can read; simplify it.")
    root = src_dir(inst)
    r = subprocess.run([rg, "-n", "-i", "--max-columns", "220", "--no-ignore", "-g", "code.txt", "-g", "data.txt",
                        "-e", pattern] + [os.path.join(root, m) for m in mods],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    for line in r.stdout.splitlines():
        m = re.match(r"^(.*?):(\d+):(.*)$", line)
        if not m:
            continue
        path, lineno, text = m.group(1), int(m.group(2)), m.group(3)
        parts = os.path.relpath(path, root).split(os.sep)
        if len(parts) == 2 and parts[1] in ("code.txt", "data.txt") and index(parts[0], inst):
            w = where_in_pack(parts[0], parts[1][:4], lineno, inst)
            if w:
                hits.append((f"{parts[0]}/{w[0]}", w[1], text))


def search(pattern, mod=None, n=40, inst=None):
    """Lines matching the pattern, as printed text (also used by other Steward code)."""
    if mod:
        d = mod_dir(mod, inst)
        if not d:
            raise Problem(f"{mod} isn't decompiled (yet). See: steward source mods")
        mods = [d]
    else:
        mods = mod_dirs(inst)
    if not mods:
        raise Problem("No mods are decompiled yet. `steward decompile run --background` decompiles them "
                      "(it takes a while, at low priority).")
    try:
        rx = re.compile(pattern, re.IGNORECASE)
    except re.error:
        rx = None
    hits = []
    req = required(pattern) if rx else None
    if rx is None:
        search_with_rg(mods, pattern, hits, inst)
    else:
        for mid in mods:
            if tri_index(mid, inst):
                search_packed(mid, rx, req, hits, inst)
            else:
                search_plain(mid, rx, hits, inst)
    lits = literals(req)
    hits.sort(key=lambda h: -rank(h[2], h[0], lits))
    out, per_file, more = [], {}, 0
    for shown, lineno, text in hits:
        per_file[shown] = per_file.get(shown, 0) + 1
        if per_file[shown] > PER_FILE:
            continue
        if len(out) >= n:
            more += 1
            continue
        out.append(f"{shown}:{lineno}:{text}")
    if not out:
        return "No matches." + (" (Is the mod decompiled? steward source mods)" if mod else "")
    return "\n".join(out) + (f"\n... {more} more lines; narrow it with --mod or a longer pattern." if more else "")


def cmd_search(a, inst=None):
    o, rest = opts(a, "mod", "n")
    pattern = " ".join(rest)
    if not pattern:
        raise Problem("search what? e.g. steward source search \"class .*Furnace\" --mod mekanism")
    try:
        n = int(o.get("n", 40))
    except ValueError:
        raise Problem("--n must be a number")
    print(search(pattern, o.get("mod"), n, inst))


def cmd_files(a, inst=None):
    d = mod_dir(a[0], inst)
    if not d:
        raise Problem(f"{a[0]} isn't decompiled (yet).")
    word = " ".join(a[1:]).lower()
    idx = index(d, inst)
    if idx:
        paths = [f"{d}/{rel}" for kind in ("code", "data") for _, _, _, rel in idx[kind][1]]
    else:
        paths = []
        base = os.path.join(src_dir(inst), d)
        for root, _, files in os.walk(base):
            for f in files:
                paths.append(d + "/" + os.path.relpath(os.path.join(root, f), base).replace(os.sep, "/"))
    out = sorted(p for p in paths if not word or word in p.lower())
    print("\n".join(out[:200]) + (f"\n... {len(out) - 200} more" if len(out) > 200 else ""))


def read_file(path, inst=None):
    """Lines of one original file, from its pack or from disk."""
    root = src_dir(inst)
    norm = path.replace("\\", "/")
    if os.path.isabs(path):
        norm = os.path.relpath(path, root).replace(os.sep, "/")
    norm = norm.strip("/")
    parts = norm.split("/", 1)
    if ".." in norm.split("/"):
        raise FileNotFoundError(f"{path} isn't a decompiled file")
    if len(parts) == 2 and index(parts[0], inst):
        mid, rel = parts
        for kind in ("code", "data"):
            for first, n, off, r in index(mid, inst)[kind][1]:
                if r.lower() == rel.lower():
                    with open(os.path.join(root, mid, kind + ".txt"), "rb") as f:
                        f.seek(off)
                        return [f.readline().decode("utf-8", errors="replace").rstrip("\r\n") for _ in range(n)]
        raise FileNotFoundError(f"{path} isn't in {mid}'s files (steward source files {mid} WORD lists them)")
    p = os.path.join(root, *norm.split("/"))
    with open(p, encoding="utf-8", errors="replace") as f:
        return f.read().splitlines()


def cmd_show(a, inst=None):
    o, rest = opts(a, "around")
    path = rest[0]
    m = re.match(r"(.+?):(\d+)(?::.*)?$", path)
    line = int(rest[1]) if len(rest) > 1 and rest[1].isdigit() else int(m.group(2)) if m else 1
    path = m.group(1) if m else path
    try:
        text = read_file(path, inst)
    except OSError as e:
        raise Problem(str(e))
    if "around" in o:
        lo, hi = max(0, line - int(o["around"])), min(len(text), line + int(o["around"]))
    else:      # what matters is usually below the line a search found: a little above it, plenty after
        lo, hi = max(0, line - 10), min(len(text), line + 70)
    for i in range(lo, hi):
        print(f"{i + 1:5} {text[i]}")


def cmd_mods(inst=None):
    root = src_dir(inst)
    done = [d for d in mod_dirs(inst) if os.path.exists(os.path.join(root, d, ".done"))]
    if not done:
        print("No mods are decompiled yet. `steward decompile run --background` starts it; `steward decompile "
              "status` shows how far it got.")
        return
    print(f"{len(done)} mods decompiled: " + ", ".join(done))


def main(a):
    try:
        if a[:1] == ["search"] and len(a) > 1:
            cmd_search(a[1:])
        elif a[:1] == ["files"] and len(a) > 1:
            cmd_files(a[1:])
        elif a[:1] == ["show"] and len(a) > 1:
            cmd_show(a[1:])
        elif a[:1] == ["mods"]:
            cmd_mods()
        else:
            print(__doc__)
            return 1
    except Problem as e:
        print(e)
        return 1
    return 0
