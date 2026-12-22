"""This pack's real recipes, readable: what makes an item and what an item is used for, tags included.

    steward recipes make ITEM [N]     recipes that make ITEM
    steward recipes uses ITEM [N] [--kind WORD]
                                      recipes that take ITEM, directly or through a tag it's in; starts with every
                                      machine or method it goes into. --kind keeps only one
                                      (e.g. --kind cutting, --kind sequenced, --kind mekanism)
    steward recipes tag TAG           the items in a tag

ITEM can be an id (create:iron_sheet), a tag (#c:plates/iron) or an English name (iron plate). The recipes and tags
come from the companion mod's dump (the server's real ones, after every script), written on start and on /reload;
without the mod, from the jars (steward knowledge build). They're indexed on first use after they change.
"""
import os
import pickle
import re
from collections import defaultdict

from steward.knowledge import common, items
from steward import fsutil

OUT_WORDS = ("result", "output", "product")
SKIP_KEYS = {"type", "group", "category", "neoforge:conditions", "forge:conditions", "fabric:load_conditions",
             "conditions", "pattern", "show_notification", "transitional_item", "sound", "texture",
             "processing_time", "processingTime", "duration", "energy", "eu", "time", "cookingtime", "experience",
             "id_suffix", "subtracted"}
REF = re.compile(r"^#?[a-z0-9_.-]+:[a-z0-9_/.-]+$")


# ---------- where the recipes are ----------
def source(inst=None):
    """{"recipes": path or None, "tags": path or None, "dump": True when the recipes are the companion mod's}"""
    inst = inst or common.active()
    dr, dt = os.path.join(inst.dumps_dir, "recipes.json"), os.path.join(inst.dumps_dir, "item_tags.json")
    jr, jt = common.kb("recipes_from_jars.json", inst=inst), common.kb("item_tags_from_jars.json", inst=inst)
    rec = dr if os.path.isfile(dr) else jr if os.path.isfile(jr) else None
    tags = dt if os.path.isfile(dt) else jt if os.path.isfile(jt) else None
    return {"recipes": rec, "tags": tags, "dump": rec == dr}


# ---------- reading one recipe ----------
def leaf(d):
    """An ingredient or result written as a dict, as (ref, count, chance), or None."""
    for key, prefix in (("item", ""), ("tag", "#"), ("fluid", ""), ("fluid_tag", "#"), ("fluidTag", "#")):
        v = d.get(key)
        if isinstance(v, str):
            return prefix + v.lstrip("#") if prefix else v, d.get("count", d.get("amount", d.get("Count", 1))), \
                d.get("chance", d.get("probability"))
        if isinstance(v, dict) and key == "item" and isinstance(v.get("id"), str):
            return v["id"], v.get("count", d.get("count", 1)), d.get("chance")
    v = d.get("id")
    if isinstance(v, str) and ":" in v:
        return v, d.get("count", d.get("amount", 1)), d.get("chance", d.get("probability"))
    return None


def parse(rec):
    ins, outs, steps = [], [], []
    trans = rec.get("transitional_item")
    trans = trans.get("id", trans.get("item")) if isinstance(trans, dict) else trans

    def walk(o, out, key=""):
        if isinstance(o, dict):
            got = leaf(o)
            if got:
                (outs if out else ins).append(got)
                return
            for k, v in o.items():
                if k in SKIP_KEYS:
                    continue
                if k == "sequence" and isinstance(v, list):
                    for s in v:
                        if isinstance(s, dict) and s.get("type"):
                            extra = s.get("ingredients", [])[1:] if isinstance(s.get("ingredients"), list) else []
                            steps.append(str(s["type"]).split(":")[-1].replace("_", " "))
                            for x in extra:
                                walk(x, False, "ingredient")
                    continue
                walk(v, out or any(w in k.lower() for w in OUT_WORDS), k)
        elif isinstance(o, list):
            for v in o:
                walk(v, out, key)
        elif isinstance(o, str) and REF.match(o) and key not in SKIP_KEYS and \
                any(w in key.lower() for w in ("ingredient", "input", "item", "base", "addition", "template",
                                               "catalyst", "result", "output", "key", "tag")):
            (outs if out else ins).append((o, 1, None))

    if str(rec.get("type", "")).endswith("crafting_shaped") and isinstance(rec.get("key"), dict):
        pattern = "".join(rec.get("pattern") or [])
        for ch, ing in rec["key"].items():
            n = pattern.count(ch) or 1
            before = len(ins)
            walk(ing, False, "ingredient")
            ins[before:] = [(r, n, c) for r, _, c in ins[before:]]
        walk({k: v for k, v in rec.items() if k not in ("key", "pattern")}, False)
    else:
        walk(rec, False)
    if trans:
        ins = [i for i in ins if i[0] != trans]
        outs = [o for o in outs if o[0] != trans]
    return ins, outs, steps


