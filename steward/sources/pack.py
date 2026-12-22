"""Packs a decompiled mod's loose files into two big text files plus a table of contents, and removes the loose
files. Searching hundreds of thousands of small files takes minutes and fills memory with file information; the
same text in a few hundred files searches in seconds.

Per mod folder (under Steward's sources folder for this server; the code never leaves this computer):
    code.txt    every .java file (Vineflower's, and CFR's Name.cfr.java where Vineflower failed), and the jar's
                top-level .json files (mixin configs)
    data.txt    the jar's data and asset text files (recipes, loot tables, worldgen, configs, the English lang
                file), which the decompiler put under _files
    index.tsv   kind, first line, line count, byte offset, path: which original file is where
Each file in a pack starts with a header line "==> path". Paths use "/" on every OS.
"""
import os
import shutil

from steward import fsutil

TEXT = (".json", ".toml", ".snbt", ".mcmeta", ".txt", ".md", ".cfg", ".properties", ".java")
KEEP = {".done", "code.txt", "data.txt", "index.tsv", "tri_files.tsv", "tri_keys.bin", "tri_offs.bin",
        "tri_post.bin", "tri_meta.json"}


def is_packed(dest):
    return os.path.exists(os.path.join(dest, "index.tsv"))


def is_text(path):
    try:
        if os.path.getsize(path) > 4_000_000:
            return False
        with open(path, "rb") as f:
            return b"\0" not in f.read(8192)
    except OSError:
        return False


def _slash(rel):
    return rel.replace(os.sep, "/")


def gather(dest):
    """(code paths, data paths), relative to dest with "/", sorted. Code: the .java files and the jar's own
    top-level .json files (mixin configs). Data: every text file of the jar, from _files and from the decompiler's
    copies (guide pages in .md, scripts and so on), but not a second copy of one already under _files, not the
    jar manifest, not other languages than English, and nothing binary."""
    code, data = [], []
    under_files = set()
    for root, _, files in os.walk(os.path.join(dest, "_files")):
        for f in files:
            under_files.add(_slash(os.path.relpath(os.path.join(root, f), os.path.join(dest, "_files"))).lower())
    for root, _, files in os.walk(dest):
        rel_root = os.path.relpath(root, dest)
        top = rel_root.split(os.sep)[0]
        for f in files:
            rel = f if rel_root == "." else _slash(os.path.join(rel_root, f))
            low = rel.lower()
            if rel_root == "." and (f in KEEP or f.startswith(".") or f.endswith(".tmp")):
                continue
            if f.endswith(".java") or (rel_root == "." and f.endswith(".json")):
                code.append(rel)
                continue
            if top == "META-INF" or ("/lang/" in low and not low.endswith("/en_us.json")):
                continue
            if top != "_files" and low in under_files:
                continue
            if is_text(os.path.join(dest, rel)):
                data.append(rel)
    return sorted(code), sorted(data)


def _body(dest, rel):
    with open(os.path.join(dest, rel), "rb") as f:
        raw = f.read().decode("utf-8", errors="replace")
    raw = raw.replace("\r\n", "\n")
    if raw and not raw.endswith("\n"):
        raw += "\n"
    return raw


def pack(dest, log=print):
    """Packs one mod folder. Returns True when packed and the loose files are gone."""
    mid = os.path.basename(dest.rstrip("/\\"))
    code, data = gather(dest)
    rows = []
    for kind, files in (("code", code), ("data", data)):
        line, offset = 1, 0
        with open(os.path.join(dest, kind + ".txt.tmp"), "wb") as f:
            for rel in files:
                raw = _body(dest, rel)
                head = ("==> " + rel + "\n").encode("utf-8")
                body = raw.encode("utf-8")
                f.write(head)
                f.write(body)
                n = raw.count("\n")
                rows.append((kind, line + 1, n, offset + len(head), rel))
                line += 1 + n
                offset += len(head) + len(body)
    # every file must read back the same from its pack before anything is deleted
    ok = True
    for kind in ("code", "data"):
        with open(os.path.join(dest, kind + ".txt.tmp"), "rb") as f:
            for k, first, n, off, rel in rows:
                if k != kind:
                    continue
                f.seek(off)
                got = b"".join(f.readline() for _ in range(n)).decode("utf-8")
                if got != _body(dest, rel):
                    log(f"{mid}: pack check failed on {rel}; left unpacked")
                    ok = False
                    break
        if not ok:
            break
    if not ok:
        for t in ("code", "data"):
            try:
                os.remove(os.path.join(dest, t + ".txt.tmp"))
            except OSError:
                pass
        return False
    for kind in ("code", "data"):
        fsutil.replace(os.path.join(dest, kind + ".txt.tmp"), os.path.join(dest, kind + ".txt"))
    with open(os.path.join(dest, "index.tsv.tmp"), "w", encoding="utf-8", newline="\n") as f:
        for row in rows:
            f.write("\t".join(str(x) for x in row) + "\n")
    fsutil.replace(os.path.join(dest, "index.tsv.tmp"), os.path.join(dest, "index.tsv"))
    for name in os.listdir(dest):                      # the loose files go
        if name in KEEP:
            continue
        p = os.path.join(dest, name)
        if os.path.isdir(p):
            shutil.rmtree(p, ignore_errors=True)
        else:
            try:
                os.remove(p)
            except OSError:
                pass
    log(f"{mid}: packed {len(code)} code and {len(data)} data files")
    return True
