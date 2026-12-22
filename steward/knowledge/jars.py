"""Reads the pack's sources once and caches what each jar holds, so a rebuild after one mod changes is fast.

The sources, in the order the game layers them:
    vanilla     the Minecraft server jar (names of vanilla items, vanilla recipes, tags and loot)
    loader      NeoForge's or Forge's own jar (the common c: and forge: tags)
    mod         every jar in the mods folder, and the mods bundled inside them (META-INF/jarjar, META-INF/jars)
    datapack    the pack's overrides: kubejs/data, world/datapacks (folders or zips), datapacks/

Each jar becomes one or more "units" (one per jar, bundled jars included), dicts with:
    jar, outer, depth, kind
    mods      [{id, name, version, description, url, authors}] from neoforge.mods.toml, mods.toml,
              fabric.mod.json, quilt.mod.json or plugin.yml
    langs     {namespace: {key: English text}} from assets/<ns>/lang/en_us.json (or a legacy .lang)
    books     [(ns, path, "json", [(key, text)]) | (ns, path, "text", raw)] guide books and manuals, raw
    recipes   {recipe id: json}
    tags      {item tag: (replace, values, remove)}
    loot      {(kind, id): json} loot tables, loot modifiers, worldgen features and biome modifiers
    glm       [(replace, [modifier ids])] global_loot_modifiers.json

Jar units are cached in knowledge/.cache/jars, keyed by the jar's name, size and modification time.
"""
import glob
import hashlib
import io
import os
import pickle
import re
import tomllib
import zipfile

from steward.knowledge.common import loose_json
from steward import fsutil

EXTRACT_VERSION = 3          # bump when what a unit holds changes, so old caches are read again

BOOK_WORDS = ("patchouli_books", "modonomicon", "/book", "manual", "guide", "documentation", "lexicon", "/docs/")
NOT_BOOKS = ("/recipe/", "/recipes/", "/tags/", "/loot_table", "/advancement", "/worldgen/", "/lang/",
             "/models/", "/blockstates/", "/textures/", "/sounds")
LANG_CODES = re.compile(r"/(?!en_us)[a-z]{2}_[a-z]{2}/|/_(?!en_us)[a-z]{2}_[a-z]{2}/")
TEXT_KEYS = {"name", "title", "text", "description", "subtitle", "header", "landing_text", "entry_text", "desc",
             "content", "body", "hint", "tooltip", "macros"}
LOOT_KINDS = ("loot_table", "loot_tables", "loot_modifiers", "worldgen/configured_feature", "worldgen/placed_feature",
              "neoforge/biome_modifier", "forge/biome_modifier", "worldgen/biome")
LOOT_PATH = re.compile(r"^(" + "|".join(re.escape(k) for k in LOOT_KINDS) + r")/(.+)$")
NESTED = ("META-INF/jarjar/", "META-INF/jars/")
NOT_MODS = {"minecraft", "neoforge", "forge", "java", "fabricloader", "quilt_loader", "fml", "javafml"}


# ---------- where the sources are ----------
def _newest(paths, prefer=""):
    """The path whose folder names the preferred version, else the newest version."""
    def key(p):
        v = os.path.basename(os.path.dirname(p))
        return (bool(prefer) and v == prefer, [int(x) if x.isdigit() else 0 for x in re.split(r"[.\-+]", v)])
    return sorted(paths, key=key, reverse=True)


def _has_data(z):
    names = z.namelist()
    return any(n.startswith(("data/minecraft/", "assets/minecraft/lang/")) for n in names[:20000])


def vanilla_jar(inst):
    """The jar with vanilla's data and English names: (path, path inside it or None), or None."""
    base, mc = inst.server_dir, inst.cfg.get("mc_version") or ""
    lib = os.path.join(base, "libraries", "net", "minecraft", "server")
    candidates = (_newest(glob.glob(os.path.join(lib, "*", "server-*-extra.jar")), mc) +
                  _newest(glob.glob(os.path.join(lib, "*", "server-*.jar")), mc) +
                  _newest(glob.glob(os.path.join(base, "versions", "*", "*.jar")), mc) +
                  sorted(glob.glob(os.path.join(base, ".fabric", "server", "*.jar")), reverse=True) +
                  [os.path.join(base, "server.jar")] + sorted(glob.glob(os.path.join(base, "minecraft_server*.jar"))) +
                  sorted(glob.glob(os.path.join(base, "cache", "mojang_*.jar")), reverse=True))
    seen = set()
    for path in candidates:
        if path in seen or not os.path.isfile(path):
            continue
        seen.add(path)
        try:
            with zipfile.ZipFile(path) as z:
                if _has_data(z):
                    return path, None
                # the bundler jar (1.18+) keeps the real server inside META-INF/versions
                for n in z.namelist():
                    if re.fullmatch(r"META-INF/versions/[^/]+/[^/]+\.jar", n):
                        with zipfile.ZipFile(io.BytesIO(z.read(n))) as inner:
                            if _has_data(inner):
                                return path, n
        except (OSError, zipfile.BadZipFile):
            continue
    return None


