"""Minecraft's binary NBT (player files, level.dat, region files) and text SNBT, read into Python values.

    read_file(path, keep=None)            a .dat file (gzip, zlib or plain)
    read_chunk(region_path, index)        one chunk from a region file (index = (z % 32) * 32 + x % 32)
    region_header(region_path)            [(offset, sectors, timestamp)] for its 1024 chunks
    chunk_bytes(f, offset)                the raw, uncompressed NBT of the chunk at that offset of an open region file
    parse(data, keep=None)                raw NBT bytes
    snbt(text)                            SNBT text: what /data get prints, FTB's .snbt files

keep picks what to read from the root compound; everything else is skipped without being decoded, which is what
makes scanning a whole world affordable. It is a set of keys, or a dict {key: keep for that compound (a set, a
dict, or None for all of it)}, so {"Level": {"TileEntities"}} reads only the block entities of a pre-1.18 chunk.

Long arrays come back as array('q'), int arrays as array('i'), byte arrays as bytes, lists as Python lists.
"""
import gzip
import json
import re
import struct
import zlib
from array import array

_unpack_from = struct.unpack_from
_FIXED = (0, 1, 2, 4, 8, 4, 8)


class Reader:
    __slots__ = ("b", "i")

    def __init__(self, data):
        self.b, self.i = data, 0

    def string(self):
        n = _unpack_from(">H", self.b, self.i)[0]
        self.i += 2
        s = bytes(self.b[self.i:self.i + n]).decode("utf-8", errors="replace")
        self.i += n
        return s

    def payload(self, t):
        b, i = self.b, self.i
        if t == 1:
            self.i += 1
            return _unpack_from(">b", b, i)[0]
        if t == 2:
            self.i += 2
            return _unpack_from(">h", b, i)[0]
        if t == 3:
            self.i += 4
            return _unpack_from(">i", b, i)[0]
        if t == 4:
            self.i += 8
            return _unpack_from(">q", b, i)[0]
        if t == 5:
            self.i += 4
            return _unpack_from(">f", b, i)[0]
        if t == 6:
            self.i += 8
            return _unpack_from(">d", b, i)[0]
        if t == 7:
            n = _unpack_from(">i", b, i)[0]
            self.i += 4 + n
            return bytes(b[i + 4:i + 4 + n])
        if t == 8:
            return self.string()
        if t == 9:
            et, n = _unpack_from(">bi", b, i)
            self.i += 5
            return [self.payload(et) for _ in range(n)]
        if t == 10:
            return self.compound(None)
        if t == 11:
            n = _unpack_from(">i", b, i)[0]
            a = array("i", bytes(b[i + 4:i + 4 + 4 * n]))
            a.byteswap()
            self.i += 4 + 4 * n
            return a
        if t == 12:
            n = _unpack_from(">i", b, i)[0]
            a = array("q", bytes(b[i + 4:i + 4 + 8 * n]))
            a.byteswap()
            self.i += 4 + 8 * n
            return a
        raise ValueError(f"bad NBT tag {t} at {i}")

    def compound(self, keep):
        """A compound's entries; with keep, only those keys (the rest skipped)."""
        out = {}
        b = self.b
        while True:
            tt = b[self.i]
            self.i += 1
            if tt == 0:
                return out
            k = self.string()
            if keep is None:
                out[k] = self.payload(tt)
            elif k in keep:
                sub = keep.get(k) if isinstance(keep, dict) else None
                out[k] = self.compound(sub) if (tt == 10 and sub is not None) else self.payload(tt)
            else:
                self.skip(tt)

    def skip(self, t):
        b, i = self.b, self.i
        if 1 <= t <= 6:
            self.i += _FIXED[t]
        elif t == 7:
            self.i += 4 + _unpack_from(">i", b, i)[0]
        elif t == 8:
            self.i += 2 + _unpack_from(">H", b, i)[0]
        elif t == 11:
            self.i += 4 + 4 * _unpack_from(">i", b, i)[0]
        elif t == 12:
            self.i += 4 + 8 * _unpack_from(">i", b, i)[0]
        elif t == 9:
            et, n = _unpack_from(">bi", b, i)
            self.i += 5
            if et == 0 or 1 <= et <= 6:
                self.i += (_FIXED[et] if et else 0) * n
            else:
                for _ in range(n):
                    self.skip(et)
        elif t == 10:
            while True:
                tt = b[self.i]
                self.i += 1
                if tt == 0:
                    return
                self.i += 2 + _unpack_from(">H", b, self.i)[0]
                self.skip(tt)
        else:
            raise ValueError(f"bad NBT tag {t} at {i}")


