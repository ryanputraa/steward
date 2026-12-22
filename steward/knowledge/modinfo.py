"""Searches what the modpack itself says about its mods (built by steward knowledge build).

    steward modinfo mods [TEXT]           list the mods, or the ones whose name/id/description match
    steward modinfo mod NAME              one mod: what it is, links, quest chapters, guide pages, file
    steward modinfo search WORDS [--mod NAME] [--n 15]
                                          the guide pages, descriptions and quests that mention all WORDS
    steward modinfo item TEXT             items and blocks by id or English name, with their mod
    steward modinfo quest WORDS           quest book entries that mention all WORDS
"""
import os
import re

from steward.knowledge import common


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def _built():
    return os.path.isfile(common.kb("mods.md"))


NOT_BUILT = "The pack knowledge hasn't been built yet: run steward knowledge build."


def find_mod(name):
    name = name.lower().strip()
    try:
        ids = [f[:-3] for f in os.listdir(common.kb("mods"))]
    except OSError:
        return None
    if name in ids:
        return name
    hits = []
    for line in _read(common.kb("mods.md")).splitlines():
        m = re.match(r"- (.*?) \(([^)]+)\)", line)
        if not m:
            continue
        disp, mid = m.group(1).lower(), m.group(2)
        if disp == name:
            return mid
        if name in disp or name in mid:
            hits.append((len(disp), mid))
    return sorted(hits)[0][1] if hits else None


def _mod_file(mid):
    return common.kb("mods", re.sub(r"[^a-z0-9_.-]", "_", mid.lower()) + ".md")


def cmd_mods(text=""):
    if not _built():
        return NOT_BUILT
    lines = [x for x in _read(common.kb("mods.md")).splitlines() if x.startswith("- ")]
    if text:
        words = text.lower().split()
        lines = [x for x in lines if all(w in x.lower() for w in words)]
    return "\n".join(lines) or "No mod matches that."


def cmd_mod(name):
    if not _built():
        return NOT_BUILT
    mid = find_mod(name)
    if not mid:
        return f"No mod called {name!r}. Try: steward modinfo mods {name}"
    path = _mod_file(mid)
    sections = re.split(r"\n(?=## )", _read(path))
    out = [sections[0].strip()]
    for s in sections[1:]:
        head, _, body = s.partition("\n")
        if head.startswith("## In the quest book"):
            out.append("\n" + s.strip())
        elif head.startswith("## Guide"):
            titles = re.findall(r"^### (.+)$", body, re.M)
            out.append(f"\n{head}\nPages: " + "; ".join(titles[:150]) + (" ..." if len(titles) > 150 else ""))
        else:
            out.append(f"\n{head}")
    out.append(f"\nFull text: {path}  (read it, or search it with steward modinfo search WORDS --mod {mid})")
    return "\n".join(out)


def chunks(text):
    """Splits a file into (heading, paragraph) pieces."""
    heading = ""
    for block in re.split(r"\n\s*\n|\n(?=#)|\n(?=- )", text):
        b = block.strip()
        if not b:
            continue
        if b.startswith("#"):
            first, _, rest = b.partition("\n")
            heading = first.lstrip("# ").strip()
            b = rest.strip()
            if not b:
                continue
        yield heading, b


def has(word, text):
    """Whole word, allowing an ending like plural s or es ('ham' finds hams, not hammer)."""
    return re.search(r"\b" + re.escape(word) + r"(?:s|es|'s)?\b", text) is not None


def cmd_search(words, mod=None, n=15, folder=None):
    if not _built():
        return NOT_BUILT
    words = [w.lower() for w in words]
    mid = None
    if mod:
        mid = find_mod(mod)
        if not mid:
            return f"No mod called {mod!r}."
        files = [_mod_file(mid)]
    else:
        dirs = [folder] if folder else ["mods", "quests"]
        files = []
        for d in dirs:
            try:
                files += [common.kb(d, f) for f in sorted(os.listdir(common.kb(d)))]
            except OSError:
                pass
    results = []
    for path in files:
        text = _read(path)
        low = text.lower()
        if not all(has(w, low) for w in words):
            continue
        title = text.split("\n", 1)[0].lstrip("# ")
        for heading, para in chunks(text):
            pl, hl = para.lower(), heading.lower()
            if all(has(w, pl) or has(w, hl) for w in words):
                score = sum(len(re.findall(r"\b" + re.escape(w), pl)) for w in words) + (
                    3 if any(has(w, hl) for w in words) else 0)
                results.append((score, title, heading, para, path))
    if not results:
        # no paragraph has every word: the ranked search gives the closest passages instead, with typos corrected
        # and word endings matched, so one lookup is usually enough
        from steward.knowledge.search import Search
        near = Search().ranked(" ".join(words), k=min(n, 8),
                               src_has=f"({mid})" if mod else "Quest chapter" if folder == "quests" else None)
        if not near:
            return "Nothing in the pack's own text matches: " + " ".join(words) + \
                ". Try other words, or the mod's wiki."
        out = [f"No paragraph has all of: {' '.join(words)}. Closest passages:\n"]
        for src, body in near:
            snippet = body if len(body) <= 700 else body[:700].rsplit(" ", 1)[0] + " ..."
            out.append(f"[{src}]\n{snippet}\n")
        return "\n".join(out).rstrip()
    results.sort(key=lambda r: -r[0])
    out = []
    for score, title, heading, para, path in results[:n]:
        snippet = para if len(para) <= 700 else para[:700].rsplit(" ", 1)[0] + " ..."
        out.append(f"[{title} > {heading}]  ({os.path.relpath(path, common.kb())})\n{snippet}\n")
    if len(results) > n:
        out.append(f"... {len(results) - n} more; narrow it with more words or --mod.")
    return "\n".join(out).rstrip()


def cmd_item(text):
    if not _built():
        return NOT_BUILT
    text = text.lower().strip()
    rows = [x.split("\t") for x in _read(common.kb("items.tsv")).splitlines() if x.count("\t") >= 2]
    exact = [r for r in rows if r[0].lower() == text or r[1].lower() == text]
    part = [r for r in rows if r not in exact and (text in r[0].lower() or text in r[1].lower())]
    out = (exact + sorted(part, key=lambda r: len(r[1])))[:40]
    lines = [f"{name}  {iid}  (mod: {mid})" for iid, name, mid in out]
    if not out:
        return "No item or block matches that."
    if len(exact) + len(part) > 40:
        lines.append(f"... {len(exact) + len(part) - 40} more")
    return "\n".join(lines)


def main(argv):
    common.stdout_utf8()
    argv = list(argv)
    if not argv:
        print(__doc__)
        return 0
    cmd, rest = argv[0], argv[1:]
    n, mod = 15, None
    if "--n" in rest:
        i = rest.index("--n")
        n = int(rest[i + 1])
        del rest[i:i + 2]
    if "--mod" in rest:
        i = rest.index("--mod")
        mod = rest[i + 1]
        del rest[i:i + 2]
    if cmd == "mods":
        print(cmd_mods(" ".join(rest)))
    elif cmd == "mod" and rest:
        print(cmd_mod(" ".join(rest)))
    elif cmd == "search" and rest:
        print(cmd_search(rest, mod, n))
    elif cmd == "item" and rest:
        print(cmd_item(" ".join(rest)))
    elif cmd == "quest" and rest:
        print(cmd_search(rest, None, n, folder="quests"))
    else:
        print(__doc__)
        return 2
    return 0