def loader_jars(inst):
    """NeoForge's or Forge's own jar, which defines the common tags (c:ingots/iron and the like)."""
    base = inst.server_dir
    ver = inst.cfg.get("loader_version") or ""
    for pattern in (("net", "neoforged", "neoforge", "*", "neoforge-*-universal.jar"),
                    ("net", "neoforged", "forge", "*", "forge-*-universal.jar"),
                    ("net", "minecraftforge", "forge", "*", "forge-*-universal.jar")):
        found = _newest(glob.glob(os.path.join(base, "libraries", *pattern)), ver)
        if found:
            return found[:1]
    return []


def mod_jars(inst):
    d = inst.mods_dir
    try:
        return [os.path.join(d, f) for f in sorted(os.listdir(d), key=str.lower)
                if f.endswith(".jar") and os.path.isfile(os.path.join(d, f))]
    except OSError:
        return []


def datapack_sources(inst):
    """Folders (holding data/) and zips with the pack's own data overrides, in the order they apply."""
    out = []
    kube = inst.path("kubejs")
    if os.path.isdir(os.path.join(kube, "data")):
        out.append(kube)
    for d in (os.path.join(inst.world_dir, "datapacks"), inst.path("datapacks")):
        try:
            for f in sorted(os.listdir(d), key=str.lower):
                p = os.path.join(d, f)
                if os.path.isdir(os.path.join(p, "data")) or (os.path.isfile(p) and f.endswith(".zip")):
                    out.append(p)
        except OSError:
            pass
    return out


# ---------- mod metadata ----------
def jar_version(read, jarname):
    try:
        mf = read("META-INF/MANIFEST.MF").decode("utf-8", errors="replace")
        m = re.search(r"Implementation-Version:\s*(\S+)", mf)
        if m:
            return m.group(1)
    except KeyError:
        pass
    m = re.search(r"(\d+(?:\.\d+)+[\w.+-]*)\.jar$", jarname)
    return m.group(1) if m else "?"


def _authors(a):
    if isinstance(a, dict):
        return ", ".join(a)
    if isinstance(a, list):
        return ", ".join(x.get("name", "") if isinstance(x, dict) else str(x) for x in a)
    return str(a or "")


def _toml_mods(raw):
    try:
        data = tomllib.loads(raw)
        out = []
        for m in data.get("mods", []) or []:
            out.append({"id": m.get("modId"), "name": m.get("displayName"), "version": m.get("version"),
                        "description": m.get("description"), "authors": _authors(m.get("authors")),
                        "url": m.get("displayURL") or data.get("issueTrackerURL") or ""})
        return out
    except tomllib.TOMLDecodeError:
        out = []
        for block in re.split(r"\[\[mods\]\]", raw)[1:]:
            m = {}
            for key, field in (("modId", "id"), ("displayName", "name"), ("version", "version"),
                               ("description", "description"), ("displayURL", "url"), ("authors", "authors")):
                mm = re.search(rf'^\s*{key}\s*=\s*(?:"""(.*?)"""|\'\'\'(.*?)\'\'\'|"([^"]*)"|\'([^\']*)\')', block,
                               re.S | re.M)
                if mm:
                    m[field] = next(g for g in mm.groups() if g is not None)
            if m.get("id"):
                out.append(m)
        return out


