"""Claude's builder: place blocks in the world from a plan, with undo.

    steward build check PLAN.json     read the plan and say what it would do; changes nothing
    steward build apply PLAN.json     build it (prints a build id)
    steward build undo [ID]           put the area back exactly as it was (default: the last build)
    steward build list                recent builds

PLAN.json:
    {"name": "bridge over the river",
     "dimension": "minecraft:overworld",
     "ops": [
        {"fill": [x1, y1, z1, x2, y2, z2], "block": "minecraft:stone_bricks"},
        {"fill": [x1, y1, z1, x2, y2, z2], "block": "minecraft:air", "mode": "hollow"},   # mode: replace/hollow/outline/keep
        {"set": [x, y, z], "block": "minecraft:lantern[hanging=true]"},
        {"cmd": "summon minecraft:armor_stand 10 64 10"}                                   # not undoable
     ]}

Coordinates are absolute (steward mc where NAME gives a player's position and facing).
Before building, the whole area is copied, block entities and chest contents included, to a storage spot far
from where anyone plays, in the same dimension (copying across dimensions doesn't work everywhere). Undo copies it
back. Minecraft caps one fill or clone at 32768 blocks, so big areas go in slices. Both areas are force loaded
while the build runs and released afterwards (chunks that were force loaded before stay so).
"""
import json
import math
import os
import re
import time

from steward import config, rcon
from steward import fsutil

LIMIT = 32768                 # blocks per fill or clone (commandModificationBlockLimit)
MAX_VOLUME = 2_000_000        # per build
FAR = 28_000_000              # storage this far out when the world border leaves no room far from everyone
MIN_FAR = 100_000             # storage inside the border only when it can be at least this far from the centre
EDGE = 1024                   # and keeps this far from the border
GAP = 32                      # between stored areas
MODES = ("replace", "hollow", "outline", "keep")


class PlanError(ValueError):
    pass


# ---------- RCON ----------
def _do(*commands, inst=None):
    """Commands that change the world: logged in the action log."""
    return rcon.run_many(list(commands), inst, log=True) if commands else []


def _ask(*commands, inst=None):
    """Read-only commands (queries, load checks): not logged."""
    return rcon.run_many(list(commands), inst) if commands else []


# ---------- record ----------
def record_path(inst=None):
    return (inst or config.instance()).data("builds", "builds.json")


def load_record(inst=None):
    try:
        with open(record_path(inst), encoding="utf-8") as f:
            rec = json.load(f)
    except (OSError, ValueError):
        rec = {}
    rec.setdefault("store", {})
    rec.setdefault("builds", [])
    return rec


def save_record(rec, inst=None):
    p = record_path(inst)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rec, f, indent=1)
    fsutil.replace(tmp, p)


# ---------- plans ----------
def _ints(v, n, what):
    if not isinstance(v, (list, tuple)) or len(v) != n:
        raise PlanError(f"{what} needs {n} numbers, got {v!r}")
    out = []
    for x in v:
        if isinstance(x, bool) or not isinstance(x, (int, float)) or int(x) != x:
            raise PlanError(f"{what} needs whole numbers, got {v!r}")
        out.append(int(x))
    return out


def _block(op, i):
    b = op.get("block")
    if not isinstance(b, str) or not b.strip() or "\n" in b:
        raise PlanError(f"op {i}: needs a block, like \"minecraft:stone\"")
    return b.strip()


