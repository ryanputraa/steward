"""A trigram index for each packed mod, so a search reads only the files that can match.

How it works (the way Google Code Search did it): for every file in a mod, the set of 3 byte sequences in its
lowercased text is recorded. A search for "buoyan" can only match files that contain "buo", "uoy", "oya" and
"yan"; the index says which files those are without reading any text, and only those are read and matched line by
line. Searches match one line at a time, so trigrams are taken from each line (nothing spans a line break).

Per mod, next to code.txt and data.txt (pure standard library, little-endian binary files):
    tri_keys.bin    every trigram in the mod, sorted, as unsigned 32-bit numbers (3 bytes packed into one)
    tri_offs.bin    where each trigram's list of files starts in tri_post.bin (unsigned 32-bit, one more than keys)
    tri_post.bin    the file numbers, trigram after trigram (unsigned 16-bit, or 32-bit past 65,535 files)
    tri_meta.json   the formats and counts above
    tri_files.tsv   file number -> kind (code/data), byte offset and length in the pack, first line, path
"""
import json
import os
import sys
from array import array
from steward import fsutil

LITTLE = sys.byteorder == "little"


def fresh(dest):
    """The mod's index is there and newer than its packs."""
    try:
        t = os.path.getmtime(os.path.join(dest, "tri_files.tsv"))
    except OSError:
        return False
    if not os.path.exists(os.path.join(dest, "tri_meta.json")):
        return False
    return all(os.path.getmtime(os.path.join(dest, k + ".txt")) <= t for k in ("code", "data")
               if os.path.exists(os.path.join(dest, k + ".txt")))


def rows_of(dest):
    """[kind, body offset, body length, first line, path] for every file in the mod's packs, in index.tsv order."""
    out = []
    by_kind = {"code": [], "data": []}
    with open(os.path.join(dest, "index.tsv"), encoding="utf-8") as f:
        for line in f:
            kind, first, n, off, rel = line.rstrip("\n").split("\t", 4)
            by_kind[kind].append([kind, int(off), 0, int(first), rel])
    for kind, rows in by_kind.items():
        size = os.path.getsize(os.path.join(dest, kind + ".txt")) if rows else 0
        for i, r in enumerate(rows):
            if i + 1 < len(rows):
                nxt = rows[i + 1]
                end = nxt[1] - len(("==> " + nxt[4] + "\n").encode("utf-8"))
            else:
                end = size
            r[2] = end - r[1]
        out += rows
    return out


def trigrams(text):
    """The set of trigrams (as ints) in lowercased bytes, taken line by line."""
    lines = set(text.lower().split(b"\n"))
    grams = set()
    for line in lines:
        n = len(line)
        if n >= 3:
            grams.update([line[i:i + 3] for i in range(n - 2)])
    return [int.from_bytes(g, "big") for g in grams]


def _write(arr, path):
    if not LITTLE:
        arr = array(arr.typecode, arr)
        arr.byteswap()
    with open(path, "wb") as f:
        arr.tofile(f)


def build(dest):
    """Builds the index for one packed mod folder. Returns (files, index bytes)."""
    rows = rows_of(dest)
    postings = {}                           # trigram -> array of file numbers (in order, as files are read)
    post_code = "H" if len(rows) <= 0xFFFF else "I"
    handles = {k: open(os.path.join(dest, k + ".txt"), "rb") for k in ("code", "data")
               if os.path.exists(os.path.join(dest, k + ".txt"))}
    try:
        for fid, (kind, off, length, first, rel) in enumerate(rows):
            f = handles[kind]
            f.seek(off)
            for g in trigrams(f.read(length)):
                p = postings.get(g)
                if p is None:
                    postings[g] = p = array(post_code)
                p.append(fid)
    finally:
        for f in handles.values():
            f.close()
    keys = array("I", sorted(postings))
    offs = array("I", [0])
    post = array(post_code)
    for k in keys:
        post.extend(postings[k])
        offs.append(len(post))
    del postings
    tmp = {n: os.path.join(dest, n + ".tmp") for n in ("tri_keys.bin", "tri_offs.bin", "tri_post.bin",
                                                       "tri_meta.json", "tri_files.tsv")}
    _write(keys, tmp["tri_keys.bin"])
    _write(offs, tmp["tri_offs.bin"])
    _write(post, tmp["tri_post.bin"])
    with open(tmp["tri_meta.json"], "w", encoding="utf-8") as f:
        json.dump({"version": 1, "keys": len(keys), "post": len(post), "post_type": post_code,
                   "files": len(rows)}, f)
    with open(tmp["tri_files.tsv"], "w", encoding="utf-8", newline="\n") as f:
        for r in rows:
            f.write("\t".join(str(x) for x in r) + "\n")
    for n, p in tmp.items():               # tri_files.tsv last: its presence means the index is complete
        if n != "tri_files.tsv":
            fsutil.replace(p, os.path.join(dest, n))
    fsutil.replace(tmp["tri_files.tsv"], os.path.join(dest, "tri_files.tsv"))
    size = sum(os.path.getsize(os.path.join(dest, n)) for n in ("tri_keys.bin", "tri_offs.bin", "tri_post.bin"))
    return len(rows), size


class Index:
    """A built index, opened for searching: keys and offsets in memory, postings read on demand."""

    def __init__(self, dest):
        with open(os.path.join(dest, "tri_meta.json"), encoding="utf-8") as f:
            self.meta = json.load(f)
        self.keys = self._load(os.path.join(dest, "tri_keys.bin"), "I")
        self.offs = self._load(os.path.join(dest, "tri_offs.bin"), "I")
        self.post_type = self.meta.get("post_type", "I")
        self.post_path = os.path.join(dest, "tri_post.bin")
        self.width = array(self.post_type).itemsize
        self.files = []
        with open(os.path.join(dest, "tri_files.tsv"), encoding="utf-8") as f:
            for line in f:
                kind, off, length, first, rel = line.rstrip("\n").split("\t", 4)
                self.files.append((kind, int(off), int(length), int(first), rel))

    @staticmethod
    def _load(path, code):
        a = array(code)
        with open(path, "rb") as f:
            a.frombytes(f.read())
        if not LITTLE:
            a.byteswap()
        return a

    def postings(self, gram, f):
        """File numbers holding one trigram (an int), from an open tri_post.bin."""
        from bisect import bisect_left
        i = bisect_left(self.keys, gram)
        if i >= len(self.keys) or self.keys[i] != gram:
            return set()
        a, b = self.offs[i], self.offs[i + 1]
        f.seek(a * self.width)
        out = array(self.post_type)
        out.frombytes(f.read((b - a) * self.width))
        if not LITTLE:
            out.byteswap()
        return set(out)

    def files_with(self, s, f):
        """File numbers whose text holds every trigram of the (lowercase) string s."""
        b = s.encode("utf-8")
        grams = sorted({int.from_bytes(b[i:i + 3], "big") for i in range(len(b) - 2)})
        got = None
        for g in grams:
            these = self.postings(g, f)
            got = these if got is None else got & these
            if not got:
                return set()
        return got if got is not None else set(range(len(self.files)))
