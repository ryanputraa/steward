"""The world, searchable: every machine, chest, spawner, sign and other block entity in every dimension, what
containers hold, blocks and ores around a spot, claimed land (FTB Chunks) and waystones (Waystones).

    steward world find WHAT [--near P] [--dim D] [--n N]
          nearest block entities matching WHAT (an English name like "blood infuser", or an id or part of one)
    steward world stored ITEM [--near P] [--dim D] [--n N]
          which containers (chests, drawers, barrels, machines, backpacks in them...) hold ITEM, and how many
    steward world around P [--radius R] [--dim D]
          everything with a block entity within R blocks (default 48) of P: what a base has, grouped
    steward world at X Y Z [--dim D]
          the block entity at a position, with its full contents
    steward world blocks BLOCK --near P [--radius R] [--n N] [--dim D]
          the nearest blocks of a kind (ores too), scanned from the saved world around P (radius up to 160)
    steward world bases          claimed land per player or team (FTB Chunks, when the pack has it)
    steward world waystones      every waystone: where, which dimension, who placed it (Waystones, when present)
    steward world dims           the dimensions the saved world has
    steward world index [--background]
          brings the index up to date (Steward's scheduler runs this every few minutes)
    steward world status         how fresh the index is

P is a player name (online or not), or coordinates "x,z" or "x,y,z" (then --dim, default the overworld).
Everything reads the saved world, which the server writes every few minutes, so a block placed in the last
minutes may be missing. The index lives in Steward's data folder for this server (world/world.db); building it
runs at the lowest priority and waits while the computer is short of memory, so the server always comes first.
"""
import json
import math
import os
import re
import sqlite3
import time
from collections import Counter, defaultdict

from steward import config
from steward.world import nbt


class Problem(Exception):
    """A message for whoever asked (bad input, nothing there); printed, exit code 1."""


def _inst(inst=None):
    return inst or config.instance()


def db_path(inst=None):
    return _inst(inst).data("world", "world.db")


# ---------- dimensions ----------
def dimensions(inst=None):
    """{dimension id: region folder} for every dimension the saved world has, in any layout: vanilla and modded
    (world/region, world/DIM-1, world/DIM1, world/dimensions/<ns>/<path>/region) and Paper's separate worlds
    (world_nether/DIM-1, world_the_end/DIM1)."""
    inst = _inst(inst)
    world = inst.world_dir
    level = os.path.basename(world)
    parent = os.path.dirname(world)
    out = {}
    for dim, cands in (("minecraft:overworld", [os.path.join(world, "region")]),
                       ("minecraft:the_nether", [os.path.join(world, "DIM-1", "region"),
                                                 os.path.join(parent, level + "_nether", "DIM-1", "region")]),
                       ("minecraft:the_end", [os.path.join(world, "DIM1", "region"),
                                              os.path.join(parent, level + "_the_end", "DIM1", "region")])):
        for c in cands:
            if os.path.isdir(c):
                out[dim] = c
                break
    root = os.path.join(world, "dimensions")
    if os.path.isdir(root):
        for ns in sorted(os.listdir(root)):
            base = os.path.join(root, ns)
            if not os.path.isdir(base):
                continue
            for r, dirs, _ in os.walk(base):
                if os.path.basename(r) == "region":
                    dirs[:] = []
                    path = os.path.relpath(os.path.dirname(r), base).replace(os.sep, "/")
                    if path and path != ".":
                        out.setdefault(f"{ns}:{path}", r)
                    continue
                dirs[:] = [d for d in dirs if d not in ("data", "entities", "poi")]
    return out


def dim_id(text, inst=None):
    if not text:
        return "minecraft:overworld"
    t = text.strip().lower()
    short = {"overworld": "minecraft:overworld", "nether": "minecraft:the_nether", "the_nether": "minecraft:the_nether",
             "end": "minecraft:the_end", "the_end": "minecraft:the_end"}
    if t in short:
        return short[t]
    dims = dimensions(inst)
    for d in dims:
        if t == d or t == d.split(":", 1)[1]:
            return d
    for d in dims:
        if t.replace(" ", "_") in d:
            return d
    return t if ":" in t else "minecraft:" + t


def short_dim(d):
    return str(d).replace("minecraft:", "")


# ---------- names ----------
_names = None


def names():
    """{item or block id: English name}, from the pack knowledge (empty until it is built)."""
    global _names
    if _names is None:
        try:
            from steward.knowledge import items
            _names = dict(items.names() or {})
        except Exception:
            _names = {}
    return _names