def parse_plan(plan):
    """Checks a plan (a dict, a JSON string or a path) and returns it normalised:
    {"name", "dimension", "ops": [...], "box": (x1, y1, z1, x2, y2, z2) or None, "volume"}.
    Raises PlanError with a readable reason."""
    if isinstance(plan, str):
        if plan.lstrip().startswith("{"):
            try:
                plan = json.loads(plan)
            except ValueError as e:
                raise PlanError(f"the plan isn't valid JSON: {e}")
        else:
            try:
                with open(plan, encoding="utf-8") as f:
                    plan = json.load(f)
            except OSError as e:
                raise PlanError(f"can't read the plan: {e}")
            except ValueError as e:
                raise PlanError(f"the plan isn't valid JSON: {e}")
    if not isinstance(plan, dict):
        raise PlanError("a plan is a JSON object with \"ops\"")
    ops_in = plan.get("ops")
    if not isinstance(ops_in, list) or not ops_in:
        raise PlanError("the plan has no \"ops\"")
    dim = str(plan.get("dimension") or "minecraft:overworld").strip()
    if ":" not in dim:
        dim = "minecraft:" + dim
    if not re.fullmatch(r"[a-z0-9_.\-]+:[a-z0-9_./\-]+", dim):
        raise PlanError(f"{dim!r} isn't a dimension id")
    ops = []
    for i, op in enumerate(ops_in, 1):
        if not isinstance(op, dict):
            raise PlanError(f"op {i} isn't an object")
        kinds = [k for k in ("fill", "set", "cmd") if k in op]
        if len(kinds) != 1:
            raise PlanError(f"op {i} needs exactly one of fill, set or cmd")
        if kinds[0] == "fill":
            a = _ints(op["fill"], 6, f"op {i} fill")
            mode = op.get("mode", "replace")
            if mode not in MODES:
                raise PlanError(f"op {i}: mode must be one of {', '.join(MODES)}")
            x1, x2 = sorted((a[0], a[3]))
            y1, y2 = sorted((a[1], a[4]))
            z1, z2 = sorted((a[2], a[5]))
            ops.append({"fill": [x1, y1, z1, x2, y2, z2], "block": _block(op, i), "mode": mode})
        elif kinds[0] == "set":
            ops.append({"set": _ints(op["set"], 3, f"op {i} set"), "block": _block(op, i)})
        else:
            c = op["cmd"]
            if not isinstance(c, str) or not c.strip() or "\n" in c:
                raise PlanError(f"op {i}: cmd must be one command")
            c = c.strip().lstrip("/")
            if len(f"execute in {dim} run {c}".encode("utf-8")) > rcon.MAX_BYTES:
                raise PlanError(f"op {i}: the command is too long for RCON ({rcon.MAX_BYTES} bytes at most)")
            ops.append({"cmd": c})
    box = bbox(ops)
    vol = 0
    if box:
        vol = (box[3] - box[0] + 1) * (box[4] - box[1] + 1) * (box[5] - box[2] + 1)
        if vol > MAX_VOLUME:
            raise PlanError(f"that's {vol:,} blocks; split it into builds of at most {MAX_VOLUME:,}")
    return {"name": str(plan.get("name") or "").strip(), "dimension": dim, "ops": ops, "box": box, "volume": vol}


BLOCK_ID = re.compile(r"(?:[a-z0-9_.\-]+:)?[a-z0-9_./\-]+(?:\[[^\]\s]*\])?(?:\{.*\})?", re.S)
HIDDEN_COMMANDS = re.compile(r"command_block|commandblock|structure_block|jigsaw|\bCommand\s*:", re.I)


def plan_refusal(p, role):
    """None when this role may build the (parsed) plan, else the reason. A build runs its commands over RCON
    like steward rcon does, so an op's plan gets the same checks: no owner-only command in a cmd step, and no
    blocks that run commands nobody sees (command blocks, or structure and jigsaw blocks that can place them)."""
    if role == "owner":
        return None
    if role != "op":
        return "Guests can't build."
    for i, op in enumerate(p["ops"], 1):
        if "cmd" in op:
            why = rcon.refusal(op["cmd"], role, players_online=["?"])     # assume someone's on: no /reload
            if why:
                return f"op {i}: {why}"
            continue
        b = op["block"]
        if HIDDEN_COMMANDS.search(b):
            return f"op {i}: command, structure and jigsaw blocks run or place things nobody sees, so only the " \
                   "owner can build them"
        if not BLOCK_ID.fullmatch(b):
            return f"op {i}: {b!r} isn't a block id (like minecraft:stone or minecraft:lantern[hanging=true])"
    return None


def bbox(ops):
    pts = []
    for op in ops:
        if "fill" in op:
            a = op["fill"]
            pts += [a[:3], a[3:]]
        elif "set" in op:
            pts.append(op["set"])
    if not pts:
        return None
    xs, ys, zs = zip(*pts)
    return min(xs), min(ys), min(zs), max(xs), max(ys), max(zs)


