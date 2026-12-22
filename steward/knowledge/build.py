"""Builds Claude's knowledge of the modpack from the files the pack itself ships.

    steward knowledge build [--full]    rebuild (only changed jars are read again; --full reads them all)
    steward knowledge status            when it was built, what it holds, and whether the pack changed since

Reads the Minecraft server jar, the loader's jar, every mod jar (and the mods bundled inside them), the pack's
datapacks and its FTB Quests book, and writes into Steward/data/<server>/knowledge:
    mods.md            one line per mod: name, id, version, what it is
    mods/<modid>.md    everything about one mod: its description and links, the text of its in-game guide
                       books (Patchouli, Modonomicon, GuideME, manuals), its items and blocks with their ids,
                       longer descriptions and tooltips from its language file, and the quest chapters that use it
    quests.md, quests/<name>.md, quests.json
                       the quest book: each chapter's quests in order with their text, tasks and rewards
    items.tsv          every item and block: id, English name, mod
    chunks.jsonl       the passages the search indexes (one guide page, one quest, a run of descriptions)
    recipes_from_jars.json, item_tags_from_jars.json, items_from_jars.json
                       the recipes and tags as the jars define them, for when the companion mod's dump is missing
    loot.json, ores.json   (build_loot.py)
"""
import json
import os
import re
import shutil
import time
from collections import defaultdict

from steward.knowledge import common, jars, snbt
from steward.knowledge.common import clean, strip_markup

FINGERPRINT = "fingerprint.json"


# ---------- the mods ----------
class Mod:
    def __init__(self, mid):
        self.id, self.name, self.version, self.description = mid, mid, "", ""
        self.url, self.authors, self.jar, self.library = "", "", "", False
        self.items = {}          # id -> name
        self.texts = {}          # lang key -> longer text
        self.books = []          # (title, text, path)


class Pack:
    """Everything read from the units, merged in load order."""

    def __init__(self, units):
        self.mods, self.lang, self.items = {}, {}, {}     # items: id -> (name, modid)
        for u in units:
            for d in u["langs"].values():
                self.lang.update(d)
        for u in units:
            if u["kind"] == "vanilla":
                self.vanilla(u)
        for u in units:
            if u["kind"] == "mod":
                self.read(u)

    def vanilla(self, u):
        for k, v in u["langs"].get("minecraft", {}).items():
            parts = k.split(".")
            if len(parts) == 3 and parts[0] in ("item", "block") and parts[1] == "minecraft":
                self.items.setdefault(f"minecraft:{parts[2]}", (clean(v), "minecraft"))

    def read(self, u):
        ids = []
        for e in u["mods"]:
            mid = e["id"]
            m = self.mods.get(mid) or Mod(mid)
            m.name = clean(e["name"] or mid)
            m.version = e["version"]
            m.description = clean(e["description"])
            m.url, m.authors = e["url"], e["authors"]
            # a mod bundled in several jars keeps one real path; a jar of its own wins over a bundled copy
            if u["depth"] == 0:
                m.jar = u["jar"]
            elif not m.jar or " (inside " in m.jar:
                m.jar = f"{u['jar']} (inside {u['outer']})"
            m.library = u["depth"] > 0
            self.mods[mid] = m
            ids.append(mid)
        if not ids:
            return
        primary = self.mods[ids[0]]

        def owner(ns):
            return self.mods[ns] if ns in ids else primary

        for fns, lang in u["langs"].items():
            for k, v in lang.items():
                parts = k.split(".")
                iid = None
                if len(parts) == 3 and parts[0] in ("item", "block"):
                    iid, kns = f"{parts[1]}:{parts[2]}", parts[1]
                elif len(parts) == 3 and parts[0] in ("item", "tile") and parts[2] == "name":    # legacy .lang
                    iid, kns = f"{fns}:{parts[1]}", fns
                if iid:
                    if kns == "minecraft":
                        self.items.setdefault(iid, (clean(v), "minecraft"))    # a mod renaming a vanilla item
                        continue
                    o = self.mods[kns] if kns in ids else owner(fns)
                    o.items[iid] = clean(v)
                    self.items[iid] = (clean(v), o.id)
                    continue
                c = clean(v)
                if len(c) >= 25 and (len(c) >= 60 or
                                     re.search(r"tooltip|desc|info|jei|guide|lore|hint|\.page|\.text", k)):
                    owner(fns).texts[k] = c

        for ns, path, kind, data in u["books"]:
            if kind == "json":
                parts = []
                for _, s in data:
                    t = clean(self.lang.get(s, s))
                    if t and not re.fullmatch(r"[a-z0-9_.:/-]+", t):
                        parts.append(t)
                if not parts:
                    continue
                if len(parts[0]) < 80:
                    title, body = parts[0], "\n\n".join(p for p in parts[1:] if p != parts[0])
                else:
                    title, body = os.path.splitext(os.path.basename(path))[0], "\n\n".join(parts)
                if body:
                    owner(ns).books.append((title, body, path))
            else:
                text = strip_markup(data, ns)
                if len(text) > 40:
                    owner(ns).books.append((os.path.splitext(os.path.basename(path))[0], text, path))

    def names(self):
        return {iid: n for iid, (n, _) in self.items.items()}

    def item_name(self, iid):
        return self.items.get(iid, (iid,))[0]

    def fill(self, text):
        return common.fill_items(text, self.names())