ALIASES = {"minecraft:mob_spawner": "Monster Spawner", "minecraft:bed": "Bed", "minecraft:sign": "Sign",
           "minecraft:hanging_sign": "Hanging Sign", "minecraft:banner": "Banner", "minecraft:skull": "Head",
           "minecraft:trial_spawner": "Trial Spawner"}


def nice(iid):
    """English name for an id; block entity ids that differ from their block get a readable fallback."""
    n = names().get(iid) or ALIASES.get(iid)
    if n:
        return n
    return str(iid).split(":")[-1].replace("_", " ").title()


def resolve(text, broad=False):
    """Ids for an English name or an id (or part of one). broad: every name containing the words, not only an
    exact name (diamond ore -> deepslate diamond ore as well)."""
    t = text.strip().lower()
    if not t:
        return []
    if ":" in t:
        return [t]
    n = names()
    t2 = t.replace(" ", "_")
    exact = [i for i, nm in n.items() if nm.lower() == t]
    if exact and not broad:
        return exact
    loose = sorted([i for i, nm in n.items() if (t in nm.lower() or t2 in i) and i not in exact],
                   key=lambda i: len(n[i]))[:30]
    return exact + loose


# ---------- reading chunks ----------
def text_of(component):
    """Plain text from a text component: a JSON string (custom names, sign lines up to 1.21.4), or the NBT
    compound or list that 1.21.5 and later store."""
    def walk(x):
        if isinstance(x, str):
            return x
        if isinstance(x, list):
            return "".join(walk(y) for y in x)
        if isinstance(x, dict):
            return walk(x.get("text", x.get("translate", ""))) + walk(x.get("extra", []))
        return ""
    if isinstance(component, (dict, list)):
        return walk(component)
    if not isinstance(component, str):
        return ""
    s = component.strip()
    if s[:1] in ("{", "[", '"'):
        try:
            return walk(json.loads(s))
        except ValueError:
            pass
    return component


def contents(be):
    """Items inside a block entity, wherever the mod keeps them: {item id: count}."""
    found = Counter()

    def walk(o, depth):
        if depth > 8:
            return
        if isinstance(o, dict):
            iid = o.get("id")
            cnt = o.get("count", o.get("Count"))
            if isinstance(iid, str) and ":" in iid and isinstance(cnt, int) and o is not be:
                found[iid] += cnt
            for k, v in o.items():
                if k != "id":
                    walk(v, depth + 1)
        elif isinstance(o, list):
            for v in o:
                walk(v, depth + 1)
    walk(be, 0)
    return found


def describe(be):
    """A short line for one block entity: its custom name, sign text or spawner mob."""
    bits = []
    name = text_of(be.get("CustomName"))
    if name:
        bits.append(f'named "{name}"')
    for side in ("front_text", "back_text"):
        msgs = (be.get(side) or {}).get("messages") if isinstance(be.get(side), dict) else None
        if msgs:
            t = " / ".join(x for x in (text_of(m) for m in msgs) if x.strip())
            if t:
                bits.append(f'says "{t}"')
    old = [text_of(be.get(f"Text{i}")) for i in range(1, 5) if be.get(f"Text{i}")]      # signs before 1.20
    if any(x.strip() for x in old):
        bits.append('says "' + " / ".join(x for x in old if x.strip()) + '"')
    sd = be.get("SpawnData")
    if isinstance(sd, dict):
        ent = sd.get("entity") if isinstance(sd.get("entity"), dict) else sd
        if isinstance(ent.get("id"), str):
            bits.append(f"spawns {ent['id']}")
    return "; ".join(bits)


CHUNK_KEEP = {"block_entities": None, "InhabitedTime": None,
              "Level": {"TileEntities": None, "InhabitedTime": None}}       # before 1.18 it all sat under Level


def scan_region(args):
    """Worker: block entities of the chunks in one region file whose save time changed."""
    dim, path, known = args
    rows, chunks = [], []
    head = nbt.region_header(path)
    m = re.search(r"r\.(-?\d+)\.(-?\d+)\.mca$", path)
    rx, rz = int(m.group(1)), int(m.group(2))
    try:
        f = open(path, "rb")
    except OSError:
        return dim, rx, rz, [], []
    with f:
        for idx, (off, sectors, ts) in enumerate(head):
            if not off or known.get(idx) == ts:
                continue
            cx, cz = rx * 32 + idx % 32, rz * 32 + idx // 32
            try:
                c = nbt.parse(nbt.chunk_bytes(f, off), CHUNK_KEEP)
            except Exception:
                continue
            if isinstance(c.get("Level"), dict):
                c = c["Level"]
            bes = c.get("block_entities")
            if bes is None:
                bes = c.get("TileEntities")
            chunks.append((idx, ts, int(c.get("InhabitedTime", 0) or 0), cx, cz))
            for be in bes or []:
                try:
                    items = contents(be)
                    rows.append((cx, cz, int(be["x"]), int(be["y"]), int(be["z"]), str(be.get("id", "?")),
                                 describe(be), json.dumps(dict(items)) if items else ""))
                except Exception:
                    continue
    return dim, rx, rz, chunks, rows