def mod_entries(names, read, jarname):
    """The mods a jar declares, whatever the loader."""
    entries = []
    for name in ("META-INF/neoforge.mods.toml", "META-INF/mods.toml"):
        if name in names:
            entries = _toml_mods(read(name).decode("utf-8", errors="replace"))
            break
    else:
        if "fabric.mod.json" in names:
            d = loose_json(read("fabric.mod.json"))
            if isinstance(d, dict) and d.get("id"):
                c = d.get("contact") or {}
                entries = [{"id": d["id"], "name": d.get("name"), "version": d.get("version"),
                            "description": d.get("description"), "authors": _authors(d.get("authors")),
                            "url": (c.get("homepage") or c.get("sources") or c.get("issues") or "")
                            if isinstance(c, dict) else ""}]
        elif "quilt.mod.json" in names:
            d = loose_json(read("quilt.mod.json"))
            q = d.get("quilt_loader", {}) if isinstance(d, dict) else {}
            if q.get("id"):
                md = q.get("metadata") or {}
                c = md.get("contact") or {}
                entries = [{"id": q["id"], "name": md.get("name"), "version": q.get("version"),
                            "description": md.get("description"), "authors": _authors(md.get("contributors")),
                            "url": (c.get("homepage") or c.get("sources") or "") if isinstance(c, dict) else ""}]
        else:
            for name in ("paper-plugin.yml", "plugin.yml"):
                if name in names:
                    raw = read(name).decode("utf-8", errors="replace")

                    def field(k):
                        m = re.search(rf"^{k}:\s*['\"]?(.*?)['\"]?\s*$", raw, re.M)
                        return m.group(1) if m else ""
                    if field("name"):
                        entries = [{"id": field("name").lower(), "name": field("name"), "version": field("version"),
                                    "description": field("description"), "authors": field("authors") or field("author"),
                                    "url": field("website")}]
                    break
    out = []
    for e in entries:
        mid = str(e.get("id") or "")
        if not mid or mid in NOT_MODS:
            continue
        ver = str(e.get("version") or "")
        if not ver or "$" in ver:
            ver = jar_version(read, jarname)
        out.append({"id": mid, "name": str(e.get("name") or mid), "version": ver,
                    "description": str(e.get("description") or ""), "url": str(e.get("url") or ""),
                    "authors": str(e.get("authors") or "")})
    return out


# ---------- one jar ----------
def _lang_file(data, legacy):
    if not legacy:
        d = loose_json(data)
        return {k: v for k, v in d.items() if isinstance(v, str)} if isinstance(d, dict) else {}
    out = {}
    for line in data.decode("utf-8-sig", errors="replace").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            k, _, v = line.partition("=")
            out[k.strip()] = v.strip()
    return out


def _book_parts(data):
    parts = []

    def walk(o, key=None):
        if isinstance(o, dict):
            for k, v in o.items():
                walk(v, k)
        elif isinstance(o, list):
            for v in o:
                walk(v, key)
        elif isinstance(o, str) and key in TEXT_KEYS:
            parts.append((key, o))
    walk(data)
    return parts


def extract(names, read, jarname, kind, depth=0, outer=None, knowledge=True):
    """One unit from a jar's (or a datapack's) file list."""
    u = {"jar": jarname, "outer": outer, "depth": depth, "kind": kind, "mods": [], "langs": {}, "books": [],
         "recipes": {}, "tags": {}, "loot": {}, "glm": []}
    if knowledge:
        u["mods"] = mod_entries(set(names), read, jarname)
    for n in sorted(names):
        if n.endswith("/"):
            continue
        try:
            if knowledge and n.startswith("assets/"):
                m = re.fullmatch(r"assets/([^/]+)/lang/(en_us\.json|en_us\.lang|en_US\.lang)", n)
                if m:
                    u["langs"].setdefault(m.group(1), {}).update(_lang_file(read(n), n.endswith(".lang")))
                    continue
            if not n.startswith("data/") and not (knowledge and n.startswith("assets/")):
                continue
            parts = n.split("/", 2)
            if len(parts) < 3:
                continue
            ns, rest = parts[1], parts[2]
            if n.startswith("data/") and rest.endswith(".json"):
                rest = rest[:-5]
                if rest.startswith(("recipe/", "recipes/")):
                    d = loose_json(read(n))
                    if d is not None:
                        u["recipes"][f"{ns}:{rest.split('/', 1)[1]}"] = d
                    continue
                if rest.startswith(("tags/item/", "tags/items/")):
                    d = loose_json(read(n))
                    if isinstance(d, dict):
                        tag = f"{ns}:{rest.split('/', 2)[2]}"
                        u["tags"][tag] = (bool(d.get("replace")), list(d.get("values") or []),
                                          list(d.get("remove") or []))
                    continue
                if rest == "loot_modifiers/global_loot_modifiers" and ns in ("neoforge", "forge"):
                    d = loose_json(read(n))
                    if isinstance(d, dict):
                        entries = [e for e in d.get("entries", []) if isinstance(e, str)]
                        u["glm"].append((bool(d.get("replace")), entries))
                    continue
                m = LOOT_PATH.match(rest)
                if m:
                    d = loose_json(read(n))
                    if d is not None:
                        lk = "loot_table" if m.group(1) == "loot_tables" else m.group(1)
                        u["loot"][(lk, f"{ns}:{m.group(2)}")] = d
                    continue
            # guide books and manuals
            if not knowledge:
                continue
            low = n.lower()
            if not any(w in low for w in BOOK_WORDS) or LANG_CODES.search(low) or any(w in low for w in NOT_BOOKS):
                continue
            if low.endswith(".json"):
                d = loose_json(read(n))
                if d is not None:
                    bp = _book_parts(d)
                    if bp:
                        u["books"].append((ns, n, "json", bp))
            elif low.endswith((".md", ".txt")):
                u["books"].append((ns, n, "text", read(n).decode("utf-8", errors="replace")))
        except (KeyError, zipfile.BadZipFile, RuntimeError, OSError):
            continue
    return u


