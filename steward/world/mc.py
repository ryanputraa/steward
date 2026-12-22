"""Live player info from the running server, over RCON.

    steward mc where NAME              dimension, position and which way they face
    steward mc inv NAME [--ender]      inventory, armor, offhand (and ender chest)
    steward mc held NAME               what they hold in their main hand
    steward mc online                  who's online
    steward mc recipe ITEM [N]         recipes that make ITEM (same as steward recipes make)
    steward mc uses ITEM [N]           recipes that use ITEM (same as steward recipes uses)

Only works for players who are online; for everyone else use steward players.

In code:
    mc.data(name, path)          one path of a player's entity data, parsed from SNBT (None when offline)
    mc.player_context(name)      a few lines about a player for Claude's context ("" on any failure)
"""
import json

from steward import rcon
from steward.world import nbt

DATA_MARK = "has the following entity data:"
SLOTS = {100: "boots", 101: "leggings", 102: "chestplate", 103: "helmet", -106: "offhand", 150: "offhand"}


def _parse_data(out):
    if not out or DATA_MARK not in out:
        return None
    try:
        return nbt.snbt(out.split(DATA_MARK, 1)[1].strip())
    except (IndexError, ValueError):
        return None


def data(name, path, inst=None):
    """One path of a player's entity data (Pos, Dimension, Inventory...), or None if they aren't online or the
    path isn't there. RCON errors are raised."""
    return _parse_data(rcon.run(f"data get entity {name} {path}", inst))


def data_many(name, paths, inst=None):
    """{path: value} for several paths over one short RCON connection (values None where missing)."""
    outs = rcon.run_many([f"data get entity {name} {p}" for p in paths], inst)
    return {p: _parse_data(o) for p, o in zip(paths, outs)}


def nice(iid):
    try:
        from steward.knowledge import items
        n = (items.names() or {}).get(iid)
        if n:
            return n
    except Exception:
        pass
    return str(iid)


def _plain(c):
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return "".join(_plain(x) for x in c)
    if isinstance(c, dict):
        return str(c.get("text", "")) + "".join(_plain(x) for x in c.get("extra", []))
    return ""


def custom_name(comps):
    custom = comps.get("minecraft:custom_name")
    if isinstance(custom, str) and custom[:1] in "{[\"":
        # an anvil or styled name is a JSON text component up to 1.21.4: {"text":"Embered ","extra":["Cuirass"]}
        try:
            custom = _plain(json.loads(custom)).strip() or custom
        except ValueError:
            pass
    elif isinstance(custom, (dict, list)):
        custom = _plain(custom).strip()
    return custom or ""


def item_line(it):
    iid = it.get("id", "?")
    count = it.get("count", it.get("Count", 1))
    comps = it.get("components") or {}
    if not isinstance(comps, dict):
        comps = {}
    extra = []
    custom = custom_name(comps)
    if custom:
        extra.append(f"named {custom}")
    ench = comps.get("minecraft:enchantments") or {}
    levels = ench.get("levels", ench) if isinstance(ench, dict) else {}
    if not levels and isinstance(it.get("tag"), dict):                    # before 1.20.5
        levels = {e.get("id", "?"): e.get("lvl", "?") for e in it["tag"].get("Enchantments") or []
                  if isinstance(e, dict)}
    if levels:
        extra.append("enchanted: " + ", ".join(f"{str(k).split(':')[-1]} {v}" for k, v in levels.items()))
    dmg = comps.get("minecraft:damage")
    if dmg:
        extra.append(f"damage {dmg}")
    name = nice(iid)
    label = f"{name} ({iid})" if name != iid else iid
    return f"{count} x {label}" + (f" ({'; '.join(extra)})" if extra else "")