def connect(inst=None):
    p = db_path(inst)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    db = sqlite3.connect(p, timeout=60)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS chunks (dim TEXT, rx INT, rz INT, idx INT, ts INT, inhabited INT, cx INT, cz INT,
                                           PRIMARY KEY (dim, rx, rz, idx));
        CREATE TABLE IF NOT EXISTS be (dim TEXT, cx INT, cz INT, x INT, y INT, z INT, id TEXT, info TEXT, items TEXT);
        CREATE INDEX IF NOT EXISTS be_id ON be (id);
        CREATE INDEX IF NOT EXISTS be_chunk ON be (dim, cx, cz);
        CREATE INDEX IF NOT EXISTS be_pos ON be (dim, x, z);
        CREATE TABLE IF NOT EXISTS stored (dim TEXT, cx INT, cz INT, x INT, y INT, z INT, holder TEXT, item TEXT, n INT);
        CREATE INDEX IF NOT EXISTS stored_item ON stored (item);
        CREATE INDEX IF NOT EXISTS stored_chunk ON stored (dim, cx, cz);
        CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
        CREATE INDEX IF NOT EXISTS chunks_c ON chunks (dim, cx, cz);
    """)
    return db


def _forget_chunk(db, dim, cx, cz):
    db.execute("DELETE FROM be WHERE dim=? AND cx=? AND cz=?", (dim, cx, cz))
    db.execute("DELETE FROM stored WHERE dim=? AND cx=? AND cz=?", (dim, cx, cz))


def _worker_init():
    from steward.world import background
    background.lower_priority()


def _lock_file(inst):
    return _inst(inst).data("world", "index.pid")


def _locked(inst):
    from steward.world import background
    try:
        pid = int(open(_lock_file(inst)).read().split()[0])
    except (OSError, ValueError, IndexError):
        return False
    return pid != os.getpid() and background.alive(pid)


def cmd_index(quiet=False, workers=2, inst=None, min_free_gb=4.0):
    """Each region file is read by a fresh worker process that exits afterwards: a worker kept alive holds on to
    the memory of every region it has parsed (one reached 3.8 GB on ATM10), and the server needs that
    memory. A new region is only started while the computer has memory to spare. workers=0 reads in this process
    (tests, tiny worlds)."""
    from steward.world import background
    inst = _inst(inst)
    background.lower_priority()
    if _locked(inst):
        if not quiet:
            print("The world index is already being updated.")
        return 0
    os.makedirs(os.path.dirname(_lock_file(inst)), exist_ok=True)
    with open(_lock_file(inst), "w") as f:
        f.write(str(os.getpid()))
    try:
        return _index(quiet, workers, inst, min_free_gb)
    finally:
        try:
            os.remove(_lock_file(inst))
        except OSError:
            pass


def _index(quiet, workers, inst, min_free_gb):
    from steward.world import background
    t0 = time.time()
    db = connect(inst)
    jobs = []
    dims = dimensions(inst)
    seen_regions = set()
    for dim, folder in dims.items():
        try:
            files = os.listdir(folder)
        except OSError:
            continue
        for fname in files:
            m = re.match(r"r\.(-?\d+)\.(-?\d+)\.mca$", fname)
            if not m:
                continue
            rx, rz = int(m.group(1)), int(m.group(2))
            seen_regions.add((dim, rx, rz))
            known = dict(db.execute("SELECT idx, ts FROM chunks WHERE dim=? AND rx=? AND rz=?", (dim, rx, rz)))
            path = os.path.join(folder, fname)
            try:
                head = nbt.region_header(path)
            except OSError:
                continue
            # chunks that were deleted from the region (trimmed, reset) leave the index
            for idx in [i for i in known if i < len(head) and not head[i][0]]:
                _forget_chunk(db, dim, rx * 32 + idx % 32, rz * 32 + idx // 32)
                db.execute("DELETE FROM chunks WHERE dim=? AND rx=? AND rz=? AND idx=?", (dim, rx, rz, idx))
            if any(off and known.get(i) != ts for i, (off, _, ts) in enumerate(head)):
                jobs.append((dim, path, known))
    # whole region files (or dimensions) that are gone
    for dim, rx, rz in db.execute("SELECT DISTINCT dim, rx, rz FROM chunks").fetchall():
        if (dim, rx, rz) not in seen_regions:
            for cx, cz in db.execute("SELECT cx, cz FROM chunks WHERE dim=? AND rx=? AND rz=?", (dim, rx, rz)).fetchall():
                _forget_chunk(db, dim, cx, cz)
            db.execute("DELETE FROM chunks WHERE dim=? AND rx=? AND rz=?", (dim, rx, rz))
    db.commit()
    changed = 0

    def results():
        if workers <= 0 or len(jobs) <= 1:
            for job in jobs:
                background.wait_for_memory(min_free_gb)
                yield scan_region(job)
            return
        from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
        todo = iter(jobs)
        with ProcessPoolExecutor(workers, max_tasks_per_child=1, initializer=_worker_init) as ex:
            pending = set()

            def more():
                job = next(todo, None)
                if job:
                    background.wait_for_memory(min_free_gb)
                    pending.add(ex.submit(scan_region, job))
            for _ in range(workers):
                more()
            while pending:
                done, _ = wait(pending, return_when=FIRST_COMPLETED)
                for fut in done:
                    pending.discard(fut)
                    more()
                    yield fut.result()

    for dim, rx, rz, chunks, rows in results():
        for idx, ts, inh, cx, cz in chunks:
            _forget_chunk(db, dim, cx, cz)
            db.execute("INSERT OR REPLACE INTO chunks VALUES (?,?,?,?,?,?,?,?)", (dim, rx, rz, idx, ts, inh, cx, cz))
        changed += len(chunks)
        for cx, cz, x, y, z, bid, info, items in rows:
            db.execute("INSERT INTO be VALUES (?,?,?,?,?,?,?,?,?)", (dim, cx, cz, x, y, z, bid, info, items))
            if items:
                for iid, n in json.loads(items).items():
                    db.execute("INSERT INTO stored VALUES (?,?,?,?,?,?,?,?,?)", (dim, cx, cz, x, y, z, bid, iid, n))
        db.commit()
    db.execute("INSERT OR REPLACE INTO meta VALUES ('indexed', ?)", (str(time.time()),))
    db.commit()
    if not quiet:
        total = db.execute("SELECT COUNT(*) FROM be").fetchone()[0]
        print(f"{changed} changed chunks in {len(jobs)} region files read in {time.time() - t0:.0f} s; "
              f"{total} block entities indexed in {len(dims)} dimensions.")
    db.close()
    return 0


def indexed(db):
    return db.execute("SELECT v FROM meta WHERE k='indexed'").fetchone() is not None


def _need_index(db):
    if not indexed(db):
        raise Problem("The world hasn't been indexed yet. `steward world index` builds the index (a few minutes on "
                      "a big world); Steward also does it every few minutes on its own while it runs.")


# ---------- where things are ----------
def usercache(inst=None):
    try:
        with open(_inst(inst).path("usercache.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def player_file(uuid, inst=None):
    """The player's save in the world (playerdata/<uuid>.dat), or None."""
    world = _inst(inst).world_dir
    for sub in (("playerdata",), ("players", "data")):
        p = os.path.join(world, *sub, uuid + ".dat")
        if os.path.exists(p):
            return p
    return None