def read_zip(z, jarname, kind, depth=0, outer=None):
    """The units of one jar: itself and the jars bundled in it."""
    names = z.namelist()
    units = [extract(names, z.read, jarname, kind, depth, outer)]
    if depth < 2:
        for n in names:
            if n.startswith(NESTED) and n.endswith(".jar"):
                try:
                    inner = zipfile.ZipFile(io.BytesIO(z.read(n)))
                except (zipfile.BadZipFile, KeyError):
                    continue
                units += read_zip(inner, os.path.basename(n), kind, depth + 1, outer or jarname)
    return units


def read_dir(root, label):
    """A datapack folder (holding data/): only its data, no mod knowledge."""
    files = {}
    for r, _, fs in os.walk(os.path.join(root, "data")):
        for f in fs:
            if f.endswith(".json"):
                p = os.path.join(r, f)
                files[os.path.relpath(p, root).replace(os.sep, "/")] = p

    def read(n):
        with open(files[n], "rb") as fh:
            return fh.read()
    return extract(list(files), read, label, "datapack", knowledge=False)


# ---------- all of them, cached ----------
def _cache_key(path):
    st = os.stat(path)
    raw = f"{EXTRACT_VERSION}|{os.path.basename(path)}|{st.st_size}|{st.st_mtime_ns}"
    return hashlib.sha1(raw.encode()).hexdigest()


def _cached(cache_dir, path, kind, used, inner=None, full=False):
    key = _cache_key(path) + ("-" + hashlib.sha1(inner.encode()).hexdigest()[:8] if inner else "")
    used.add(key)
    cpath = os.path.join(cache_dir, key + ".pickle")
    if not full:
        try:
            with open(cpath, "rb") as f:
                return pickle.load(f), True
        except (OSError, EOFError, pickle.PickleError, AttributeError, ValueError):
            pass
    try:
        with zipfile.ZipFile(path) as z:
            if inner:
                with zipfile.ZipFile(io.BytesIO(z.read(inner))) as iz:
                    units = read_zip(iz, os.path.basename(path), kind)
                    for u in units:
                        u["depth"] = 0
            else:
                units = read_zip(z, os.path.basename(path), kind)
    except (OSError, zipfile.BadZipFile):
        units = []
    os.makedirs(cache_dir, exist_ok=True)
    with open(cpath + ".tmp", "wb") as f:
        pickle.dump(units, f, protocol=pickle.HIGHEST_PROTOCOL)
    fsutil.replace(cpath + ".tmp", cpath)
    return units, False


def load_all(inst, log=print, full=False):
    """Every unit of the pack in load order, and how many jars were read fresh (the rest came from the cache)."""
    cache_dir = os.path.join(inst.knowledge_dir, ".cache", "jars")
    used, units, fresh = set(), [], 0
    van = vanilla_jar(inst)
    if van:
        got, hit = _cached(cache_dir, van[0], "vanilla", used, van[1], full)
        units += got
        fresh += not hit
    else:
        log("No Minecraft server jar found: vanilla item names, recipes and loot are missing.")
    for p in loader_jars(inst):
        got, hit = _cached(cache_dir, p, "loader", used, None, full)
        for u in got:
            u["mods"] = []          # the loader itself isn't one of the pack's mods
        units += got
        fresh += not hit
    jars = mod_jars(inst)
    for i, p in enumerate(jars):
        got, hit = _cached(cache_dir, p, "mod", used, None, full)
        units += got
        if not hit:
            fresh += 1
            if fresh % 50 == 0:
                log(f"read {fresh} jars ({i + 1} of {len(jars)})")
    for p in datapack_sources(inst):
        if os.path.isdir(p):
            units.append(read_dir(p, os.path.relpath(p, inst.server_dir)))
        else:
            try:
                with zipfile.ZipFile(p) as z:
                    u = extract(z.namelist(), z.read, os.path.relpath(p, inst.server_dir), "datapack",
                                knowledge=False)
                    units.append(u)
            except (OSError, zipfile.BadZipFile):
                pass
    # forget jars that are gone
    try:
        for f in os.listdir(cache_dir):
            if f.endswith(".pickle") and f[:-7] not in used:
                os.remove(os.path.join(cache_dir, f))
    except OSError:
        pass
    return units, fresh


def loaded_ids(inst, units):
    """Every mod id the server loads, for recipe conditions like neoforge:mod_loaded."""
    ids = {"minecraft", "c", "common", "neoforge", "forge", "fabric", "quilt"}
    ids.add(inst.cfg.get("loader") or "")
    for u in units:
        ids.update(m["id"] for m in u["mods"])
    return ids