def parse(data, keep=None):
    r = Reader(memoryview(data))
    t = r.b[0]
    r.i = 1
    r.string()                      # root name
    if t != 10:
        return r.payload(t)
    return r.compound(keep)


def decompress(raw):
    if raw[:2] == b"\x1f\x8b":
        return gzip.decompress(raw)
    if raw[:1] == b"\x78":
        try:
            return zlib.decompress(raw)
        except zlib.error:
            pass
    return raw


def read_file(path, keep=None):
    with open(path, "rb") as f:
        return parse(decompress(f.read()), keep)


def region_header(path):
    with open(path, "rb") as f:
        head = f.read(8192)
    if len(head) < 8192:
        return []
    locs = struct.unpack(">1024I", head[:4096])
    stamps = struct.unpack(">1024I", head[4096:])
    return [((l >> 8) * 4096, l & 0xFF, s) for l, s in zip(locs, stamps)]


def chunk_bytes(f, offset):
    f.seek(offset)
    n, comp = struct.unpack(">IB", f.read(5))
    if comp & 0x80:
        raise ValueError("chunk stored in an external .mcc file")
    data = f.read(n - 1)
    if comp == 2:
        return zlib.decompress(data)
    if comp == 1:
        return gzip.decompress(data)
    if comp == 3:
        return data
    raise ValueError(f"chunk compression {comp} isn't supported")


def read_chunk(path, index, keep=None):
    head = region_header(path)
    if not head:
        return None
    off, sectors, _ = head[index]
    if not off:
        return None
    with open(path, "rb") as f:
        return parse(chunk_bytes(f, off), keep)


# ---------- SNBT (text) ----------
_TOK = re.compile(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|[{}\[\]:;,]|[^\s{}\[\]:;,"\']+')
_NUM = re.compile(r"(-?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)([bBsSlLfFdD]?)")


def _unquote(t):
    if t.startswith('"'):
        try:
            return json.loads(t)
        except ValueError:
            return t[1:-1]
    body, out, i = t[1:-1], [], 0
    while i < len(body):
        if body[i] == "\\" and i + 1 < len(body):
            out.append(body[i + 1])
            i += 2
        else:
            out.append(body[i])
            i += 1
    return "".join(out)


def _bare(t):
    m = _NUM.fullmatch(t)
    if m:
        n, suffix = m.groups()
        if "." in n or "e" in n.lower() or suffix in "fFdD" and suffix:
            return float(n)
        return int(n)
    return {"true": True, "false": False}.get(t, t)


def snbt(text):
    """SNBT text to Python: compounds to dicts, lists and typed arrays to lists, numbers to int/float (suffixes
    dropped), true/false to bools. Commas are optional, so FTB's newline-separated files read too."""
    toks = _TOK.findall(text)
    pos = 0

    def value():
        nonlocal pos
        t = toks[pos]
        pos += 1
        if t == "{":
            d = {}
            while toks[pos] != "}":
                if toks[pos] == ",":
                    pos += 1
                    continue
                k = toks[pos]
                k = _unquote(k) if k[0] in "\"'" else k
                pos += 1
                if toks[pos] == ":":
                    pos += 1
                d[k] = value()
            pos += 1
            return d
        if t == "[":
            arr = []
            if pos + 1 < len(toks) and toks[pos] in ("B", "I", "L") and toks[pos + 1] == ";":
                pos += 2
            while toks[pos] != "]":
                if toks[pos] == ",":
                    pos += 1
                    continue
                arr.append(value())
            pos += 1
            return arr
        if t[0] in "\"'":
            return _unquote(t)
        return _bare(t)

    return value()
