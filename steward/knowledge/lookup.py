"""Everything about one item in one call: which items match, how to make it, what it goes into, where it's found,
and what the pack's own guides and quests say about it.

    steward lookup ITEM          ITEM is an English name (iron plate), an id or a #tag
"""
from steward.knowledge import common, items, modinfo
from steward.knowledge import recipes as R


def lookup(text):
    ids = R.resolve(text)
    if not ids:
        return f"No item matches {text!r}. Search the pack's text instead: steward modinfo search WORDS"
    n = R.names()
    out = []
    t = text.lower().strip()
    exact = [i for i in ids if n.get(i, "").lower() == t or i == t]
    if not exact and len(ids) > 1:
        out.append("Items matching that: " + "; ".join(f"{n.get(i, i)} ({i})" for i in ids))
        out.append(f"Showing the closest, {n.get(ids[0], ids[0])}. Run steward lookup again with the exact name "
                   f"or id.\n")
        ids = [ids[0]]
    elif exact:
        ids = exact
    query = ids[0] if len(ids) == 1 else n.get(ids[0], ids[0])
    if not ids[0].startswith("#"):
        mods = sorted({items.mod_name(i.split(":")[0]) for i in ids})
        out.append(f"{n.get(ids[0], ids[0])}: " + ", ".join(ids) + (f" (from {', '.join(mods)})" if mods else ""))
        out += ["", "HOW TO MAKE IT", R.cmd_make(query, 6)]
    out += ["", "WHAT IT GOES INTO", R.cmd_uses(query, 8)]
    if not ids[0].startswith("#"):
        from steward.knowledge import loot
        where = loot.cmd_where(ids[0])
        if where.startswith("Where to find"):
            out += ["", "WHERE IT'S FOUND", where]
    out += ["", "WHAT THE PACK'S GUIDES AND QUESTS SAY"]
    words = n.get(ids[0], text).lower().split() if not ids[0].startswith("#") else text.lstrip("#").split("/")[-1:]
    out.append(modinfo.cmd_search(words, None, 4))
    return "\n".join(out)


def main(args):
    common.stdout_utf8()
    if not args:
        print(__doc__)
        return 0
    print(lookup(" ".join(args)))
    return 0