def player_pos(name, inst=None):
    """(dimension, x, y, z) for a player, live if online, else from their save."""
    try:
        from steward.world import mc
        pos = mc.data(name, "Pos", inst)
        if pos:
            return str(mc.data(name, "Dimension", inst)), *[int(v // 1) for v in pos]
    except Exception:
        pass
    for e in usercache(inst):
        if str(e.get("name", "")).lower() == name.lower():
            p = player_file(e["uuid"], inst)
            if p:
                d = nbt.read_file(p, {"Pos", "Dimension"})
                dim = d.get("Dimension")
                if isinstance(dim, int):                 # before 1.16 dimensions were numbers
                    dim = {0: "minecraft:overworld", -1: "minecraft:the_nether", 1: "minecraft:the_end"}.get(dim, dim)
                return str(dim), *[int(v // 1) for v in d["Pos"]]
    return None


def point(text, dim=None, inst=None):
    if not text:
        return None
    m = re.fullmatch(r"\s*(-?\d+)[ ,]+(-?\d+)(?:[ ,]+(-?\d+))?\s*", text)
    if m:
        a = [int(g) for g in m.groups() if g is not None]
        x, y, z = (a[0], 64, a[1]) if len(a) == 2 else a
        return dim_id(dim, inst), x, y, z
    p = player_pos(text, inst)
    if not p:
        raise Problem(f"Can't place {text!r}: not a player who has joined, nor coordinates.")
    return p


def dist(p, x, y, z):
    return math.sqrt((p[1] - x) ** 2 + (p[3] - z) ** 2 + ((p[2] - y) ** 2 if p[2] is not None else 0))


JOIN = "LEFT JOIN chunks c ON c.dim=be.dim AND c.cx=be.cx AND c.cz=be.cz"
BASE_TICKS = 6000   # 5 minutes of players' time in a chunk: someone's base or a place they work


def lived(ticks):
    """How long players have spent in a chunk, which tells a base from a dungeon."""
    if ticks is None:
        return ""
    m = ticks / 1200
    if m >= 60:
        return f"players spent {m / 60:.0f} h here"
    if m >= 5:
        return f"players spent {m:.0f} min here"
    return "untouched worldgen" if m < 0.5 else ""


def fmt_be(row, p=None):
    dim, x, y, z, bid, info, items = row[:7]
    inh = row[7] if len(row) > 7 else None
    s = f"{nice(bid)} ({bid}) at {x} {y} {z} in the {short_dim(dim)}"
    if p and p[0] == dim:
        s += f", {dist(p, x, y, z):.0f} blocks away"
    if info:
        s += f" [{info}]"
    if items:
        it = json.loads(items)
        top = sorted(it.items(), key=lambda kv: -kv[1])[:6]
        s += f"; holds {', '.join(f'{n} {nice(i)}' for i, n in top)}" + (" ..." if len(it) > 6 else "")
    if lived(inh):
        s += f" ({lived(inh)})"
    return s


def opts(a, *names_):
    out, rest, i = {}, [], 0
    while i < len(a):
        if a[i].startswith("--") and a[i][2:] in names_ and i + 1 < len(a):
            out[a[i][2:]] = a[i + 1]
            i += 2
        else:
            rest.append(a[i])
            i += 1
    return out, rest


def _int(v, what):
    try:
        return int(v)
    except (TypeError, ValueError):
        raise Problem(f"{what} must be a whole number, not {v!r}.")


def cmd_find(a, inst=None):
    o, rest = opts(a, "near", "dim", "n")
    what = " ".join(rest).strip()
    if not what:
        raise Problem("find what? e.g. steward world find furnace --near Alex")
    ids = resolve(what)
    db = connect(inst)
    _need_index(db)
    like = "%" + what.lower().replace(" ", "_") + "%"
    q = f"SELECT be.dim,x,y,z,id,info,items,c.inhabited FROM be {JOIN} " \
        f"WHERE (id IN ({','.join('?' * len(ids))}) OR id LIKE ? OR lower(info) LIKE ?)"
    args = ids + [like, "%" + what.lower() + "%"]
    if o.get("dim"):
        q += " AND be.dim=?"
        args.append(dim_id(o["dim"], inst))
    rows = db.execute(q, args).fetchall()
    p = point(o.get("near"), o.get("dim"), inst) if o.get("near") else None
    if p:
        rows.sort(key=lambda r: (r[0] != p[0], dist(p, r[1], r[2], r[3])))
    n = _int(o.get("n", 10), "--n")
    if not rows:
        print(f"Nothing matching {what!r} in the saved world. (Blocks without a block entity, like ores, need: "
              f"steward world blocks {what} --near PLAYER)")
        return 0
    print(f"{len(rows)} found" + (f", nearest to {o['near']} first" if p else "") + ":")
    for r in rows[:n]:
        print("- " + fmt_be(r, p))
    return 0


def cmd_stored(a, inst=None):
    o, rest = opts(a, "near", "n", "dim")
    what = " ".join(rest).strip()
    ids = resolve(what)
    db = connect(inst)
    _need_index(db)
    if not ids and what:                  # no pack knowledge yet: match the ids stored in the world itself
        frag = "%" + what.lower().replace(" ", "_") + "%"
        ids = [r[0] for r in db.execute("SELECT DISTINCT item FROM stored WHERE item LIKE ? LIMIT 30", (frag,))]
    if not ids:
        raise Problem(f"No item called {what!r} is stored anywhere (try its id, like minecraft:diamond).")
    q = (f"SELECT s.dim,x,y,z,holder,item,n,c.inhabited FROM stored s LEFT JOIN chunks c ON c.dim=s.dim "
         f"AND c.cx=s.cx AND c.cz=s.cz WHERE item IN ({','.join('?' * len(ids))})")
    args = list(ids)
    if o.get("dim"):
        q += " AND s.dim=?"
        args.append(dim_id(o["dim"], inst))
    rows = db.execute(q, args).fetchall()
    if not rows:
        print(f"No container in the saved world holds {nice(ids[0])}.")
        return 0
    p = point(o.get("near"), o.get("dim"), inst) if o.get("near") else None
    by, inh = defaultdict(int), {}
    for dim, x, y, z, holder, item, n, ticks in rows:
        by[(dim, x, y, z, holder)] += n
        inh[(dim, x, y, z, holder)] = ticks or 0
    total = sum(by.values())
    based = sum(n for k, n in by.items() if inh[k] >= BASE_TICKS)
    # players' own storage (chunks they spend time in) before loot left in dungeons and mineshafts
    order = sorted(by.items(), key=lambda kv: (inh[kv[0]] < BASE_TICKS, (kv[0][0] != p[0], dist(p, *kv[0][1:4]))
                                               if p else -kv[1]))
    print(f"{total} {nice(ids[0])} in {len(by)} containers: {based} where players spend time (bases), the rest in "
          f"natural loot chests" + (f". Nearest to {o['near']} first in each group" if p else "") + ":")
    for k, n in order[:_int(o.get("n", 12), "--n")]:
        dim, x, y, z, holder = k
        d = f", {dist(p, x, y, z):.0f} blocks away" if p and p[0] == dim else ""
        print(f"- {n} in {nice(holder)} at {x} {y} {z} in the {short_dim(dim)}{d}" +
              (f" ({lived(inh[k])})" if lived(inh[k]) else ""))
    return 0


def cmd_around(a, inst=None):
    o, rest = opts(a, "radius", "dim")
    p = point(" ".join(rest), o.get("dim"), inst)
    if not p:
        raise Problem("around where? a player name or x,z")
    r = _int(o.get("radius", 48), "--radius")
    db = connect(inst)
    _need_index(db)
    rows = db.execute(f"SELECT be.dim,x,y,z,id,info,items,c.inhabited FROM be {JOIN} "
                      f"WHERE be.dim=? AND x BETWEEN ? AND ? AND z BETWEEN ? AND ?",
                      (p[0], p[1] - r, p[1] + r, p[3] - r, p[3] + r)).fetchall()
    if not rows:
        print("No block entities around there in the saved world.")
        return 0
    kinds = Counter(x[4] for x in rows)
    print(f"Within {r} blocks of {p[1]} {p[2]} {p[3]} in the {short_dim(p[0])}: {len(rows)} block entities.")
    print("By kind: " + "; ".join(f"{n} {nice(k)}" for k, n in kinds.most_common()))
    named = [x for x in rows if x[5]]
    if named:
        print("Named, signs and spawners:")
        for x in named[:15]:
            print("- " + fmt_be(x, p))
    stock = Counter()
    for x in rows:
        if x[6]:
            for iid, n in json.loads(x[6]).items():
                stock[iid] += n
    if stock:
        print("Stored around there, most first: " + ", ".join(f"{n} {nice(i)}" for i, n in stock.most_common(25)))
    return 0


def cmd_at(a, inst=None):
    o, rest = opts(a, "dim")
    if len(rest) < 3:
        raise Problem("at needs X Y Z")
    x, y, z = (_int(v, "a coordinate") for v in rest[:3])
    db = connect(inst)
    _need_index(db)
    rows = db.execute("SELECT dim,x,y,z,id,info,items FROM be WHERE dim=? AND abs(x-?)<=1 AND abs(y-?)<=1 "
                      "AND abs(z-?)<=1", (dim_id(o.get("dim"), inst), x, y, z)).fetchall()
    if not rows:
        print("No block entity there in the saved world.")
    for r in rows:
        print(fmt_be(r))
        if r[6]:
            for iid, n in sorted(json.loads(r[6]).items(), key=lambda kv: -kv[1]):
                print(f"   {n} {nice(iid)} ({iid})")
    return 0


# ---------- blocks (scanned on demand) ----------
def _value_at(data, i, bits, spanning):
    if not spanning:
        per = 64 // bits
        word = data[i // per] & 0xFFFFFFFFFFFFFFFF
        return (word >> ((i % per) * bits)) & ((1 << bits) - 1)
    bit = i * bits
    w, off = bit >> 6, bit & 63
    v = (data[w] & 0xFFFFFFFFFFFFFFFF) >> off
    if off + bits > 64:
        v |= (data[w + 1] & 0xFFFFFFFFFFFFFFFF) << (64 - off)
    return v & ((1 << bits) - 1)


def section_hits(sec, want, spanning=False):
    """(x, y, z) inside a 16x16x16 section of the blocks whose id want(id) accepts. Handles the 1.18+ layout
    (block_states: palette + data) and 1.13-1.17's (Palette + BlockStates; before 1.16 values span longs)."""
    bs = sec.get("block_states")
    if isinstance(bs, dict):
        pal, data = bs.get("palette") or [], bs.get("data")
    else:
        pal, data = sec.get("Palette") or [], sec.get("BlockStates")
    targets = {i for i, p in enumerate(pal) if isinstance(p, dict) and want(str(p.get("Name", "")))}
    if not targets:
        return []
    if len(pal) == 1:
        return [(x, y, z) for y in range(16) for z in range(16) for x in range(16)]
    if data is None or not len(data):
        return []
    bits = max(4, (len(pal) - 1).bit_length())
    out = []
    if not spanning:
        per = 64 // bits
        mask = (1 << bits) - 1
        for li, word in enumerate(data):
            word &= 0xFFFFFFFFFFFFFFFF
            for k in range(per):
                i = li * per + k
                if i >= 4096:
                    break
                if (word >> (k * bits)) & mask in targets:
                    out.append((i & 15, i >> 8, (i >> 4) & 15))
        return out
    for i in range(4096):
        if _value_at(data, i, bits, True) in targets:
            out.append((i & 15, i >> 8, (i >> 4) & 15))
    return out


BLOCK_KEEP = {"sections": None, "DataVersion": None, "Level": {"Sections": None}}


def cmd_blocks(a, inst=None):
    o, rest = opts(a, "near", "radius", "n", "dim")
    if not o.get("near"):
        raise Problem("blocks needs --near PLAYER or --near x,y,z")
    text = " ".join(rest).strip()
    if not text:
        raise Problem("blocks of what? e.g. steward world blocks diamond ore --near Alex")
    ids = set(resolve(text, broad=True))
    frag = text.lower().replace(" ", "_")
    if ids:
        def want(i):
            return i in ids
    else:                                   # no pack knowledge yet: match the id itself
        def want(i):
            return frag in i
    p = point(o["near"], o.get("dim"), inst)
    r = min(_int(o.get("radius", 48), "--radius"), 160)
    folder = dimensions(inst).get(p[0])
    if not folder:
        raise Problem(f"No saved region files for {p[0]}.")
    found, kinds = [], set()
    t0 = time.time()
    for cx in range((p[1] - r) >> 4, ((p[1] + r) >> 4) + 1):
        for cz in range((p[3] - r) >> 4, ((p[3] + r) >> 4) + 1):
            path = os.path.join(folder, f"r.{cx >> 5}.{cz >> 5}.mca")
            if not os.path.exists(path):
                continue
            try:
                c = nbt.read_chunk(path, (cz & 31) * 32 + (cx & 31), BLOCK_KEEP)
            except Exception:
                continue
            if not c:
                continue
            dv = c.get("DataVersion") or 0
            secs = c.get("sections")
            if secs is None and isinstance(c.get("Level"), dict):
                secs = c["Level"].get("Sections")
            for sec in secs or []:
                hits = section_hits(sec, want, spanning=bool(dv) and dv < 2527)
                if hits:
                    pal = (sec.get("block_states") or {}).get("palette") if isinstance(sec.get("block_states"), dict) \
                        else sec.get("Palette")
                    kinds.update(str(q.get("Name")) for q in pal or [] if isinstance(q, dict) and want(str(q.get("Name"))))
                for x, y, z in hits:
                    found.append((cx * 16 + x, sec.get("Y", 0) * 16 + y, cz * 16 + z))
    label = ", ".join(sorted(nice(w) for w in (kinds or ids or {frag})))[:120]
    if not found:
        print(f"No {label} within {r} blocks of {p[1]} {p[2]} {p[3]} in the saved world "
              f"(scanned in {time.time() - t0:.1f} s).")
        return 0
    found.sort(key=lambda b: dist(p, *b))
    print(f"{len(found)} blocks of {label} within {r} blocks (scanned in {time.time() - t0:.1f} s). Nearest:")
    for b in found[:_int(o.get("n", 10), "--n")]:
        print(f"- {b[0]} {b[1]} {b[2]}, {dist(p, *b):.0f} blocks away")
    ys = sorted(b[1] for b in found)
    print(f"Heights: from {ys[0]} to {ys[-1]}, most around {ys[len(ys) // 2]}")
    return 0


# ---------- bases and waystones (optional mods) ----------
def player_names(inst=None):
    return {e["uuid"]: e["name"] for e in usercache(inst) if "uuid" in e and "name" in e}


def _team_names(inst):
    """FTB Teams' party names, {team id: display name}, when the pack has FTB Teams."""
    out = {}
    root = os.path.join(_inst(inst).world_dir, "ftbteams")
    for r, _, files in os.walk(root) if os.path.isdir(root) else []:
        for f in files:
            if not f.endswith(".snbt"):
                continue
            try:
                d = nbt.snbt(open(os.path.join(r, f), encoding="utf-8").read())
            except Exception:
                continue
            tid = str(d.get("id", f[:-5]))
            props = d.get("properties") or {}
            name = props.get("ftbteams:display_name") if isinstance(props, dict) else None
            if name:
                out[tid] = str(name)
    return out


def _coord(v):
    return int(str(v).rstrip("Ll"))


def cmd_bases(inst=None):
    folder = os.path.join(_inst(inst).world_dir, "ftbchunks")
    if not os.path.isdir(folder):
        print("This world has no FTB Chunks data, so there are no claims to show. (Claimed land needs the FTB "
              "Chunks mod; steward world around PLAYER shows what's at someone's base without it.)")
        return 0
    who = player_names(inst)
    who.update(_team_names(inst))
    any_ = False
    for f in sorted(os.listdir(folder)):
        if not f.endswith(".snbt"):
            continue
        try:
            d = nbt.snbt(open(os.path.join(folder, f), encoding="utf-8").read())
        except Exception:
            continue
        team = f[:-5]
        for dim, chunks in (d.get("chunks") or {}).items() if isinstance(d, dict) else []:
            if not chunks:
                continue
            any_ = True
            xs = [_coord(c["x"]) for c in chunks]
            zs = [_coord(c["z"]) for c in chunks]
            forced = sum(1 for c in chunks if "force_loaded" in c)
            cx, cz = (min(xs) + max(xs) + 1) * 8, (min(zs) + max(zs) + 1) * 8
            print(f"- {who.get(team, team)}: {len(chunks)} claimed chunks in the {short_dim(dim)} around {cx}, {cz} "
                  f"(x {min(xs) * 16} to {max(xs) * 16 + 15}, z {min(zs) * 16} to {max(zs) * 16 + 15})"
                  + (f", {forced} force loaded" if forced else ""))
    if not any_:
        print("Nobody has claimed land yet.")
    return 0


def cmd_waystones(inst=None):
    path = os.path.join(_inst(inst).world_dir, "data", "waystones.dat")
    if not os.path.exists(path):
        print("This world has no waystones data (the Waystones mod isn't in the pack, or nobody has made one yet).")
        return 0
    d = nbt.read_file(path)
    ws = (d.get("data") or {}).get("Waystones") or []
    print(f"{len(ws)} waystones:")
    for w in ws:
        pos = list(w.get("BlockPos") or [])
        name = text_of(w.get("NameV2") or w.get("Name") or "") or "(no name yet: named when someone finds it)"
        owner = f", placed by {w['OwnerUsername']}" if w.get("OwnerUsername") else ""
        print(f"- {name}: {' '.join(map(str, pos))} in the {short_dim(w.get('World', '?'))}, "
              f"{str(w.get('Origin', '')).lower().replace('_', ' ')} "
              f"{str(w.get('Type', '')).split(':')[-1].replace('_', ' ')}{owner}".rstrip())
    return 0


def cmd_dims(inst=None):
    dims = dimensions(inst)
    if not dims:
        print(f"No saved world in {_inst(inst).world_dir} yet.")
        return 0
    for d, folder in sorted(dims.items()):
        n = len([f for f in os.listdir(folder) if f.endswith(".mca")])
        print(f"- {d}: {n} region files")
    return 0


def cmd_status(inst=None):
    db = connect(inst)
    t = db.execute("SELECT v FROM meta WHERE k='indexed'").fetchone()
    n = db.execute("SELECT COUNT(*) FROM be").fetchone()[0]
    c = db.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
    when = time.strftime("%Y-%m-%d %H:%M", time.localtime(float(t[0]))) if t else "never"
    busy = " (an update is running now)" if _locked(inst) else ""
    print(f"Index last updated {when}: {n} block entities from {c} chunks.{busy}")
    return 0


def main(a):
    if not a:
        print(__doc__)
        return 1
    cmd, rest = a[0], a[1:]
    try:
        if cmd == "index":
            if "--background" in rest:
                from steward.world import background
                inst = _inst()
                pid = background.spawn(["world", "index", "--quiet"], inst.data("world", "index.log"))
                print(f"Updating the world index in the background (process {pid}).")
                return 0
            return cmd_index(quiet="--quiet" in rest)
        if cmd == "find" and rest:
            return cmd_find(rest)
        if cmd == "stored" and rest:
            return cmd_stored(rest)
        if cmd == "around" and rest:
            return cmd_around(rest)
        if cmd == "at" and len(rest) >= 3:
            return cmd_at(rest)
        if cmd == "blocks" and rest:
            return cmd_blocks(rest)
        if cmd == "bases":
            return cmd_bases()
        if cmd == "waystones":
            return cmd_waystones()
        if cmd == "dims":
            return cmd_dims()
        if cmd == "status":
            return cmd_status()
    except Problem as e:
        print(e)
        return 1
    print(__doc__)
    return 1