# ---------- the quest book (FTB Quests) ----------
def quests_dir(inst):
    for d in (inst.path("config", "ftbquests", "quests"), inst.path("config", "ftbquests", "normal")):
        if os.path.isdir(os.path.join(d, "chapters")):
            return d
    return None


def quest_lang(qdir):
    out = {}
    for r, _, fs in os.walk(os.path.join(qdir, "lang", "en_us")):
        for f in sorted(fs):
            d = snbt.load(os.path.join(r, f))
            for k, v in (d or {}).items():
                out[k] = "\n".join(v) if isinstance(v, list) else str(v)
    single = snbt.load(os.path.join(qdir, "lang", "en_us.snbt"))
    for k, v in (single or {}).items():
        out.setdefault(k, "\n".join(v) if isinstance(v, list) else str(v))
    return out


def _text(qlang, key, obj, field):
    """Quest text: from the lang files (FTB Quests 2100+), or written in the chapter itself (older versions)."""
    v = qlang.get(key)
    if v is None and isinstance(obj, dict):
        v = obj.get(field)
        if isinstance(v, list):
            v = "\n".join(str(x) for x in v)
    return clean(v or "")


def describe_task(t, pack):
    kind = str(t.get("type", "item"))
    if kind == "item":
        it = t.get("item")
        iid = it.get("id") if isinstance(it, dict) else it
        if isinstance(iid, str):
            n = str(t.get("count", it.get("count", 1) if isinstance(it, dict) else 1)).rstrip("Ll")
            return f"{n} x {pack.item_name(iid)} ({iid})", iid
        return "an item", None
    if kind == "kill":
        return f"kill {t.get('value', '')} {t.get('entity', '')}".strip(), None
    if kind in ("dimension", "biome", "structure"):
        return f"visit {t.get(kind, t.get('dimension', ''))}", None
    if kind == "advancement":
        return f"advancement {t.get('advancement', '')}", None
    return kind, None


def read_chapters(qdir):
    out = []
    d = os.path.join(qdir, "chapters")
    for f in sorted(os.listdir(d)):
        if f.endswith(".snbt"):
            ch = snbt.load(os.path.join(d, f))
            if isinstance(ch, dict):
                out.append((f[:-5], ch))
    return out


