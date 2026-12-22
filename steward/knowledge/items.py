"""Item ids and English names, for chat formatting and the lookup tools.

    from steward.knowledge import items
    items.names()            id -> English name
    items.name_of(iid)       its name, or one made from the id
    items.by_name()          lower-case name -> [ids]
    items.real_ids()         every item id the server knows (the companion mod's items.json dump, else the
                             knowledge build's items.tsv); a chat message naming an unknown id breaks
    items.resolve(text)      the one item id for an id or English name, or None
    items.prefer(ids)        ids in the order to show them: minecraft: first, then the namespace most common among
                             them (or among the tags they share), then the shortest
    items.mod_names()        mod id -> display name

Everything is reloaded when the files change.
"""
import os
import re
from collections import Counter

from steward.knowledge import common

_state = {"key": None}


def _paths():
    i = common.active()
    return (os.path.join(i.dumps_dir, "items.json"), common.kb("items.tsv", inst=i), common.kb("mods.md", inst=i))


def _load():
    paths = _paths()
    key = (paths, tuple(common.stamp(p) for p in paths))
    if _state["key"] == key:
        return _state
    dump_path, tsv, mods_md = paths
    names, mods, real = {}, {}, set()
    try:
        with open(tsv, encoding="utf-8") as f:
            for line in f:
                p = line.rstrip("\n").split("\t")
                if len(p) >= 2 and p[1]:
                    names[p[0]] = p[1]
    except OSError:
        pass
    dump = common.read_json(dump_path)
    if isinstance(dump, dict):
        real = {i for i in dump.get("items") or [] if isinstance(i, str)}
        for iid, n in (dump.get("names") or {}).items():
            if isinstance(n, str) and n.strip():
                names[iid] = n          # the game's own names win over the language files'
    try:
        with open(mods_md, encoding="utf-8") as f:
            for line in f:
                m = re.match(r"- (.*?) \(([^)]+)\)", line)
                if m:
                    mods[m.group(2)] = m.group(1)
    except OSError:
        pass
    by = {}
    for iid, n in names.items():
        if "%" not in n:
            by.setdefault(n.lower(), []).append(iid)
    _state.update(key=key, names=names, mods=mods, real=real or set(names), dumped=bool(real), by_name=by)
    return _state


def names():
    return _load()["names"]


def name_of(iid):
    return names().get(iid) or iid.split(":")[-1].replace("_", " ").title()


def by_name():
    return _load()["by_name"]


def real_ids():
    return _load()["real"]


def mod_names():
    return _load()["mods"]


def mod_name(ns):
    return {"minecraft": "Minecraft"}.get(ns) or mod_names().get(ns, ns)


def _shared_tag_members(ids):
    """Every member of the tags these items are in (the pack's unified items dominate those)."""
    try:
        from steward.knowledge import recipes
        d = recipes.data()
    except Exception:
        return []
    out = []
    for iid in ids:
        for t in d["item_tags"].get(iid, []):
            out += d["tags"].get(t, [])
    return out


def prefer(ids, pool=None):
    """minecraft: first, then the namespace most common in pool (a tag's members; by default the members of the
    tags the ids are in), then the shortest id."""
    ids = list(ids)
    if len(ids) < 2:
        return ids
    if pool is None:
        pool = _shared_tag_members(ids)
    counts = Counter(i.split(":")[0] for i in (pool or ids))
    return sorted(ids, key=lambda i: (not i.startswith("minecraft:"), -counts[i.split(":")[0]], len(i), i))


def resolve(text):
    """A real item id for an id or an English name, or None."""
    real = real_ids()
    t = text.strip()
    if ":" in t and not t.startswith("#"):
        t = t.lower()
        return t if not real or t in real else None
    ids = [i for i in by_name().get(t.lower(), []) if not real or i in real]
    return prefer(ids)[0] if ids else None


def display_tag(members):
    """The member of a tag to show for it."""
    real = real_ids()
    members = [m for m in members if not real or m in real]
    return prefer(members, pool=members)[0] if members else None


def dumped():
    """True when the server's own item list (the companion mod's dump) is there."""
    return _load()["dumped"]
