"""Builds where every item comes from: loot tables (chests in structures, mob drops, block drops, fishing,
archaeology, bartering), the loot modifiers mods use to add items to them, and ore generation.

    steward knowledge build         (runs this too; it reads the same cached jars)

Reads, in the order the game applies them: vanilla's data (the server jar), the loader's jar, every mod jar, then
the pack's own overrides in kubejs/data and the world's datapacks. Writes loot.json and ores.json into the
knowledge folder, which loot.py searches.
"""
from collections import defaultdict

from steward.knowledge import common


def collect(units):
    files = {}           # (kind, "ns:path") -> json
    gl_mods = []         # active global loot modifiers, in order
    for u in units:
        for replace, entries in u["glm"]:
            if replace:
                gl_mods = []
            gl_mods += entries
        files.update(u["loot"])
    return files, list(dict.fromkeys(gl_mods))


# ---------- loot tables ----------
def number(v):
    """(min, max) for a number provider."""
    if isinstance(v, (int, float)):
        return v, v
    if isinstance(v, dict):
        if "min" in v or "max" in v:
            return number(v.get("min", 0))[0], number(v.get("max", 0))[1]
        if str(v.get("type", "")).endswith("binomial"):
            return 0, number(v.get("n", 1))[1]
        if "value" in v:
            return number(v["value"])
    return 1, 1


def chance_of(c, chance):
    """Applies a loot condition's chance. Mods write it many ways (chance, probability, default_probability);
    when it comes from a config file instead, the chance becomes unknown (-1)."""
    if chance < 0:
        return chance
    name = str(c.get("condition", ""))
    for k in ("chance", "probability", "default_probability", "base_chance"):
        if isinstance(c.get(k), (int, float, dict)):
            return chance * float(number(c[k])[1])
    if "chance" in name or "config" in name:
        return -1.0
    return chance


def table_items(t):
    """[(item or #tag, chance per roll, rolls (min,max), count (min,max), needs_player_kill)], [referenced tables]"""
    items, refs = [], []
    for pool in t.get("pools", []) if isinstance(t, dict) else []:
        if not isinstance(pool, dict):
            continue
        rolls = number(pool.get("rolls", 1))
        pool_chance = 1.0
        player = False
        for c in pool.get("conditions", []) or []:
            if isinstance(c, dict):
                pool_chance = chance_of(c, pool_chance)
                if "killed_by_player" in str(c.get("condition", "")):
                    player = True
        entries = [e for e in pool.get("entries", []) or [] if isinstance(e, dict)]
        total = sum(e.get("weight", 1) for e in entries)

        def walk(e, share):
            if not isinstance(e, dict):
                return
            ty = str(e.get("type", ""))
            if ty.endswith(("alternatives", "group", "sequence")):
                for ch in e.get("children", []) or []:
                    walk(ch, share)
                return
            chance = share * pool_chance
            for c in e.get("conditions", []) or []:
                if isinstance(c, dict):
                    chance = chance_of(c, chance)
            count = (1, 1)
            for f in e.get("functions", []) or []:
                if isinstance(f, dict) and str(f.get("function", "")).endswith("set_count"):
                    count = number(f.get("count", 1))
            if ty.endswith(":item") or ty == "item":
                items.append((e.get("name"), chance, rolls, count, player))
            elif ty.endswith(":tag") or ty == "tag":
                items.append(("#" + str(e.get("name")), chance, rolls, count, player))
            elif ty.endswith("loot_table"):
                v = e.get("value", e.get("name"))
                if isinstance(v, str):
                    refs.append((v, chance, rolls))
                elif isinstance(v, dict):
                    sub_items, sub_refs = table_items(v)
                    items.extend(sub_items)
                    refs.extend(sub_refs)
        for e in entries:
            walk(e, e.get("weight", 1) / total if total else 1)
    return items, refs


def modifier_effects(d, known_items):
    """What a loot modifier adds and where: ([target tables], [items], [loot tables it rolls])."""
    targets, items, tables = [], [], []

    def walk(o, key="", in_cond=False):
        if isinstance(o, dict):
            for k, v in o.items():
                walk(v, k, in_cond or k == "conditions")
        elif isinstance(o, list):
            for v in o:
                walk(v, key, in_cond)
        elif isinstance(o, str):
            if in_cond and key in ("loot_table_id", "table_id", "id") and ":" in o:
                targets.append(o)
            elif not in_cond and ":" in o:
                if key in ("loot_table", "lootTable", "table", "value") and o not in known_items:
                    tables.append(o)
                elif o in known_items or o.startswith("#"):
                    items.append(o)
    walk(d)
    return targets, items, tables


def kind_of(table):
    path = table.split(":", 1)[-1]
    for prefix, word in (("chests/", "chest"), ("entities/", "mob drop"), ("blocks/", "block drop"),
                         ("gameplay/fishing", "fishing"), ("archaeology/", "archaeology"), ("gameplay/", "gameplay"),
                         ("shearing/", "shearing"), ("equipment/", "mob equipment"), ("pots/", "decorated pot"),
                         ("spawners/", "trial spawner"), ("dispensers/", "dispenser")):
        if prefix in path:
            return word
    if any(w in path for w in ("chest", "structures/", "structure/", "treasure", "vault", "cache", "loot/")):
        return "chest"
    return "other"