def build_quests(qdir, qlang, pack):
    chapters = []
    usage = defaultdict(lambda: defaultdict(int))     # modid -> chapter title -> tasks
    for fname, ch in read_chapters(qdir):
        cid = ch.get("id", "")
        title = _text(qlang, f"chapter.{cid}.title", ch, "title") or ch.get("filename", fname)
        sub = _text(qlang, f"chapter.{cid}.chapter_subtitle", ch, "subtitle")
        quests = ch.get("quests", []) or []
        byid = {q.get("id"): q for q in quests}
        order, seen = [], set()

        def visit(q):
            if q.get("id") in seen:
                return
            seen.add(q.get("id"))
            for dep in q.get("dependencies", []) or []:
                if dep in byid:
                    visit(byid[dep])
            order.append(q)
        for q in quests:
            visit(q)
        lines = [f"# Quest chapter: {title}", ""]
        if sub:
            lines += [sub, ""]
        for q in order:
            qid = q.get("id")
            tasks = [describe_task(t, pack) for t in q.get("tasks", []) or []]
            for _, iid in tasks:
                if iid:
                    usage[pack.items.get(iid, (None, iid.split(":")[0]))[1]][title] += 1
            qt = _text(qlang, f"quest.{qid}.title", q, "title") or (tasks[0][0] if tasks else "Quest")
            lines.append(f"## {qt}")
            st = _text(qlang, f"quest.{qid}.quest_subtitle", q, "subtitle")
            if st:
                lines.append(f"_{st}_")
            desc = _text(qlang, f"quest.{qid}.quest_desc", q, "description")
            if desc:
                lines.append(desc)
            if tasks:
                lines.append("Asks for: " + "; ".join(t for t, _ in tasks))
            rewards = []
            for r in q.get("rewards", []) or []:
                it = r.get("item")
                iid = it.get("id") if isinstance(it, dict) else it
                if isinstance(iid, str):
                    rewards.append(f"{str(r.get('count', 1)).rstrip('L')} x {pack.item_name(iid)}")
                elif r.get("type") in ("xp", "xp_levels"):
                    rewards.append(f"{r.get('xp', r.get('xp_levels', ''))} {r.get('type')}")
            if rewards:
                lines.append("Rewards: " + ", ".join(rewards))
            deps = [_text(qlang, f"quest.{x}.title", byid.get(x), "title")
                    for x in (q.get("dependencies") or []) if x in byid]
            deps = [x for x in deps if x]
            if deps:
                lines.append("After: " + ", ".join(deps))
            lines.append("")
        chapters.append((title, fname, "\n".join(lines), len(order)))
    return chapters, usage


def export_quests(qdir, qlang, pack):
    """quests.json: the quest book as data (chapters in book order, quests with ids, dependencies and tasks), for
    quests.py to compare against each player's progress."""
    groups = {}
    g = snbt.load(os.path.join(qdir, "chapter_groups.snbt"))
    for i, grp in enumerate((g or {}).get("chapter_groups", []) or []):
        groups[grp.get("id")] = (i, _text(qlang, f"chapter_group.{grp.get('id')}.title", grp, "title"))
    chapters = []
    for fname, ch in read_chapters(qdir):
        cid = ch.get("id", "")
        gi, gname = groups.get(ch.get("group"), (99, ""))
        quests = []
        for q in ch.get("quests", []) or []:
            qid = q.get("id")
            tasks = []
            for tk in q.get("tasks", []) or []:
                text, iid = describe_task(tk, pack)
                cnt = str(tk.get("count", 1)).rstrip("Ll")
                tasks.append({"id": tk.get("id"), "text": pack.fill(text), "item": iid,
                              "count": int(cnt) if cnt.isdigit() else 1})
            title = _text(qlang, f"quest.{qid}.title", q, "title") or \
                (re.sub(r"^\d+ x |\s*\([^)]*\)$", "", tasks[0]["text"]) if tasks else "")
            quests.append({"id": qid, "title": pack.fill(title),
                           "subtitle": pack.fill(_text(qlang, f"quest.{qid}.quest_subtitle", q, "subtitle")),
                           "desc": pack.fill(_text(qlang, f"quest.{qid}.quest_desc", q, "description"))[:700],
                           "deps": list(q.get("dependencies") or []),
                           "dep_req": q.get("dependency_requirement", "all_completed"),
                           "optional": str(q.get("optional", "false")).startswith("true"),
                           "invisible": str(q.get("invisible", "false")).startswith("true"),
                           "tasks": tasks})
        chapters.append({"id": cid, "title": _text(qlang, f"chapter.{cid}.title", ch, "title") or
                         ch.get("filename", fname), "group": gname,
                         "order": (gi, common.num(ch.get("order_index", 0))), "file": fname, "quests": quests})
    chapters.sort(key=lambda c: c["order"])
    return chapters


# ---------- recipes and tags as the jars define them ----------
def condition_ok(c, loaded):
    """A recipe or tag load condition. Anything not understood counts as met."""
    if not isinstance(c, dict):
        return True
    ty = str(c.get("type", c.get("condition", ""))).split(":")[-1]
    if ty == "mod_loaded":
        return c.get("modid", c.get("mod")) in loaded
    if ty in ("all_mods_loaded", "any_mods_loaded"):
        vals = c.get("values") or []
        return (all if ty.startswith("all") else any)(v in loaded for v in vals)
    if ty == "not":
        return not condition_ok(c.get("value"), loaded)
    if ty in ("and", "or"):
        vals = c.get("values") or []
        return (all if ty == "and" else any)(condition_ok(v, loaded) for v in vals)
    if ty == "false":
        return False
    return True