def first_ref(ing):
    """The item or #tag that stands for an ingredient, through NeoForge's compound ingredients
    (difference keeps its base, compound and intersection their first part)."""
    if isinstance(ing, list):
        return first_ref(ing[0]) if ing else None
    if isinstance(ing, str):
        return ing if REF.match(ing) else None
    if isinstance(ing, dict):
        lf = leaf(ing)
        if lf and not str(ing.get("type", "")).startswith("neoforge:"):
            return lf[0]
        for k in ("base", "children", "ingredients", "ingredient", "items"):
            if k in ing:
                r = first_ref(ing[k])
                if r:
                    return r
        return lf[0] if lf else None
    return None


# ---------- the index ----------
def _src_key(src):
    return (src["recipes"], common.stamp(src["recipes"]) if src["recipes"] else None,
            src["tags"], common.stamp(src["tags"]) if src["tags"] else None)


def build(src=None):
    src = src or source()
    recipes = (common.read_json(src["recipes"], {}) or {}).get("recipes", []) if src["recipes"] else []
    tags = (common.read_json(src["tags"], {}) or {}) if src["tags"] else {}
    rows, made_by, used_in, layout = [], defaultdict(list), defaultdict(list), {}
    for r in recipes:
        rec = r.get("recipe") or {}
        if not isinstance(rec, dict):
            continue
        try:
            ins, outs, steps = parse(rec)
        except RecursionError:
            continue
        i = len(rows)
        rows.append((r.get("id", "?"), str(rec.get("type", "?")), ins, outs, steps, rec.get("loops")))
        # shaped recipes keep their grid, for the recipe card chat.py draws
        if isinstance(rec.get("pattern"), list) and isinstance(rec.get("key"), dict):
            keys = {}
            for ch, ing in rec["key"].items():
                ref = first_ref(ing)
                if ref:
                    keys[ch] = ref
            layout[i] = ([str(row) for row in rec["pattern"]], keys)
        for ref, *_ in outs:
            made_by[ref].append(i)
        for ref in {x[0] for x in ins}:
            used_in[ref].append(i)
    item_tags = defaultdict(list)
    for tag, ids in tags.items():
        for iid in ids if isinstance(ids, list) else []:
            item_tags[iid].append(tag)
    data = {"rows": rows, "made_by": dict(made_by), "used_in": dict(used_in), "tags": tags, "layout": layout,
            "item_tags": dict(item_tags), "src": _src_key(src), "dump": src["dump"]}
    path = common.kb("recipe_index.pickle")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "wb") as f:
        pickle.dump(data, f, protocol=pickle.HIGHEST_PROTOCOL)
    fsutil.replace(path + ".tmp", path)
    return data


_data = None


def data():
    """The index, reloaded when the server writes new recipes or tags (the bridge runs for days)."""
    global _data
    src = source()
    key = _src_key(src)
    if _data is None or _data["src"] != key:
        try:
            with open(common.kb("recipe_index.pickle"), "rb") as f:
                _data = pickle.load(f)
            if _data.get("src") != key:
                _data = build(src)
        except (OSError, EOFError, pickle.PickleError, KeyError, AttributeError, ValueError):
            _data = build(src)
    return _data


def names():
    return items.names()