def slices(x1, y1, z1, x2, y2, z2, limit=LIMIT):
    """Split a box into boxes of at most limit blocks (x slices; z and y too when one x slice is too big)."""
    h, d = y2 - y1 + 1, z2 - z1 + 1
    per_x = h * d
    if per_x > limit:
        if h > limit:                       # taller than the limit itself: slice on y as well
            for ys in range(y1, y2 + 1, limit):
                yield from slices(x1, ys, z1, x2, min(y2, ys + limit - 1), z2, limit)
            return
        step_z = max(1, limit // h)
        for zs in range(z1, z2 + 1, step_z):
            yield from slices(x1, y1, zs, x2, y2, min(z2, zs + step_z - 1), limit)
        return
    step = max(1, limit // per_x)
    for xs in range(x1, x2 + 1, step):
        yield xs, y1, z1, min(x2, xs + step - 1), y2, z2


def shell(x1, y1, z1, x2, y2, z2):
    """The outside faces of a box as boxes that don't overlap (what fill hollow and outline change)."""
    out = [(x1, y1, z1, x2, y1, z2)]
    if y2 > y1:
        out.append((x1, y2, z1, x2, y2, z2))
    if y2 - y1 >= 2:
        ya, yb = y1 + 1, y2 - 1
        out.append((x1, ya, z1, x2, yb, z1))
        if z2 > z1:
            out.append((x1, ya, z2, x2, yb, z2))
        if z2 - z1 >= 2:
            out.append((x1, ya, z1 + 1, x1, yb, z2 - 1))
            if x2 > x1:
                out.append((x2, ya, z1 + 1, x2, yb, z2 - 1))
    return out


def fill_commands(dim, op, limit=LIMIT):
    """The fill commands for one fill op, each within the block limit."""
    x1, y1, z1, x2, y2, z2 = op["fill"]
    mode, block = op.get("mode", "replace"), op["block"]
    vol = (x2 - x1 + 1) * (y2 - y1 + 1) * (z2 - z1 + 1)
    if vol <= limit:
        return [f"execute in {dim} run fill {x1} {y1} {z1} {x2} {y2} {z2} {block} {mode}"]
    if mode in ("hollow", "outline"):
        parts = [s for face in shell(x1, y1, z1, x2, y2, z2) for s in slices(*face, limit=limit)]
        cmds = [f"execute in {dim} run fill {s[0]} {s[1]} {s[2]} {s[3]} {s[4]} {s[5]} {block} replace" for s in parts]
        if mode == "hollow" and x2 - x1 >= 2 and y2 - y1 >= 2 and z2 - z1 >= 2:
            cmds += [f"execute in {dim} run fill {s[0]} {s[1]} {s[2]} {s[3]} {s[4]} {s[5]} minecraft:air replace"
                     for s in slices(x1 + 1, y1 + 1, z1 + 1, x2 - 1, y2 - 1, z2 - 1, limit=limit)]
        return cmds
    return [f"execute in {dim} run fill {s[0]} {s[1]} {s[2]} {s[3]} {s[4]} {s[5]} {block} {mode}"
            for s in slices(x1, y1, z1, x2, y2, z2, limit=limit)]


# ---------- storage for undo ----------
def border(dim, inst=None):
    """(width, centre x, centre z) of the world border in that dimension, read over RCON (and the centre from
    level.dat; 0, 0 when it can't be read). Width None when the server doesn't say."""
    width = None
    try:
        out = _ask(f"execute in {dim} run worldborder get", inst=inst)[0]
        m = re.search(r"(\d[\d,.]*)\s*block", out)
        if m:
            width = float(m.group(1).replace(",", ""))
    except (OSError, rcon.RconError):
        pass
    cx = cz = 0.0
    try:
        from steward.world import nbt
        inst = inst or config.instance()
        d = nbt.read_file(os.path.join(inst.world_dir, "level.dat"), {"Data": {"BorderCenterX", "BorderCenterZ"}})
        cx = float(d.get("Data", {}).get("BorderCenterX", 0) or 0)
        cz = float(d.get("Data", {}).get("BorderCenterZ", 0) or 0)
    except Exception:
        pass
    return width, cx, cz


def _align(v):
    return int(v) // 16 * 16


def storage_row(dim, inst=None):
    """Where this dimension's undo copies go: a row far out from the border's centre, inside the border when it
    leaves room far from everyone; otherwise beyond it at 28 million blocks, which commands still reach (only the
    ±30 million world limit stops them) and no player can."""
    width, cx, cz = border(dim, inst)
    half = (width or 0) / 2
    if half - EDGE >= MIN_FAR + 4096:
        reach = min(FAR, half - EDGE - 4096)        # 4096: room for the deepest area a row takes
        row = {"inside": True, "x0": _align(cx - reach), "x_max": _align(cx + reach), "z": _align(cz + reach)}
    else:
        row = {"inside": False, "x0": -FAR, "x_max": FAR, "z": FAR}
    row.update({"x": row["x0"], "depth": 0, "border": width})
    return row


def reserve(rec, dim, w, d, inst=None):
    """A spot (x, z) for an area w wide and d deep, never used before."""
    row = rec["store"].get(dim)
    if not row:
        row = rec["store"][dim] = storage_row(dim, inst)
    if row["x"] + w > row["x_max"]:          # next row, further in
        row["z"] -= _align(max(row["depth"], 4096) + GAP + 15)
        row["x"], row["depth"] = row["x0"], 0
    spot = (row["x"], row["z"] - max(0, _align(d - 4096 + 15)))     # an unusually deep area reaches inward
    row["x"] += math.ceil((w + GAP) / 16) * 16
    row["depth"] = max(row["depth"], d)
    return spot


# ---------- force loading ----------
def _rects(x1, z1, x2, z2):
    """Chunk rectangles of at most 16x16 chunks (256, the forceload limit per command), in block coordinates."""
    cx1, cz1, cx2, cz2 = x1 >> 4, z1 >> 4, x2 >> 4, z2 >> 4
    for cx in range(cx1, cx2 + 1, 16):
        for cz in range(cz1, cz2 + 1, 16):
            ex, ez = min(cx2, cx + 15), min(cz2, cz + 15)
            yield cx * 16, cz * 16, ex * 16 + 15, ez * 16 + 15


def already_forced(dim, x1, z1, x2, z2, inst=None):
    """Chunks in the area that were force loaded before the build (so they stay that way)."""
    pts = [(cx, cz) for cx in range(x1 >> 4, (x2 >> 4) + 1) for cz in range(z1 >> 4, (z2 >> 4) + 1)]
    if not pts:
        return []
    outs = _ask(*[f"execute in {dim} run forceload query {cx * 16} {cz * 16}" for cx, cz in pts], inst=inst)
    return [p for p, o in zip(pts, outs) if "is marked" in o and "not marked" not in o]


def forceload(dim, x1, z1, x2, z2, on, inst=None, keep=()):
    cmds = [f"execute in {dim} run forceload {'add' if on else 'remove'} {a} {b} {c} {d}"
            for a, b, c, d in _rects(x1, z1, x2, z2)]
    if not on:
        cmds += [f"execute in {dim} run forceload add {cx * 16} {cz * 16}" for cx, cz in keep]
    _do(*cmds, inst=inst)


def wait_loaded(dim, x1, y, z1, x2, z2, timeout=90, inst=None, sleep=time.sleep):
    points = [(x, z) for x in range(x1 >> 4 << 4, x2 + 1, 16) for z in range(z1 >> 4 << 4, z2 + 1, 16)]
    t = time.time()
    while True:
        results = _ask(*[f"execute in {dim} if loaded {x} {y} {z}" for x, z in points], inst=inst)
        if all("passed" in r.lower() for r in results):
            return True
        if time.time() - t >= timeout:
            return False
        sleep(1)


def copy_area(dim, src, dst_origin, inst=None):
    """Copy box src=(x1,y1,z1,x2,y2,z2) so its min corner lands on dst_origin, in slices."""
    x1, y1, z1, x2, y2, z2 = src
    ox, oy, oz = dst_origin
    cmds = []
    for a in slices(x1, y1, z1, x2, y2, z2):
        dx, dy, dz = ox + (a[0] - x1), oy + (a[1] - y1), oz + (a[2] - z1)
        cmds.append(f"execute in {dim} run clone {a[0]} {a[1]} {a[2]} {a[3]} {a[4]} {a[5]} {dx} {dy} {dz} replace force")
    errors = []
    for c in cmds:                  # one connection per command: a big copy takes a while
        out = _do(c, inst=inst)[0]
        if "successfully" not in out.lower() and "no blocks" not in out.lower():
            errors.append(out)
    return errors


class _Loaded:
    """Force loads the build area and the storage area for the duration, then releases them."""

    def __init__(self, dim, areas, inst):
        self.dim, self.areas, self.inst = dim, areas, inst
        self.keep = []

    def __enter__(self):
        for x1, z1, x2, z2 in self.areas:
            self.keep.append(already_forced(self.dim, x1, z1, x2, z2, self.inst))
            forceload(self.dim, x1, z1, x2, z2, True, self.inst)
        return self

    def __exit__(self, *exc):
        for (x1, z1, x2, z2), keep in zip(self.areas, self.keep):
            try:
                forceload(self.dim, x1, z1, x2, z2, False, self.inst, keep)
            except (OSError, rcon.RconError):
                pass
        return False


def describe(p):
    box = p["box"]
    lines = [f"Plan {p['name'] or '(no name)'} in {p['dimension']}: {len(p['ops'])} operations."]
    if box:
        x1, y1, z1, x2, y2, z2 = box
        lines.append(f"Area {x2 - x1 + 1}x{y2 - y1 + 1}x{z2 - z1 + 1} ({p['volume']:,} blocks) from {x1} {y1} {z1} "
                     f"to {x2} {y2} {z2}; saved for undo in {len(list(slices(*box)))} slice(s).")
        n = sum(len(fill_commands(p["dimension"], op)) for op in p["ops"] if "fill" in op)
        lines.append(f"{n} fill command(s), {sum(1 for o in p['ops'] if 'set' in o)} setblock(s), "
                     f"{sum(1 for o in p['ops'] if 'cmd' in o)} other command(s) (not undoable).")
    else:
        lines.append("No fill or set operations, so there is nothing to undo.")
    return "\n".join(lines)


def apply(plan, inst=None, timeout=90):
    try:
        p = parse_plan(plan)
    except PlanError as e:
        print(f"Can't build: {e}.")
        return 1
    dim, ops, box = p["dimension"], p["ops"], p["box"]
    if not box:
        print("The plan has no fill or set operations.")
        return 1
    x1, y1, z1, x2, y2, z2 = box
    w, h, d = x2 - x1 + 1, y2 - y1 + 1, z2 - z1 + 1
    rec = load_record(inst)
    sx, sz = reserve(rec, dim, w, d, inst)
    save_record(rec, inst)                       # the spot is never handed out twice, even if this build fails
    bid = max((b["id"] for b in rec["builds"]), default=0) + 1
    name = p["name"] or f"build {bid}"
    try:
        with _Loaded(dim, [(x1, z1, x2, z2), (sx, sz, sx + w - 1, sz + d - 1)], inst):
            if not (wait_loaded(dim, x1, y1, z1, x2, z2, timeout, inst)
                    and wait_loaded(dim, sx, y1, sz, sx + w - 1, sz + d - 1, timeout, inst)):
                print("The build area or the undo storage didn't load in time; nothing was changed.")
                return 1
            errs = copy_area(dim, box, (sx, y1, sz), inst)
            if errs:
                print("Couldn't save the undo copy, so nothing was built:\n" + "\n".join(errs[:5]))
                return 1
            rec["builds"].append({"id": bid, "name": name, "dimension": dim, "box": list(box), "store": [sx, y1, sz],
                                  "time": time.strftime("%Y-%m-%d %H:%M"), "undone": False, "done": False})
            save_record(rec, inst)
            placed, problems = 0, []
            for op in ops:
                if "fill" in op:
                    for c in fill_commands(dim, op):
                        out = _do(c, inst=inst)[0]
                        if "successfully" in out.lower():
                            placed += int("".join(ch for ch in out.split("filled")[-1] if ch.isdigit()) or 0)
                        elif "no blocks were filled" not in out.lower():
                            problems.append(f"fill {op['fill']}: {out}")
                elif "set" in op:
                    q = op["set"]
                    out = _do(f"execute in {dim} run setblock {q[0]} {q[1]} {q[2]} {op['block']} replace", inst=inst)[0]
                    if "changed the block" in out.lower():
                        placed += 1
                    elif "could not set the block" not in out.lower():
                        problems.append(f"set {q}: {out}")
                else:
                    out = _do(f"execute in {dim} run {op['cmd']}", inst=inst)[0]
                    if any(x in out.lower() for x in ("unknown", "incorrect", "error", "expected")):
                        problems.append(f"cmd {op['cmd']}: {out}")
            rec["builds"][-1]["done"] = True
            save_record(rec, inst)
    except (OSError, rcon.RconError) as e:
        print(f"The server stopped answering during the build: {e}. "
              + ("The undo copy was saved: steward build undo puts the area back."
                 if rec["builds"] and rec["builds"][-1]["id"] == bid else "Nothing was changed."))
        return 1
    print(f"Build {bid} ({name}) done: {placed} blocks changed in a {w}x{h}x{d} area at {x1} {y1} {z1}. "
          f"Undo with: steward build undo {bid}")
    if problems:
        print(f"{len(problems)} problem(s):\n" + "\n".join(problems[:10]))
    return 0


def undo(bid=None, inst=None, timeout=90):
    rec = load_record(inst)
    todo = [b for b in rec["builds"] if not b["undone"] and (bid is None or b["id"] == bid)]
    if not todo:
        print("Nothing to undo." if bid is None else f"No build {bid} to undo.")
        return 1
    b = todo[-1]
    dim, (x1, y1, z1, x2, y2, z2), (sx, sy, sz) = b["dimension"], b["box"], b["store"]
    w, d = x2 - x1 + 1, z2 - z1 + 1
    try:
        with _Loaded(dim, [(x1, z1, x2, z2), (sx, sz, sx + w - 1, sz + d - 1)], inst):
            if not (wait_loaded(dim, x1, y1, z1, x2, z2, timeout, inst)
                    and wait_loaded(dim, sx, sy, sz, sx + w - 1, sz + d - 1, timeout, inst)):
                print("The areas didn't load in time; nothing was changed.")
                return 1
            errs = copy_area(dim, (sx, sy, sz, sx + w - 1, sy + (y2 - y1), sz + d - 1), (x1, y1, z1), inst)
            if errs:
                print("Undo had problems:\n" + "\n".join(errs[:5]))
                return 1
    except (OSError, rcon.RconError) as e:
        print(f"The server stopped answering during the undo: {e}. Try again once it's back.")
        return 1
    b["undone"] = True
    save_record(rec, inst)
    print(f"Build {b['id']} ({b['name']}) undone: the area is back to how it was.")
    return 0


def main(a):
    if not a or a[0] not in ("apply", "undo", "list", "check"):
        print(__doc__)
        return 1
    if a[0] in ("apply", "check"):
        if len(a) < 2:
            print(f"steward build {a[0]} PLAN.json")
            return 1
        try:
            p = parse_plan(a[1])
        except PlanError as e:
            print(f"The plan has a problem: {e}.")
            return 1
        from steward import runctx
        why = plan_refusal(p, runctx.current().role)
        if why:
            print(f"Not allowed: {why}.")
            return 3
        if a[0] == "check":
            print(describe(p))
            return 0
        return apply(p)
    if a[0] == "undo":
        try:
            return undo(int(a[1]) if len(a) > 1 else None)
        except ValueError:
            print("steward build undo [ID], where ID is a number from steward build list")
            return 1
    builds = load_record()["builds"][-15:]
    if not builds:
        print("No builds yet.")
    for b in builds:
        state = " [undone]" if b["undone"] else "" if b.get("done", True) else " [interrupted]"
        print(f"{b['id']}: {b['name']} ({b['dimension']} {b['box']}) {b['time']}{state}")
    return 0