def conditions_ok(rec, loaded):
    for key in ("neoforge:conditions", "forge:conditions", "conditions", "fabric:load_conditions"):
        cs = rec.get(key)
        if isinstance(cs, list) and not all(condition_ok(c, loaded) for c in cs):
            return False
    return True


def jar_recipes(units, loaded):
    merged = {}
    for u in units:
        merged.update(u["recipes"])         # a later source with the same id replaces the recipe
    out = []
    for rid, rec in merged.items():
        if not isinstance(rec, dict):
            continue
        if rec.get("type") in ("forge:conditional", "neoforge:conditional") and isinstance(rec.get("recipes"), list):
            rec = next((r.get("recipe") for r in rec["recipes"] if isinstance(r, dict) and
                        all(condition_ok(c, loaded) for c in r.get("conditions") or [])), None)
            if not isinstance(rec, dict):
                continue
        if rec.get("type") and conditions_ok(rec, loaded):
            out.append({"id": rid, "recipe": rec})
    return out


def jar_tags(units, loaded):
    raw = {}
    for u in units:
        for tag, (replace, values, remove) in u["tags"].items():
            if replace or tag not in raw:
                raw[tag] = ([], [])
            raw[tag][0].extend(values)
            raw[tag][1].extend(remove)
    done = {}

    def ref(v):
        if isinstance(v, dict):
            return v.get("id"), v.get("required", True) is not False
        return v, True

    def members(tag, stack=()):
        if tag in done:
            return done[tag]
        if tag in stack or tag not in raw:
            return []
        out = []
        for side in (0, 1):
            got = []
            for v in raw[tag][side]:
                rid, required = ref(v)
                if not isinstance(rid, str):
                    continue
                if rid.startswith("#"):
                    got += members(rid[1:], stack + (tag,))
                elif required or rid.split(":")[0] in loaded:
                    got.append(rid)
            if side == 0:
                out = got
            else:
                gone = set(got)
                out = [x for x in out if x not in gone]
        done[tag] = list(dict.fromkeys(out))
        return done[tag]
    return {t: members(t) for t in sorted(raw)}


# ---------- passages for the search ----------
def write_chunks(out_dir, pack):
    """Splits the written files into passages for the search (chunks.jsonl): one guide page, one quest, or a run
    of descriptions, each at most about 900 characters, labelled with where it came from."""
    out = []

    def add(label, text):
        text = text.strip()
        while text:
            if len(text) <= 900:
                piece, text = text, ""
            else:
                cut = text.rfind("\n", 0, 900)
                cut = cut if cut > 300 else text.rfind(". ", 0, 900) + 1 or 900
                piece, text = text[:cut], text[cut:].strip()
            if len(piece) > 40:
                out.append({"src": label, "text": piece.strip()})

    for f in sorted(os.listdir(os.path.join(out_dir, "mods"))):
        with open(os.path.join(out_dir, "mods", f), encoding="utf-8") as fh:
            text = fh.read()
        title = text.split("\n", 1)[0].lstrip("# ")
        head = text.split("\n## ", 1)[0]
        add(title, head.split("\n", 1)[1] if "\n" in head else "")
        for sec in text.split("\n## ")[1:]:
            name, _, body = sec.partition("\n")
            if name.startswith("Items and blocks"):
                continue            # items are matched by name, not searched
            if name.startswith("Guide"):
                for page in body.split("\n### ")[1:]:
                    ptitle, _, ptext = page.partition("\n")
                    add(f"{title} > guide: {ptitle}", ptext)
            elif name.startswith("Descriptions"):
                buf = ""
                for line in (x[2:] for x in body.splitlines() if x.startswith("- ")):
                    if len(buf) + len(line) > 850:
                        add(f"{title} > descriptions", buf)
                        buf = ""
                    buf += line + "\n"
                add(f"{title} > descriptions", buf)
            else:
                add(f"{title} > {name}", body)
    qd = os.path.join(out_dir, "quests")
    for f in sorted(os.listdir(qd)):
        with open(os.path.join(qd, f), encoding="utf-8") as fh:
            text = pack.fill(fh.read())
        title = text.split("\n", 1)[0].lstrip("# ")
        for q in text.split("\n## ")[1:]:
            qtitle, _, body = q.partition("\n")
            add(f"{title} > {qtitle}", body)
    common.write_text(os.path.join(out_dir, "chunks.jsonl"),
                      "".join(json.dumps(c, ensure_ascii=False) + "\n" for c in out))
    return len(out)