def name(ref):
    if ref.startswith("#"):
        members = data()["tags"].get(ref[1:], [])
        shown = sorted({names().get(m, m) for m in members})
        if len(shown) == 1:
            return f"any {shown[0]} ({ref})"
        return f"{ref} (any of: {', '.join(shown[:4])}{', ...' if len(shown) > 4 else ''})" if shown else ref
    return names().get(ref, ref)


VANILLA = {"crafting_shaped": "Crafting table", "crafting_shapeless": "Crafting table (shapeless)",
           "smelting": "Furnace", "blasting": "Blast furnace", "smoking": "Smoker", "campfire_cooking": "Campfire",
           "stonecutting": "Stonecutter", "smithing_transform": "Smithing table", "smithing_trim": "Smithing table trim"}


# Create names its methods, not its machines; players ask by machine ("how do I saw this")
CREATE = {"cutting": "Mechanical Saw", "pressing": "Mechanical Press", "deploying": "Deployer", "filling": "Spout",
          "emptying": "Item Drain", "mixing": "Mechanical Mixer on a Basin", "compacting": "Mechanical Press on a Basin",
          "milling": "Millstone", "crushing": "Crushing Wheels", "splashing": "Encased Fan blowing through water",
          "haunting": "Encased Fan blowing through soul fire", "sandpaper_polishing": "Sand Paper",
          "item_application": "using the item on the block", "mechanical_crafting": "Mechanical Crafters",
          "sequenced_assembly": "belt or depot with a machine for each step"}


def step_name(s):
    return f"{s} ({CREATE[s.replace(' ', '_')]})" if s.replace(" ", "_") in CREATE else s


def kind(rtype):
    if rtype.startswith("create:") and rtype[7:] in CREATE:
        return f"Create {rtype[7:].replace('_', ' ')} ({CREATE[rtype[7:]]})"
    if rtype.split(":")[-1] in VANILLA and rtype.split(":")[0] in ("minecraft", rtype):
        return VANILLA[rtype.split(":")[-1]]
    ns, _, path = rtype.partition(":")
    if not path:
        ns, path = "minecraft", ns
    mod = {"minecraft": "Vanilla"}.get(ns) or items.mod_names().get(ns, ns)
    return f"{mod} {path.replace('_', ' ').replace('/', ' ')}"


def fmt_amount(n):
    try:
        n = float(n)
        return str(int(n)) if n == int(n) else f"{n:g}"
    except (TypeError, ValueError):
        return "1"


def show(i):
    rid, rtype, ins, outs, steps, loops = data()["rows"][i]
    merged = {}
    for r, c, _ in ins:          # the same ingredient in several slots reads as one line with the total
        try:
            merged[r] = merged.get(r, 0) + float(c)
        except (TypeError, ValueError):
            merged[r] = merged.get(r, 0) + 1
    left = ", ".join(f"{fmt_amount(c)} x {name(r)}" for r, c in merged.items()) or "nothing listed"

    def pct(ch):
        try:
            ch = float(ch)
        except (TypeError, ValueError):
            return ""
        return f" ({fmt_amount(ch * 100 if ch <= 1 else ch)}%)"
    right = ", ".join(f"{fmt_amount(c)} x {name(r)}" + (pct(ch) if ch is not None else "") for r, c, ch in outs)
    how = f", steps: {', '.join(step_name(s) for s in steps)}" + (f", repeat {loops} times" if loops else "") \
        if steps else ""
    return f"- [{kind(rtype)}{how}] {left} -> {right}   ({rid})"


# ---------- finding items ----------
def resolve(text):
    """Item ids (or a tag) for what the player typed."""
    t = text.strip().lower()
    if t.startswith("#") or ":" in t:
        return [t]
    n = names()
    exact = [i for i, nm in n.items() if nm.lower() == t]
    if exact:
        return items.prefer(exact)
    loose = [i for i, nm in n.items() if t in nm.lower() or t.replace(" ", "_") in i]
    return sorted(loose, key=lambda i: (len(n[i]), i))[:6]


def recipes_making(ids):
    d, seen = data(), []
    for iid in ids:
        for i in d["made_by"].get(iid, []):
            if i not in seen:
                seen.append(i)
    return seen


