"""Where items come from in this pack: structure chests, mob drops, block drops, fishing, archaeology,
bartering (loot tables and the loot modifiers mods use to add to them), and where ores generate.

    steward loot where ITEM       every way to find ITEM without crafting it, likeliest first
    steward loot ore BLOCK        where and how deep an ore (or geode, or any placed block) generates
    steward loot table WORDS      what a loot table holds (e.g. "village weaponsmith", "wither")

Built by steward knowledge build into the knowledge folder's loot.json and ores.json.
"""
import json
import pickle
from collections import defaultdict

from steward.knowledge import common
from steward.knowledge import recipes as R
from steward import fsutil


def _missing():
    return "No loot data yet: run steward knowledge build."


def load():
    loot = common.kb("loot.json")
    src = common.stamp(loot)
    if src is None:
        return None
    cache = common.kb("loot_index.pickle")
    try:
        with open(cache, "rb") as f:
            d = pickle.load(f)
        if d["src"] == src:
            return d
    except (OSError, EOFError, KeyError, pickle.PickleError, AttributeError, ValueError):
        pass
    with open(loot, encoding="utf-8") as f:
        raw = json.load(f)
    tables, mods = raw["tables"], raw["modifiers"]
    holds = defaultdict(list)          # item or #tag -> [(table, chance, rolls, count, player)]
    for tid, t in tables.items():
        for it, chance, rolls, count, player in t["items"]:
            holds[it].append((tid, chance, rolls, count, player))
    used_by = defaultdict(dict)        # table -> {table that rolls it: chance it gets rolled}
    for tid, t in tables.items():
        for r in t["refs"]:
            ref, chance, rolls = r if isinstance(r, list) else (r, 1, (1, 1))
            c = per_chest(chance, rolls) if chance >= 0 else -1.0
            used_by[ref][tid] = c if tid not in used_by[ref] else max(used_by[ref][tid], c)
    added = defaultdict(list)          # item -> [(target table, modifier)]
    for m in mods:
        for target in m["targets"]:
            for it in m["items"]:
                added[it].append((target, m["id"]))
            for tab in m["tables"]:
                used_by[tab][target] = 1.0
    d = {"src": src, "tables": tables, "holds": dict(holds), "used_by": dict(used_by), "added": dict(added)}
    with open(cache + ".tmp", "wb") as f:
        pickle.dump(d, f, protocol=pickle.HIGHEST_PROTOCOL)
    fsutil.replace(cache + ".tmp", cache)
    return d


def pretty_table(tid):
    ns, path = tid.split(":", 1) if ":" in tid else ("minecraft", tid)
    for p in ("chests/", "entities/", "blocks/", "gameplay/", "archaeology/", "equipment/", "shearing/"):
        if path.startswith(p):
            path = path[len(p):]
    words = path.replace("/", " ").replace("_", " ")
    return words if ns == "minecraft" else f"{words} ({ns})"


def per_chest(chance, rolls):
    """Chance the item shows up at least once, given the chance per roll and the number of rolls."""
    lo, hi = rolls
    avg = max((lo + hi) / 2, 1) if isinstance(lo, (int, float)) else 1
    return 1 - (1 - min(max(chance, 0), 1)) ** avg


ORDER = ["chest", "mob drop", "archaeology", "fishing", "gameplay", "trial spawner", "decorated pot",
         "shearing", "mob equipment", "block drop", "other", "dispenser"]