# ---------- has the pack changed? ----------
def _tree_mtime(d):
    newest = 0
    for r, _, fs in os.walk(d):
        for f in fs:
            try:
                newest = max(newest, os.stat(os.path.join(r, f)).st_mtime_ns)
            except OSError:
                pass
    return newest


def fingerprint(inst):
    """What the knowledge was built from: the jars (name, size, time), and the newest file of the quest book and
    the datapacks."""
    parts = [jars.EXTRACT_VERSION]
    van = jars.vanilla_jar(inst)
    for p in ([van[0]] if van else []) + jars.loader_jars(inst) + jars.mod_jars(inst):
        st = common.stamp(p)
        parts.append((os.path.basename(p), st))
    q = inst.path("config", "ftbquests")
    parts.append(("quests", _tree_mtime(q) if os.path.isdir(q) else 0))
    for d in jars.datapack_sources(inst):
        parts.append((os.path.basename(d), _tree_mtime(d) if os.path.isdir(d) else common.stamp(d)))
    import hashlib
    return hashlib.sha1(json.dumps(parts, default=str).encode()).hexdigest()


def needs_rebuild(inst=None):
    inst = inst or common.active()
    saved = common.read_json(os.path.join(inst.knowledge_dir, FINGERPRINT), {}) or {}
    return saved.get("fingerprint") != fingerprint(inst)


# ---------- write it all ----------
def build(inst=None, log=print, full=False):
    """Rebuilds the knowledge (and the loot) for the active server. Returns a summary dict."""
    t0 = time.time()
    inst = inst or common.active()
    out_dir = inst.knowledge_dir
    os.makedirs(out_dir, exist_ok=True)
    fp = fingerprint(inst)
    units, fresh = jars.load_all(inst, log, full)
    pack = Pack(units)

    qdir = quests_dir(inst)
    qlang = quest_lang(qdir) if qdir else {}
    chapters, usage = build_quests(qdir, qlang, pack) if qdir else ([], {})

    # empty the folders rather than removing them, so a shell or editor sitting in one doesn't block the rebuild
    for sub in ("mods", "quests"):
        d = os.path.join(out_dir, sub)
        os.makedirs(d, exist_ok=True)
        for e in os.scandir(d):
            shutil.rmtree(e.path) if e.is_dir() else os.remove(e.path)

    for title, fname, text, _ in chapters:
        common.write_text(os.path.join(out_dir, "quests", fname + ".md"), pack.fill(text))

    index = []
    for mid, m in sorted(pack.mods.items(), key=lambda x: x[1].name.lower()):
        lines = [f"# {m.name} ({mid})", "", f"Version {m.version}. File: {m.jar}."]
        if m.authors:
            lines.append(f"By {m.authors}.")
        if m.url:
            lines.append(f"Link: {m.url}")
        if m.description:
            lines += ["", m.description]
        q = usage.get(mid)
        if q:
            lines += ["", "## In the quest book",
                      ", ".join(f"{t} ({n} quests)" for t, n in sorted(q.items(), key=lambda x: -x[1]))]
        if m.books:
            lines += ["", f"## Guide ({len(m.books)} pages, from the mod's own in-game book or manual)"]
            for title, body, _ in m.books:
                lines += ["", f"### {title}", body]
        if m.items:
            lines += ["", f"## Items and blocks ({len(m.items)})"]
            lines += [f"- {name} ({iid})" for iid, name in sorted(m.items.items(), key=lambda x: x[1].lower())]
        if m.texts:
            lines += ["", "## Descriptions and tooltips"]
            lines += [f"- {t}" for t in dict.fromkeys(m.texts.values())]
        safe = re.sub(r"[^a-z0-9_.-]", "_", mid.lower())
        common.write_text(os.path.join(out_dir, "mods", safe + ".md"), pack.fill("\n".join(lines)) + "\n")
        desc = re.sub(r"\s+", " ", m.description)
        if len(desc) > 160:
            desc = desc[:157].rsplit(" ", 1)[0] + "..."
        tag = " [library]" if not m.items and not m.books else ""
        index.append(f"- {m.name} ({mid}) {m.version}{tag}: {desc}" if desc else f"- {m.name} ({mid}) {m.version}{tag}")

    head = [f"# Mods in the server ({len(pack.mods)})", "",
            "Each has a full file in mods/<modid>.md. [library] means it adds little or nothing players see.", ""]
    common.write_text(os.path.join(out_dir, "mods.md"), "\n".join(head + index) + "\n")
    common.write_text(os.path.join(out_dir, "items.tsv"),
                      "".join(f"{iid}\t{name}\t{mid}\n" for iid, (name, mid) in sorted(pack.items.items())))
    qindex = ["# Quest book chapters", ""] + [f"- {t}: quests/{fn}.md ({n} quests)" for t, fn, _, n in chapters]
    if not chapters:
        qindex.append("This pack has no FTB Quests book.")
    common.write_text(os.path.join(out_dir, "quests.md"), "\n".join(qindex) + "\n")
    n_chunks = write_chunks(out_dir, pack)
    common.write_json(os.path.join(out_dir, "quests.json"), export_quests(qdir, qlang, pack) if qdir else [], indent=0)
    common.write_json(os.path.join(out_dir, "mods.json"),
                      [{"id": mid, "name": m.name, "version": m.version, "jar": m.jar,
                        "library": not m.items and not m.books} for mid, m in sorted(pack.mods.items())], indent=1)

    loaded = jars.loaded_ids(inst, units)
    recipes = jar_recipes(units, loaded)
    tags = jar_tags(units, loaded)
    when = time.strftime("%Y-%m-%d %H:%M:%S")
    common.write_json(os.path.join(out_dir, "recipes_from_jars.json"), {"written": when, "source": "jars",
                                                                        "recipes": recipes})
    common.write_json(os.path.join(out_dir, "item_tags_from_jars.json"), tags)
    common.write_json(os.path.join(out_dir, "items_from_jars.json"),
                      {"items": sorted(pack.items), "names": pack.names()})

    from steward.knowledge import build_loot
    loot = build_loot.build(inst, units=units, known_items=set(pack.items), log=log)

    books = sum(len(m.books) for m in pack.mods.values())
    summary = {"built": when, "seconds": round(time.time() - t0, 1), "jars_read": fresh,
               "jars": len(jars.mod_jars(inst)), "mods": len(pack.mods), "items": len(pack.items),
               "guide_pages": books, "quest_chapters": len(chapters), "quests": sum(c[3] for c in chapters),
               "passages": n_chunks, "jar_recipes": len(recipes), "jar_tags": len(tags), **loot}
    common.write_json(os.path.join(out_dir, FINGERPRINT), {"fingerprint": fp, "summary": summary}, indent=1)
    log(f"{len(pack.mods)} mods, {len(pack.items)} items and blocks, {books} guide pages, "
        f"{len(chapters)} quest chapters with {summary['quests']} quests, {n_chunks} passages for the search")
    log(f"{len(recipes)} recipes and {len(tags)} item tags from the jars; {loot['loot_tables']} loot tables, "
        f"{loot['loot_modifiers']} loot modifiers, ore generation for {loot['ore_blocks']} blocks")
    log(f"done in {summary['seconds']} s ({fresh} jars read, the rest from the cache)")
    return summary