# ---------- ore generation ----------
def feature_targets(cf):
    cfg = cf.get("config", {}) if isinstance(cf, dict) else {}
    out = []

    def walk(o):
        if isinstance(o, dict):
            st = o.get("state")
            if isinstance(st, dict) and isinstance(st.get("Name"), str):
                out.append(st["Name"])
            for v in o.values():
                walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)
    walk(cfg.get("targets", cfg) if isinstance(cfg, dict) else cfg)
    return sorted(set(out)), cfg.get("size") if isinstance(cfg, dict) else None


def anchor(a):
    if not isinstance(a, dict):
        return str(a)
    if "absolute" in a:
        return f"y {a['absolute']}"
    if "above_bottom" in a:
        return f"{a['above_bottom']} above the bottom"
    if "below_top" in a:
        return f"{a['below_top']} below the top"
    return str(a)


def placement_text(pf):
    bits = []
    for p in pf.get("placement", []) if isinstance(pf, dict) else []:
        if not isinstance(p, dict):
            continue
        ty = str(p.get("type", ""))
        if ty.endswith("height_range"):
            h = p.get("height", {}) if isinstance(p.get("height"), dict) else {}
            shape = str(h.get("type", "")).split(":")[-1]
            lo, hi = anchor(h.get("min_inclusive")), anchor(h.get("max_inclusive"))
            bits.append(f"heights {lo} to {hi}" + (" (most in the middle)" if shape == "trapezoid" else ""))
        elif ty.endswith(":count") or ty == "count":
            lo, hi = number(p.get("count", 1))
            bits.append(f"{lo:g} per chunk" if lo == hi else f"{lo:g} to {hi:g} per chunk")
        elif ty.endswith("rarity_filter"):
            bits.append(f"in 1 of {p.get('chance')} chunks")
    return ", ".join(bits)


def build(inst=None, units=None, known_items=None, log=print):
    """Writes loot.json and ores.json. units and known_items come from build.py; alone it reads them itself."""
    inst = inst or common.active()
    if units is None:
        from steward.knowledge import jars
        units, _ = jars.load_all(inst, log)
    if known_items is None:
        known_items = set()
        try:
            with open(common.kb("items.tsv", inst=inst), encoding="utf-8") as f:
                known_items = {line.split("\t")[0] for line in f}
        except OSError:
            pass
    files, active = collect(units)
    tables = {}
    for (kind, tid), d in files.items():
        if kind == "loot_table":
            items, refs = table_items(d)
            if items or refs:
                tables[tid] = {"kind": kind_of(tid), "items": items, "refs": refs}
    modifiers = []
    for mid in active:
        d = files.get(("loot_modifiers", mid))
        if not isinstance(d, dict):
            continue
        targets, items, tabs = modifier_effects(d, known_items)
        if targets and (items or tabs):
            modifiers.append({"id": mid, "targets": targets, "items": sorted(set(items)), "tables": sorted(set(tabs))})
    # ore generation: placed feature -> configured feature -> blocks, with heights and the biomes that use it
    biomes_for = defaultdict(set)
    for (kind, bid), d in files.items():
        if kind == "worldgen/biome" and isinstance(d, dict):
            for step in d.get("features", []) or []:
                for f in step if isinstance(step, list) else []:
                    if isinstance(f, str):
                        biomes_for[f].add(bid)
        elif kind.endswith("biome_modifier") and isinstance(d, dict) and "add_features" in str(d.get("type", "")):
            feats = d.get("features")
            feats = [feats] if isinstance(feats, str) else feats if isinstance(feats, list) else []
            where = d.get("biomes")
            where = where if isinstance(where, str) else ", ".join(map(str, where)) if isinstance(where, list) else "?"
            for f in feats:
                if isinstance(f, str):
                    biomes_for[f].add(where)
    ores = defaultdict(list)
    for (kind, pid), d in files.items():
        if kind != "worldgen/placed_feature" or not isinstance(d, dict):
            continue
        feat = d.get("feature")
        cf = files.get(("worldgen/configured_feature", feat)) if isinstance(feat, str) else feat
        if not isinstance(cf, dict):
            continue
        ty = str(cf.get("type", ""))
        if not any(w in ty for w in ("ore", "geode", "replace", "scatter")):
            continue
        blocks, size = feature_targets(cf)
        where = sorted(biomes_for.get(pid, []))
        for b in blocks:
            ores[b].append({"feature": pid, "type": ty.split(":")[-1], "size": size, "placement": placement_text(d),
                            "biomes": where[:8], "biome_count": len(where)})
    common.write_json(common.kb("loot.json", inst=inst), {"tables": tables, "modifiers": modifiers})
    common.write_json(common.kb("ores.json", inst=inst), ores)
    return {"loot_tables": len(tables), "loot_modifiers": len(modifiers), "ore_blocks": len(ores)}