def recipes_using(ids):
    d, seen, refs = data(), [], []
    for iid in ids:
        refs.append(iid)
        refs += ["#" + t for t in d["item_tags"].get(iid, [])]
    for ref in refs:
        for i in d["used_in"].get(ref, []):
            if i not in seen:
                seen.append(i)
    return seen


def rank(rows):
    """Readable order: the main ways first (crafting, machines), recolouring and compression noise last."""
    noise = ("recolor", "dye", "painting", "compress", "uncraft", "keep_paintbrush", "workbench_constructing",
             "frame", "chisel", "rechisel", "stonecutting")
    d = data()["rows"]
    return sorted(rows, key=lambda i: (any(w in d[i][1] for w in noise), len(d[i][2]), d[i][0]))


def _none_yet():
    return ("No recipes yet: run steward knowledge build (or start the server with the Steward companion mod, "
            "which writes the server's real recipes).")


def cmd_make(text, n=8):
    if not data()["rows"]:
        return _none_yet()
    ids = resolve(text)
    if not ids:
        return f"No item called {text!r}."
    rows = rank(recipes_making([i for i in ids if not i.startswith("#")]))
    head = f"{len(rows)} recipe(s) make {', '.join(name(i) + ' (' + i + ')' for i in ids[:4])}"
    return "\n".join([head] + [show(i) for i in rows[:n]] + ([f"... {len(rows) - n} more"] if len(rows) > n else []))


def label(i):
    rid, rtype, ins, outs, steps, loops = data()["rows"][i]
    return kind(rtype) + (f", steps: {', '.join(step_name(s) for s in steps)}" if steps else "")


def cmd_uses(text, n=12, only=None):
    if not data()["rows"]:
        return _none_yet()
    ids = resolve(text)
    if not ids:
        return f"No item called {text!r}."
    if ids[0].startswith("#"):
        rows = rank(data()["used_in"].get(ids[0], []))
    else:
        rows = rank(recipes_using(ids))
    counts = {}
    for i in rows:
        counts[label(i)] = counts.get(label(i), 0) + 1
    out = [f"{len(rows)} recipe(s) use {', '.join(name(i) + ' (' + i + ')' for i in ids[:4])} "
           f"(directly or through its tags)",
           "Goes into: " + ("; ".join(f"{k} {v}" for k, v in sorted(counts.items(), key=lambda x: -x[1]))
                            or "nothing in this pack")]
    if only:
        w = only.lower()
        rows = [i for i in rows if w in label(i).lower() or w in data()["rows"][i][1].lower()]
        out.append(f"Only {only}: {len(rows)}")
    else:
        # one example of every machine or method first, so a rare one isn't buried under a hundred crafting recipes
        firsts, seen = [], set()
        for i in sorted(rows, key=lambda i: counts[label(i)]):
            if label(i) not in seen:
                seen.add(label(i))
                firsts.append(i)
        rows = firsts + [i for i in rows if i not in set(firsts)]
    return "\n".join(out + [show(i) for i in rows[:n]] + ([f"... {len(rows) - n} more"] if len(rows) > n else []))


def cmd_tag(tag):
    tag = tag.lstrip("#")
    members = data()["tags"].get(tag)
    if members is None:
        return f"No item tag #{tag}."
    return f"#{tag}: " + ", ".join(f"{names().get(m, m)} ({m})" for m in members)


def main(a):
    common.stdout_utf8()
    a = list(a)
    only = None
    if "--kind" in a:
        i = a.index("--kind")
        only = " ".join(a[i + 1:i + 2])
        a = a[:i] + a[i + 2:]
    if len(a) < 2 or a[0] not in ("make", "uses", "tag"):
        print(__doc__)
        return 0 if not a else 2
    n = int(a[-1]) if len(a) > 2 and a[-1].isdigit() else None
    text = " ".join(a[1:-1] if n else a[1:])
    if a[0] == "make":
        print(cmd_make(text, n or 8))
    elif a[0] == "uses":
        print(cmd_uses(text, n or 12, only))
    else:
        print(cmd_tag(text))
    return 0