def status(inst=None):
    inst = inst or common.active()
    saved = common.read_json(os.path.join(inst.knowledge_dir, FINGERPRINT), {}) or {}
    s = saved.get("summary")
    if not s:
        return "The pack knowledge hasn't been built yet: run steward knowledge build."
    lines = [f"Built {s['built']} in {s['seconds']} s.",
             f"{s['mods']} mods, {s['items']} items and blocks, {s['guide_pages']} guide pages, "
             f"{s['quest_chapters']} quest chapters with {s['quests']} quests, {s['passages']} search passages.",
             f"{s.get('loot_tables', 0)} loot tables, {s.get('loot_modifiers', 0)} loot modifiers, "
             f"ore generation for {s.get('ore_blocks', 0)} blocks."]
    from steward.knowledge import recipes
    src = recipes.source(inst)
    if src["dump"]:
        lines.append(f"Recipes and tags: the companion mod's dump ({src['recipes']}).")
    elif src["recipes"]:
        lines.append(f"Recipes and tags: from the jars (scripts may change these): {s['jar_recipes']} recipes, "
                     f"{s['jar_tags']} tags. The companion mod's dump gives the server's real ones.")
    else:
        lines.append("Recipes: none yet.")
    lines.append("The pack has changed since: rebuild with steward knowledge build." if needs_rebuild(inst)
                 else "Up to date with the pack.")
    return "\n".join(lines)


def main(args):
    common.stdout_utf8()
    if args[:1] == ["build"]:
        build(full="--full" in args)
        return 0
    if args[:1] == ["status"]:
        print(status())
        return 0
    print(__doc__)
    return 0 if not args else 2
