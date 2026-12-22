"""Everything about the players, online or not, from their saves.

    steward players list                  everyone who has played: online or last seen, playtime, where
    steward players info NAME             where they are or were, spawn and bed, last death, health, XP, playtime,
                                          deaths, kills, distance travelled, what they mine most
    steward players inv NAME [--ender]    inventory (and ender chest), also for offline players
    steward players stats NAME [WORD]     their Minecraft statistics, filtered by WORD (e.g. diamond, kill)
    steward players advancements NAME     their latest advancements

Online players' position and inventory are live; the rest comes from the world's playerdata, stats and
advancements, which the server saves while they play and when they log out.
"""
import json
import os
import time

from steward import config
from steward.world import nbt


class Problem(Exception):
    pass


def _inst(inst=None):
    return inst or config.instance()


def nice(iid):
    try:
        from steward.knowledge import items
        n = (items.names() or {}).get(iid)
        if n:
            return n
    except Exception:
        pass
    return str(iid).split(":")[-1].replace("_", " ").title()


def _world_file(inst, kind, uuid, ext):
    """A player's file in one of the world's per-player folders (playerdata, stats, advancements), wherever this
    version keeps it."""
    world = _inst(inst).world_dir
    folders = {"playerdata": [("playerdata",), ("players", "data")],
               "stats": [("stats",), ("players", "stats")],
               "advancements": [("advancements",), ("players", "advancements")]}[kind]
    for sub in folders:
        p = os.path.join(world, *sub, uuid + ext)
        if os.path.exists(p):
            return p
    return None


def everyone(inst=None):
    """{lowercase name: (name, uuid)} for everyone with a save in this world."""
    inst = _inst(inst)
    out = {}
    try:
        cache = json.load(open(inst.path("usercache.json"), encoding="utf-8"))
    except (OSError, ValueError):
        cache = []
    for e in cache:
        if not isinstance(e, dict) or "uuid" not in e or "name" not in e:
            continue
        if _world_file(inst, "playerdata", e["uuid"], ".dat"):
            out.setdefault(e["name"].lower(), (e["name"], e["uuid"]))
    return out


def find(name, inst=None):
    p = everyone(inst).get(name.lower())
    if not p:
        raise Problem(f"No player called {name} has played here.")
    return p


def online(inst=None):
    try:
        from steward import rcon
        names = rcon.online_players(inst)
        return {n.lower() for n in names or []}
    except Exception:
        return set()


def save(uuid, keep=None, inst=None):
    return nbt.read_file(_world_file(inst, "playerdata", uuid, ".dat"), keep)


def stats(uuid, inst=None):
    p = _world_file(inst, "stats", uuid, ".json")
    try:
        return json.load(open(p, encoding="utf-8"))["stats"]
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def ago(t):
    s = time.time() - t
    if s < 120:
        return "just now"
    if s < 3600:
        return f"{s / 60:.0f} min ago"
    if s < 86400:
        return f"{s / 3600:.0f} h ago"
    return f"{s / 86400:.0f} days ago"


def hours(ticks):
    return f"{ticks / 72000:.1f} h"


def dim_name(d):
    if isinstance(d, int):        # before 1.16
        d = {0: "overworld", -1: "the_nether", 1: "the_end"}.get(d, d)
    return str(d).replace("minecraft:", "")