def facing(yaw):
    return ["south (+Z)", "west (-X)", "north (-Z)", "east (+X)"][int(((yaw % 360 + 45) % 360) // 90)]


def cmd_where(name, inst=None):
    d = data_many(name, ["Pos", "Rotation", "Dimension"], inst)
    pos, rot, dim = d["Pos"], d["Rotation"], d["Dimension"]
    if pos is None:
        return f"{name} isn't online."
    yaw = (rot[0] % 360) if rot else 0
    pitch = rot[1] if rot and len(rot) > 1 else 0
    x, y, z = (int(v // 1) for v in pos)
    return f"{name} is in {dim} at {x} {y} {z}, facing {facing(yaw)} (yaw {yaw:.0f}, pitch {pitch:.0f})"


def _equipment(eq):
    """1.21.5+ keeps armor and offhand in an equipment compound."""
    out = []
    if isinstance(eq, dict):
        for slot in ("head", "chest", "legs", "feet", "offhand", "body", "saddle"):
            if isinstance(eq.get(slot), dict):
                out.append((slot, eq[slot]))
    return out


def cmd_inv(name, ender=False, inst=None):
    paths = ["Inventory", "equipment"] + (["EnderItems"] if ender else [])
    d = data_many(name, paths, inst)
    inv = d["Inventory"]
    if inv is None:
        return f"{name} isn't online."
    lines = []
    for it in sorted(inv, key=lambda i: i.get("Slot", 0)):
        s = it.get("Slot", 0)
        where = "hotbar" if 0 <= s <= 8 else "main" if 9 <= s <= 35 else SLOTS.get(s, f"slot {s}")
        lines.append(f"[{where} {s}] {item_line(it)}")
    for slot, it in _equipment(d.get("equipment")):
        lines.append(f"[{slot}] {item_line(it)}")
    if ender:
        for it in d.get("EnderItems") or []:
            lines.append(f"[ender chest {it.get('Slot', 0)}] {item_line(it)}")
    return "\n".join(lines) or f"{name}'s inventory is empty."


def held(name, inst=None, d=None):
    """The item in their main hand (a dict), {} for an empty hand, None if they aren't online."""
    d = d or data_many(name, ["SelectedItemSlot", "Inventory", "SelectedItem"], inst)
    if d.get("Inventory") is None:
        return None
    if isinstance(d.get("SelectedItem"), dict):
        return d["SelectedItem"]
    slot = d.get("SelectedItemSlot")
    for it in d.get("Inventory") or []:
        if it.get("Slot") == slot:
            return it
    return {}


def cmd_held(name, inst=None):
    it = held(name, inst)
    if it is None:
        return f"{name} isn't online."
    return f"{name} holds {item_line(it)}" if it else f"{name}'s main hand is empty."


def player_context(name, inst=None):
    """A few lines for Claude about an online player: where they are, what they hold, what they carry. Empty on
    any failure (offline, RCON off, odd data), so callers can always just include it."""
    try:
        d = data_many(name, ["Pos", "Dimension", "Rotation", "SelectedItemSlot", "Inventory", "SelectedItem",
                             "equipment"], inst)
        if d.get("Pos") is None:
            return ""
        x, y, z = (int(v // 1) for v in d["Pos"])
        rot = d.get("Rotation") or [0, 0]
        lines = [f"{name} is in {d.get('Dimension') or '?'} at {x} {y} {z}, facing {facing(rot[0])}."]
        it = held(name, inst, d)
        lines.append(f"Holding: {item_line(it)}." if it else "Holding: nothing.")
        inv = [i for i in d.get("Inventory") or [] if isinstance(i, dict)]
        armor = [i for i in inv if i.get("Slot") in (100, 101, 102, 103)] + [i for _, i in _equipment(d.get("equipment"))]
        if armor:
            lines.append("Wearing/offhand: " + "; ".join(item_line(i) for i in armor) + ".")
        rest = [i for i in inv if 0 <= i.get("Slot", -1) <= 35]
        if rest:
            totals = {}
            for i in rest:
                iid = i.get("id", "?")
                totals[iid] = totals.get(iid, 0) + int(i.get("count", i.get("Count", 1)) or 1)
            top = sorted(totals.items(), key=lambda kv: -kv[1])[:20]
            lines.append(f"Inventory ({len(rest)} of 36 slots used): " +
                         ", ".join(f"{n} {nice(k)}" for k, n in top) + (" ..." if len(totals) > 20 else "") + ".")
        else:
            lines.append("Inventory: empty.")
        return "\n".join(lines)
    except Exception:
        return ""


def main(a):
    if not a:
        print(__doc__)
        return 1
    cmd = a[0]
    try:
        if cmd == "where" and len(a) > 1:
            print(cmd_where(a[1]))
        elif cmd == "inv" and len(a) > 1:
            print(cmd_inv(a[1], ender="--ender" in a))
        elif cmd == "held" and len(a) > 1:
            print(cmd_held(a[1]))
        elif cmd in ("recipe", "uses"):
            try:
                from steward.knowledge import recipes
            except ImportError:
                print("Recipes aren't available yet (the pack knowledge hasn't been built).")
                return 1
            return recipes.main(["make" if cmd == "recipe" else "uses"] + a[1:]) or 0
        elif cmd == "online":
            print(rcon.run("list"))
        else:
            print(__doc__)
            return 1
    except (OSError, rcon.RconError) as e:
        print(f"The server didn't answer over RCON: {e}")
        return 1
    return 0