def cmd_where(text):
    d = load()
    if d is None:
        return _missing()
    ids = [i for i in R.resolve(text) if not i.startswith("#")]
    if not ids:
        return f"No item called {text!r}."
    refs = set(ids)
    for i in ids:
        refs |= {"#" + t for t in R.data()["item_tags"].get(i, [])}
    found = {}           # table -> (chance, count, player, via)
    middle = set()       # tables that only pass the item on to others

    def add(tid, chance, count, player, via, depth=0):
        if depth > 5:
            return
        old = found.get(tid)
        if not old or (old[0] >= 0 and (chance < 0 or old[0] < chance)):
            found[tid] = (chance, count, player, via)
        parents = d["used_by"].get(tid, {})
        if parents:
            middle.add(tid)
        for parent, roll in parents.items():
            add(parent, chance * roll if chance >= 0 and roll >= 0 else -1.0, count, player, via, depth + 1)

    for ref in refs:
        for tid, chance, rolls, count, player in d["holds"].get(ref, []):
            add(tid, per_chest(chance, rolls), count, player, "")
        for target, mod in d["added"].get(ref, []):
            add(target, -1, (1, 1), False, f"added by {mod.split(':')[0]}")
    name = R.names().get(ids[0], ids[0])
    for tid in middle:      # helper tables and the "inject" tables mods add: show where they end up instead
        if d["tables"].get(tid, {}).get("kind") == "other" or "inject" in tid:
            found.pop(tid, None)
    out = []
    if name.lower() != text.lower().strip() and ":" not in text:
        out.append(f"(No item is called exactly {text!r}; the closest is {name}.)")
    if not found:
        out.append(f"No loot table gives {name}: it's crafted, made in a machine, or comes from a mod mechanic. "
                   f"Check steward recipes make, or steward loot ore if it's a block that generates.")
        return "\n".join(out)
    groups = defaultdict(list)
    for tid, (chance, count, player, via) in found.items():
        kind = d["tables"].get(tid, {}).get("kind") or ("chest" if "chests/" in tid else "other")
        groups[kind].append((chance, tid, count, player, via))
    out.append(f"Where to find {name} ({', '.join(ids[:3])}):")
    for kind in sorted(groups, key=lambda k: ORDER.index(k) if k in ORDER else 99):
        rows = sorted(groups[kind], key=lambda r: -r[0])
        bits = []
        for chance, tid, count, player, via in rows[:12]:
            c = f"{chance * 100:.0f}%" if chance >= 0.01 else ("under 1%" if chance >= 0 else "chance set by the mod")
            n = f", {count[0]:g}-{count[1]:g} at a time" if count and count[1] > 1 else ""
            bits.append(f"{pretty_table(tid)} ({c}{n}{', killed by a player' if player else ''}"
                        f"{', ' + via if via else ''})")
        more = f" and {len(rows) - 12} more" if len(rows) > 12 else ""
        out.append(f"- {kind}: " + "; ".join(bits) + more)
    return "\n".join(out)


def cmd_ore(text):
    ores = common.read_json(common.kb("ores.json"))
    if ores is None:
        return _missing()
    ids = [i for i in R.resolve(text) if i in ores] or [k for k in ores if text.lower().replace(" ", "_") in k]
    if not ids:
        return f"Nothing called {text!r} generates as an ore or placed feature in this pack."
    out = []
    for i in ids[:4]:
        out.append(f"{R.names().get(i, i)} ({i}):")
        for f in ores[i]:
            where = ", ".join(f["biomes"]) or "no biome lists it (may be unused)"
            if f["biome_count"] > len(f["biomes"]):
                where += f" and {f['biome_count'] - len(f['biomes'])} more"
            out.append(f"- {f['feature']}: {f['placement'] or 'placement not listed'}; vein size {f['size']}; "
                       f"in {where}")
    return "\n".join(out)


def cmd_table(words):
    d = load()
    if d is None:
        return _missing()
    w = [x.lower() for x in words]
    hits = [t for t in d["tables"] if all(x in t.lower() for x in w)]
    if not hits:
        return "No loot table matches that."
    out = []
    for tid in sorted(hits, key=len)[:3]:
        t = d["tables"][tid]
        out.append(f"{tid} ({t['kind']}):")
        for it, chance, rolls, count, player in sorted(t["items"], key=lambda x: -x[1])[:30]:
            out.append(f"  {R.names().get(it, it)}: {per_chest(chance, rolls) * 100:.0f}% per roll set"
                       + (f", {count[0]:g}-{count[1]:g}" if count[1] > 1 else ""))
        if t["refs"]:
            out.append("  also rolls: " + ", ".join(r[0] if isinstance(r, list) else str(r) for r in t["refs"]))
    if len(hits) > 3:
        out.append(f"... {len(hits) - 3} more tables match.")
    return "\n".join(out)


def main(a):
    common.stdout_utf8()
    a = list(a)
    if a[:1] == ["where"] and len(a) > 1:
        print(cmd_where(" ".join(a[1:])))
    elif a[:1] == ["ore"] and len(a) > 1:
        print(cmd_ore(" ".join(a[1:])))
    elif a[:1] == ["table"] and len(a) > 1:
        print(cmd_table(a[1:]))
    else:
        print(__doc__)
        return 0 if not a else 2
    return 0