def pos(p):
    return " ".join(str(int(v // 1)) for v in p)


def _custom(st):
    c = st.get("minecraft:custom", {})
    if "minecraft:play_time" not in c and "minecraft:play_one_minute" in c:    # the name before 1.17
        c = dict(c, **{"minecraft:play_time": c["minecraft:play_one_minute"]})
    return c


def cmd_list(inst=None):
    on = online(inst)
    rows = []
    for key, (name, uuid) in everyone(inst).items():
        try:
            d = save(uuid, {"Pos", "Dimension"}, inst)
        except (OSError, ValueError):
            continue
        st = _custom(stats(uuid, inst))
        seen = os.path.getmtime(_world_file(inst, "playerdata", uuid, ".dat"))
        rows.append((key not in on, -seen, name, d, st, key in on))
    if not rows:
        print("Nobody has played on this server yet.")
        return 0
    for _, seen, name, d, st, is_on in sorted(rows):
        when = "online now" if is_on else f"last seen {ago(-seen)}"
        where = f"{'at' if is_on else 'logged out at'} {pos(d['Pos'])} in the {dim_name(d.get('Dimension'))}" \
            if d.get("Pos") else "position unknown"
        print(f"- {name}: {when}; {hours(st.get('minecraft:play_time', 0))} played; {where}; "
              f"{st.get('minecraft:deaths', 0)} deaths")
    return 0


def cmd_info(name, inst=None):
    name, uuid = find(name, inst)
    is_on = name.lower() in online(inst)
    d = save(uuid, None, inst)
    where, dim = d.get("Pos") or [0, 0, 0], d.get("Dimension")
    if is_on:
        try:
            from steward.world import mc
            live = mc.data_many(name, ["Pos", "Dimension"], inst)
            where, dim = live.get("Pos") or where, live.get("Dimension") or dim
        except Exception:
            pass
    seen = os.path.getmtime(_world_file(inst, "playerdata", uuid, ".dat"))
    st = stats(uuid, inst)
    c = _custom(st)
    print(f"{name} ({uuid}): {'online now' if is_on else 'offline, last seen ' + ago(seen)}")
    print(f"{'At' if is_on else 'Logged out at'} {pos(where)} in the {dim_name(dim)}.")
    if "SpawnX" in d:
        print(f"Respawn point (bed or anchor): {d['SpawnX']} {d['SpawnY']} {d['SpawnZ']} in the "
              f"{dim_name(d.get('SpawnDimension', 'minecraft:overworld'))}.")
    elif isinstance(d.get("respawn"), dict) and d["respawn"].get("pos") is not None:     # 1.21.5+
        r = d["respawn"]
        print(f"Respawn point (bed or anchor): {pos(r['pos'])} in the {dim_name(r.get('dimension', 'minecraft:overworld'))}.")
    ld = d.get("LastDeathLocation")
    if isinstance(ld, dict) and ld.get("pos") is not None:
        print(f"Last death: {pos(ld['pos'])} in the {dim_name(ld.get('dimension'))}"
              + (f", {hours(c['minecraft:time_since_death'])} of play ago" if c.get("minecraft:time_since_death") else "")
              + ".")
    # Epitaphs (and similar grave mods) keep grave positions in the player's attachments
    atts = d.get("neoforge:attachments") or d.get("ForgeCaps") or {}
    graves = ((atts.get("epitaphs:grave_locations") or {}).get("positions") or {}) if isinstance(atts, dict) else {}
    if isinstance(graves, dict) and graves:
        print("Graves: " + "; ".join(f"{pos(g['pos'])} in the {dim_name(g.get('dimension'))} from "
                                     f"{when[:16].replace('T', ' ')}"
                                     for when, g in sorted(graves.items()) if isinstance(g, dict) and 'pos' in g))
    print(f"Health {d.get('Health', 0):.0f}/20, food {d.get('foodLevel', 0)}/20, XP level {d.get('XpLevel', 0)}.")

    def km(k):
        return c.get(k, 0) / 100000
    print(f"Played {hours(c.get('minecraft:play_time', 0))}; {c.get('minecraft:deaths', 0)} deaths; "
          f"{c.get('minecraft:mob_kills', 0)} mobs and {c.get('minecraft:player_kills', 0)} players killed; walked "
          f"{km('minecraft:walk_one_cm') + km('minecraft:sprint_one_cm'):.1f} km, flew {km('minecraft:fly_one_cm'):.1f} km.")
    killed_by = st.get("minecraft:killed_by", {})
    if killed_by:
        print("Killed by: " + ", ".join(f"{nice(k)} x{v}" for k, v in sorted(killed_by.items(), key=lambda kv: -kv[1])))
    mined = st.get("minecraft:mined", {})
    if mined:
        print("Mined most: " + ", ".join(f"{v} {nice(k)}" for k, v in sorted(mined.items(), key=lambda kv: -kv[1])[:8]))
    crafted = {k: v for k, v in st.get("minecraft:crafted", {}).items() if k != "minecraft:air"}
    if crafted:
        print("Crafted most: " + ", ".join(f"{v} {nice(k)}" for k, v in sorted(crafted.items(), key=lambda kv: -kv[1])[:8]))
    return 0


def item_text(it):
    from steward.world.mc import custom_name
    n = it.get("count", it.get("Count", 1))
    comps = it.get("components") or {}
    if not isinstance(comps, dict):
        comps = {}
    extra = []
    cname = custom_name(comps)
    if cname:
        extra.append("named " + cname[:40])
    ench = comps.get("minecraft:enchantments") or {}
    levels = ench.get("levels", ench) if isinstance(ench, dict) else {}
    if levels:
        extra.append("enchanted: " + ", ".join(f"{str(k).split(':')[-1]} {v}" for k, v in levels.items()))
    return f"{n} {nice(it.get('id', '?'))}" + (f" ({'; '.join(extra)})" if extra else "")


def cmd_inv(name, ender=False, inst=None):
    name, uuid = find(name, inst)
    if name.lower() in online(inst):
        try:
            from steward.world import mc
            print(mc.cmd_inv(name, ender=ender, inst=inst))
            return 0
        except Exception:
            pass                                   # fall back to the save
    d = save(uuid, {"Inventory", "EnderItems", "equipment"}, inst)
    print(f"{name} is offline; from their last save:")
    for it in sorted(d.get("Inventory") or [], key=lambda i: i.get("Slot", 0)):
        print(f"[slot {it.get('Slot', '?')}] {item_text(it)}")
    eq = d.get("equipment")
    if isinstance(eq, dict):
        for slot, it in eq.items():
            if isinstance(it, dict):
                print(f"[{slot}] {item_text(it)}")
    if ender:
        print("Ender chest:")
        for it in d.get("EnderItems") or []:
            print(f"  {item_text(it)}")
    return 0


def cmd_stats(name, word="", inst=None):
    name, uuid = find(name, inst)
    st = stats(uuid, inst)
    w = word.lower()
    shown = False
    for group, vals in st.items():
        if not isinstance(vals, dict):
            continue
        hits = {k: v for k, v in vals.items() if not w or w in k.lower() or w in nice(k).lower() or w in group}
        if hits:
            shown = True
            print(f"{group.replace('minecraft:', '')}: " +
                  ", ".join(f"{nice(k)} {v}" for k, v in sorted(hits.items(), key=lambda kv: -kv[1])[:25]))
    if not shown:
        print(f"No statistics for {name}" + (f" matching {word!r}." if word else "."))
    return 0


def cmd_advancements(name, inst=None):
    name, uuid = find(name, inst)
    p = _world_file(inst, "advancements", uuid, ".json")
    try:
        adv = json.load(open(p, encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        print(f"{name} has no advancements yet.")
        return 0
    done = []
    for k, v in adv.items():
        if isinstance(v, dict) and v.get("done") and "recipe" not in k:
            t = max((str(c) for c in (v.get("criteria") or {}).values()), default="")
            done.append((t, k))
    done.sort(reverse=True)
    print(f"{name}: {len(done)} advancements (recipe unlocks left out). Latest:")
    for t, k in done[:15]:
        print(f"- {t[:16]}  {k}")
    return 0


def main(a):
    try:
        if a[:1] == ["list"]:
            return cmd_list()
        if a[:1] == ["info"] and len(a) > 1:
            return cmd_info(a[1])
        if a[:1] == ["inv"] and len(a) > 1:
            return cmd_inv(a[1], "--ender" in a)
        if a[:1] == ["stats"] and len(a) > 1:
            return cmd_stats(a[1], " ".join(a[2:]))
        if a[:1] == ["advancements"] and len(a) > 1:
            return cmd_advancements(a[1])
    except Problem as e:
        print(e)
        return 1
    print(__doc__)
    return 1
