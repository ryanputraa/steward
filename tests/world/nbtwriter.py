"""An NBT and region file writer for the tests, independent of steward.world.nbt, so reading is checked
against something else."""
import gzip
import json
import os
import struct
import zlib
from array import array


# ---------- a small NBT writer ----------
class Tag:
    def __init__(self, v):
        self.v = v


class Byte(Tag): pass
class Short(Tag): pass
class Long(Tag): pass
class Float(Tag): pass


class List(Tag):
    def __init__(self, items, kind=None):
        super().__init__(list(items))
        self.kind = kind


def _type(v):
    if isinstance(v, Byte) or isinstance(v, bool):
        return 1
    if isinstance(v, Short):
        return 2
    if isinstance(v, int):
        return 3
    if isinstance(v, Long):
        return 4
    if isinstance(v, Float):
        return 5
    if isinstance(v, float):
        return 6
    if isinstance(v, bytes):
        return 7
    if isinstance(v, str):
        return 8
    if isinstance(v, (List, list)):
        return 9
    if isinstance(v, dict):
        return 10
    if isinstance(v, array) and v.typecode == "i":
        return 11
    if isinstance(v, array) and v.typecode == "q":
        return 12
    raise TypeError(type(v))


def _str(s):
    b = s.encode("utf-8")
    return struct.pack(">H", len(b)) + b


def _payload(v):
    t = _type(v)
    raw = v.v if isinstance(v, Tag) and not isinstance(v, List) else v
    if t == 1:
        return struct.pack(">b", int(raw))
    if t == 2:
        return struct.pack(">h", raw)
    if t == 3:
        return struct.pack(">i", raw)
    if t == 4:
        return struct.pack(">q", raw)
    if t == 5:
        return struct.pack(">f", raw)
    if t == 6:
        return struct.pack(">d", raw)
    if t == 7:
        return struct.pack(">i", len(raw)) + raw
    if t == 8:
        return _str(raw)
    if t == 9:
        items = v.v if isinstance(v, List) else v
        kind = (v.kind if isinstance(v, List) else None) or (_type(items[0]) if items else 0)
        return struct.pack(">bi", kind, len(items)) + b"".join(_payload(i) for i in items)
    if t == 10:
        out = b""
        for k, x in raw.items():
            out += struct.pack(">b", _type(x)) + _str(k) + _payload(x)
        return out + b"\x00"
    if t in (11, 12):
        a = array(raw.typecode, raw)
        a.byteswap()
        return struct.pack(">i", len(raw)) + a.tobytes()
    raise TypeError(t)


def dumps(root, name=""):
    return struct.pack(">b", 10) + _str(name) + _payload(root)


def write_dat(path, root):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(gzip.compress(dumps(root)))


def write_region(path, chunks, timestamp=1000):
    """chunks: {(local x, local z): compound}. timestamp: an int, or {(lx, lz): int}."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    locs = [0] * 1024
    stamps = [0] * 1024
    body = b""
    sector = 2
    for (lx, lz), c in chunks.items():
        data = zlib.compress(dumps(c))
        blob = struct.pack(">IB", len(data) + 1, 2) + data
        blob += b"\0" * (-len(blob) % 4096)
        n = len(blob) // 4096
        idx = (lz % 32) * 32 + lx % 32
        locs[idx] = (sector << 8) | n
        stamps[idx] = timestamp[(lx, lz)] if isinstance(timestamp, dict) else timestamp
        body += blob
        sector += n
    with open(path, "wb") as f:
        f.write(struct.pack(">1024I", *locs) + struct.pack(">1024I", *stamps) + body)


def pack_states(indices, bits):
    """4096 palette indices into longs, 1.16+ layout (no value spans two longs)."""
    per = 64 // bits
    words = []
    for i in range(0, 4096, per):
        w = 0
        for k, v in enumerate(indices[i:i + per]):
            w |= v << (k * bits)
        if w >= 1 << 63:
            w -= 1 << 64
        words.append(w)
    return array("q", words)
