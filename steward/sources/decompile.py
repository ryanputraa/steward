"""Decompiles the pack's content mods into readable Java, so Claude can search a mod's real code (ranges,
modifiers, formulas, hidden mechanics) in seconds with steward source, instead of decompiling on the spot.

    steward decompile run [--background] [--force]    decompile what's new or changed, then pack and index it
    steward decompile status                         how far it got, and what it is doing now

It runs at the lowest priority and waits while the computer is short of memory, so the server always comes first;
--background starts it detached and returns at once. It is resumable: a mod is finished when its .done marker
records the jar it came from, so an interrupted run picks up where it stopped, and only new or updated jars are
done again (mods taken out of the pack are removed). Libraries (mods that add no items, blocks or guide books)
are skipped. The setting knowledge.decompile decides whether it runs: auto (on computers with 12 GB of memory or
more), on or off; --force runs it anyway.

Vineflower does the main work. Where it couldn't decompile a method or a whole class, CFR has a second go at
those classes, and its version is saved next to Vineflower's as Name.cfr.java. Both decompilers are downloaded
from Maven Central on first use into Steward's runtime folder, and checked against the SHA-1 Maven Central lists.
Java 17 or newer runs Vineflower; with only an older Java, CFR does everything.

The decompiled code stays on this computer, in Steward's sources folder for this server. It is never uploaded or
shared: mods' code belongs to their authors.
"""
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
import zipfile

from steward import config
from steward.sources import index as tri, pack
from steward.world import background
from steward import fsutil

MAVEN = "https://repo1.maven.org/maven2"
DECOMPILERS = {
    "vineflower": ("org/vineflower/vineflower", "1.11.1", "vineflower-{v}.jar"),
    "cfr": ("org/benf/cfr", "0.152", "cfr-{v}.jar"),
}
FAILED = re.compile(r"\$VF: (Couldn't be decompiled|Unable to decompile class)")
CFR_FAILED = ("This method has failed to decompile", "Exception decompiling", "Unable to fully structure code")
PER_MOD = 20 * 60          # seconds one decompiler run may take
MIN_FREE_GB = 2.0          # wait while the computer has less free memory than this (scaled down on small ones)
TEXT = (".json", ".toml", ".snbt", ".mcmeta", ".txt", ".md", ".cfg", ".properties")
BOOK_WORDS = ("patchouli_books", "modonomicon", "/book", "manual", "guide", "documentation", "lexicon", "/docs/")
STAMP_VERSION = "1"        # bump to redo every mod (a better decompile, a new pack format)
WIN = sys.platform.startswith("win")
IDLE_FLAGS = 0x00000040 | 0x08000000 if WIN else 0      # idle priority, no window


class Problem(Exception):
    pass


# ---------- folders and log ----------
def out_dir(inst=None):
    return (inst or config.instance()).sources_dir


def _log_path(inst=None):
    return os.path.join(out_dir(inst), "_progress.log")


def log(msg, inst=None):
    os.makedirs(out_dir(inst), exist_ok=True)
    with open(_log_path(inst), "a", encoding="utf-8") as f:
        f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")


def safe_id(mid):
    return re.sub(r"[^a-z0-9_.\-]", "_", mid.lower()).strip(".") or "mod"


# ---------- which jars are content mods ----------
def mod_ids(z):
    """The mod ids a jar declares, from any loader's metadata (NeoForge, Forge, Fabric, Quilt, Paper/Bukkit)."""
    names = set(z.namelist())
    ids = []
    for name in ("META-INF/neoforge.mods.toml", "META-INF/mods.toml"):
        if name in names:
            raw = z.read(name).decode("utf-8", errors="replace")
            try:
                ids += [str(m.get("modId")) for m in tomllib.loads(raw).get("mods", []) if m.get("modId")]
            except tomllib.TOMLDecodeError:
                ids += re.findall(r'^\s*modId\s*=\s*["\']([^"\']+)["\']', raw, re.M)
    for name, path in (("fabric.mod.json", ("id",)), ("quilt.mod.json", ("quilt_loader", "id"))):
        if name in names:
            try:
                d = json.loads(z.read(name).decode("utf-8", errors="replace"), strict=False)
                for k in path:
                    d = d.get(k) if isinstance(d, dict) else None
                if isinstance(d, str):
                    ids.append(d)
            except ValueError:
                pass
    for name in ("paper-plugin.yml", "plugin.yml"):
        if name in names:
            m = re.search(r"^name:\s*['\"]?([^'\"\n]+)", z.read(name).decode("utf-8", errors="replace"), re.M)
            if m:
                ids.append(m.group(1).strip())
    return [i for i in dict.fromkeys(ids) if i not in ("minecraft", "neoforge", "forge", "fabricloader", "java")]


def is_content(z):
    """True when the jar adds things players see: items or blocks with English names, guide books or manuals, or
    (for server plugins) commands. Libraries and APIs add none of these."""
    names = z.namelist()
    for n in names:
        m = re.fullmatch(r"assets/([^/]+)/lang/en_us\.(json|lang)", n)
        if m:
            ns = m.group(1)
            try:
                raw = z.read(n).decode("utf-8", errors="replace")
            except (KeyError, zipfile.BadZipFile, RuntimeError):
                continue
            if re.search(r'(^|["\s])(item|block|tile)\.' + re.escape(ns) + r"\.", raw, re.M):
                return True
        low = n.lower()
        if not n.endswith("/") and low.startswith(("assets/", "data/")) and any(w in low for w in BOOK_WORDS):
            return True
    for name in ("paper-plugin.yml", "plugin.yml"):
        if name in names:
            raw = z.read(name).decode("utf-8", errors="replace")
            if re.search(r"^(commands|permissions):", raw, re.M):
                return True
    return False


def _inner_jars(z):
    return [n for n in z.namelist() if n.endswith(".jar") and n.startswith(("META-INF/jarjar/", "META-INF/jars/"))]


def find_mods(inst=None):
    """Every mod in the pack: [{"id", "jar", "inner", "size", "mtime", "library"}]. A mod bundled inside another
    jar (jar-in-jar) counts too, unless it also has a jar of its own."""
    inst = inst or config.instance()
    folder = inst.mods_dir
    try:
        jars = sorted(f for f in os.listdir(folder) if f.lower().endswith(".jar"))
    except OSError:
        return []
    also = {str(x).lower() for x in (inst.settings.get("knowledge", {}).get("decompile_also") or [])}
    found, inner_found = {}, {}
    for jf in jars:
        path = os.path.join(folder, jf)
        try:
            st = os.stat(path)
            with zipfile.ZipFile(path) as z:
                ids = mod_ids(z)
                content = is_content(z)
                inner = []
                for n in _inner_jars(z):
                    try:
                        with zipfile.ZipFile(io.BytesIO(z.read(n))) as iz:
                            iids = mod_ids(iz)
                            if iids:
                                inner.append((n, iids[0], is_content(iz)))
                    except (zipfile.BadZipFile, KeyError, RuntimeError):
                        continue
        except (OSError, zipfile.BadZipFile):
            continue
        mid = ids[0] if ids else re.sub(r"[-_ ]?v?\d[\w.+\-]*$", "", jf[:-4]) or jf[:-4]
        found[mid] = {"id": mid, "jar": path, "inner": None, "size": st.st_size, "mtime": int(st.st_mtime),
                      "library": not (content or mid.lower() in also)}
        for n, iid, icontent in inner:
            inner_found.setdefault(iid, {"id": iid, "jar": path, "inner": n, "size": st.st_size,
                                         "mtime": int(st.st_mtime), "library": not (icontent or iid.lower() in also)})
    for iid, e in inner_found.items():
        if iid not in found:
            found[iid] = e
    return sorted(found.values(), key=lambda e: e["id"])


def stamp(entry):
    return (f"{os.path.basename(entry['jar'])} {entry['inner'] or ''} {entry['size']} {entry['mtime']} "
            f"v{STAMP_VERSION}")


def is_done(dest, entry):
    try:
        with open(os.path.join(dest, ".done"), encoding="utf-8") as f:
            return f.read() == stamp(entry)
    except OSError:
        return False


# ---------- tools: Java and the decompilers ----------
def _sha1(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def _fetch(url, timeout=60, tries=3):
    """The bytes at url. A busy answer (429, 5xx) is tried again a little later."""
    import urllib.error
    from steward import __version__
    req = urllib.request.Request(url, headers={"User-Agent": f"Steward/{__version__}"})
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if attempt + 1 >= tries or not (e.code == 429 or e.code >= 500):
                raise
            time.sleep(5 * 3 ** attempt)


def decompiler(name, fetch=_fetch):
    """Path of a decompiler jar, downloaded from Maven Central the first time and checked against its SHA-1."""
    group, ver, pattern = DECOMPILERS[name]
    fname = pattern.format(v=ver)
    folder = os.path.join(config.runtime_dir(), "decompilers")
    path = os.path.join(folder, fname)
    if os.path.exists(path):
        return path
    os.makedirs(folder, exist_ok=True)
    url = f"{MAVEN}/{group}/{ver}/{fname}"
    try:
        want = fetch(url + ".sha1").decode("ascii", errors="replace").strip().split()[0].lower()
        data = fetch(url, timeout=300)
    except OSError as e:
        raise Problem(f"Couldn't download {name} from Maven Central ({e}). Decompiling needs the internet once.")
    if not re.fullmatch(r"[0-9a-f]{40}", want) or hashlib.sha1(data).hexdigest() != want:
        raise Problem(f"The {name} download didn't match the checksum Maven Central lists; not using it.")
    tmp = path + ".part"
    with open(tmp, "wb") as f:
        f.write(data)
    fsutil.replace(tmp, path)
    return path


_java_cache = {}


def java_major(java):
    if java in _java_cache:
        return _java_cache[java]
    major = 0
    try:
        r = subprocess.run([java, "-version"], capture_output=True, text=True, errors="replace", timeout=30,
                           creationflags=IDLE_FLAGS)
        m = re.search(r'version "(\d+)(?:\.(\d+))?', r.stderr + r.stdout)
        if m:
            major = int(m.group(2)) if m.group(1) == "1" else int(m.group(1))
    except (OSError, subprocess.SubprocessError):
        pass
    _java_cache[java] = major
    return major


def find_java(inst=None):
    """(java, major version): the newest of Steward's own Java runtimes, the server's Java, or java on PATH."""
    inst = inst or config.instance()
    exe = "java.exe" if WIN else "java"
    cands = []
    root = os.path.join(config.runtime_dir(), "java")
    try:
        for d in sorted(os.listdir(root), key=lambda s: -int(s) if s.isdigit() else 0):
            for c in (os.path.join(root, d, "bin", exe), os.path.join(root, d, "Contents", "Home", "bin", exe)):
                if os.path.exists(c):
                    cands.append(c)
    except OSError:
        pass
    try:
        from steward import server
        cands.append(server.java_path(inst))
    except Exception:
        pass
    if shutil.which("java"):
        cands.append(shutil.which("java"))
    best = (None, 0)
    for c in dict.fromkeys(cands):
        v = java_major(c)
        if v > best[1]:
            best = (c, v)
        if v >= 17:
            return c, v
    return best


def _run(cmd, timeout, **kw):
    kw.setdefault("creationflags", IDLE_FLAGS)
    return subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=timeout, **kw)


# ---------- one mod ----------
def extract(entry):
    """(path of the mod's own jar, temp file to delete afterwards or None)."""
    if not entry["inner"]:
        return entry["jar"], None
    with zipfile.ZipFile(entry["jar"]) as z:
        tmp = tempfile.NamedTemporaryFile(suffix=".jar", delete=False)
        tmp.write(z.read(entry["inner"]))
        tmp.close()
    return tmp.name, tmp.name


def copy_text_files(jar, dest):
    """The jar's data and asset text files (loot tables, worldgen, configs, English lang) under dest/_files."""
    with zipfile.ZipFile(jar) as z:
        for n in z.namelist():
            low = n.lower()
            if n.endswith("/") or ".." in n.split("/"):
                continue
            if low.endswith(TEXT) and ("/lang/" not in low or low.endswith("/lang/en_us.json")):
                target = os.path.join(dest, "_files", *n.split("/"))
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with open(target, "wb") as f:
                    f.write(z.read(n))


def failed_classes(dest):
    """Classes Vineflower couldn't fully decompile (dotted names)."""
    out = []
    for root, dirs, files in os.walk(dest):
        rel_root = os.path.relpath(root, dest)
        if rel_root.split(os.sep)[0] == "_files":
            dirs[:] = []
            continue
        for f in files:
            if not f.endswith(".java") or f.endswith(".cfr.java"):
                continue
            p = os.path.join(root, f)
            try:
                with open(p, encoding="utf-8", errors="replace") as fh:
                    if FAILED.search(fh.read()):
                        out.append(os.path.relpath(p, dest)[:-len(".java")].replace(os.sep, "."))
            except OSError:
                continue
    return sorted(set(out))


def second_pass(mid, jar, dest, java, inst=None):
    """Classes Vineflower couldn't fully decompile get a second try with CFR, saved as Name.cfr.java."""
    failed = failed_classes(dest)
    if not failed:
        return
    out = tempfile.mkdtemp(prefix="steward-cfr-")
    try:
        background.wait_for_memory(MIN_FREE_GB, max_wait_s=None, poll_s=30)
        pattern = "^(" + "|".join(re.escape(c) for c in failed) + r")(\$.*)?$"
        _run([java, "-Xmx1g", "-jar", decompiler("cfr"), jar, "--jarfilter", pattern, "--outputdir", out,
              "--silent", "true"], PER_MOD)
        complete = partial = missing = 0
        for c in failed:
            src = os.path.join(out, *c.split(".")) + ".java"
            if not os.path.exists(src):
                missing += 1
                continue
            text = open(src, encoding="utf-8", errors="replace").read()
            if any(m in text for m in CFR_FAILED):
                partial += 1
            else:
                complete += 1
            with open(os.path.join(dest, *c.split(".")) + ".cfr.java", "w", encoding="utf-8") as f:
                f.write("// Second decompile, with CFR: Vineflower couldn't fully decompile this class (see "
                        + c.split(".")[-1] + ".java).\n" + text)
        log(f"{mid}: CFR second pass on {len(failed)} classes: {complete} complete, {partial} still partly missing"
            + (f", {missing} not produced" if missing else ""), inst)
    except subprocess.TimeoutExpired:
        log(f"{mid}: CFR second pass gave up after {PER_MOD // 60} min", inst)
    finally:
        shutil.rmtree(out, ignore_errors=True)


def _move_tree(src, dest):
    for name in os.listdir(src):
        s, d = os.path.join(src, name), os.path.join(dest, name)
        if os.path.isdir(s) and os.path.isdir(d):
            _move_tree(s, d)
        else:
            shutil.move(s, d)


def decompile_one(entry, inst=None, java=None):
    """Decompiles, packs and indexes one mod. True when it is finished."""
    inst = inst or config.instance()
    mid = safe_id(entry["id"])
    dest = os.path.join(out_dir(inst), mid)
    if is_done(dest, entry):
        return finish(dest, inst)
    java, major = java or find_java(inst)
    if not java:
        raise Problem("No Java found to run the decompiler with.")
    shutil.rmtree(dest, ignore_errors=True)
    os.makedirs(dest)
    tmp = None
    try:
        jar, tmp = extract(entry)
        t0 = time.time()
        heap = "-Xmx1g" if os.path.getsize(jar) > 4_000_000 else "-Xmx600m"
        background.wait_for_memory(MIN_FREE_GB, max_wait_s=None, poll_s=30)
        r = None
        try:
            if major >= 17:
                # -mpm: give up on any single method after 30 s instead of hanging the whole mod
                r = _run([java, heap, "-jar", decompiler("vineflower"), "-dgs=1", "-mpm=30", "-log=ERROR", jar, dest],
                         PER_MOD)
                inner = os.path.join(dest, os.path.basename(jar))
                if os.path.isfile(inner) and inner.endswith(".jar"):   # some versions write a jar, not a folder
                    with zipfile.ZipFile(inner) as z:
                        z.extractall(dest)
                    os.remove(inner)
                elif os.path.isdir(inner):
                    _move_tree(inner, dest)
                    shutil.rmtree(inner, ignore_errors=True)
            else:
                r = _run([java, heap, "-jar", decompiler("cfr"), jar, "--outputdir", dest, "--silent", "true"], PER_MOD)
        except subprocess.TimeoutExpired:
            log(f"{mid}: gave up after {PER_MOD // 60} min; what was decompiled so far is kept", inst)
        copy_text_files(jar, dest)
        classes = sum(len([f for f in fs if f.endswith(".java")]) for _, _, fs in os.walk(dest))
        log(f"{mid}: {classes} classes in {time.time() - t0:.0f} s"
            + (f" (decompiler said: {r.stderr.strip()[:200]})" if r is not None and r.returncode else ""), inst)
        if major >= 17:
            second_pass(mid, jar, dest, java, inst)
        with open(os.path.join(dest, ".done"), "w", encoding="utf-8") as f:
            f.write(stamp(entry))
    finally:
        if tmp:
            try:
                os.remove(tmp)
            except OSError:
                pass
    return finish(dest, inst)


def finish(dest, inst=None):
    """Packs a decompiled mod and builds its trigram index, whichever is still missing."""
    mid = os.path.basename(dest)
    if not pack.is_packed(dest):
        background.wait_for_memory(MIN_FREE_GB, max_wait_s=None, poll_s=30)
        if not pack.pack(dest, lambda m: log(m, inst)):
            return False
    if not tri.fresh(dest):
        t = time.time()
        n, size = tri.build(dest)
        log(f"{mid}: indexed {n} files in {time.time() - t:.1f} s ({size / 2 ** 20:.1f} MB)", inst)
    return True


# ---------- the whole pack ----------
def _pid_file(inst=None):
    return os.path.join(out_dir(inst), "_run.pid")


def running(inst=None):
    try:
        pid = int(open(_pid_file(inst)).read().split()[0])
    except (OSError, ValueError, IndexError):
        return None
    return pid if pid != os.getpid() and background.alive(pid) else None


def allowed(inst=None):
    """(allowed, reason) from the knowledge.decompile setting."""
    inst = inst or config.instance()
    mode = str((inst.settings.get("knowledge") or {}).get("decompile", "off")).lower()
    if mode == "off":
        return False, "decompiling is turned off in the settings (knowledge.decompile)"
    if mode == "auto":
        total = background.total_gb()
        if total is not None and total < 12:
            return False, (f"this computer has {total:.0f} GB of memory, and decompiling is only automatic from "
                           f"12 GB (knowledge.decompile: on turns it on)")
    return True, ""


def run(inst=None, force=False, quiet=False):
    inst = inst or config.instance()
    ok, why = allowed(inst)
    if not ok and not force:
        if not quiet:
            print(f"Not decompiling: {why}. `steward decompile run --force` runs it anyway.")
        return 0
    pid = running(inst)
    if pid:
        if not quiet:
            print(f"Decompiling is already running (process {pid}); steward decompile status shows how far it got.")
        return 0
    background.lower_priority()
    root = out_dir(inst)
    os.makedirs(root, exist_ok=True)
    with open(_pid_file(inst), "w") as f:
        f.write(str(os.getpid()))
    try:
        mods = find_mods(inst)
        content = [m for m in mods if not m["library"]]
        wanted = {safe_id(m["id"]) for m in content}
        for d in os.listdir(root):                     # mods taken out of the pack (or now libraries)
            p = os.path.join(root, d)
            if os.path.isdir(p) and not d.startswith(("_", ".")) and d not in wanted:
                shutil.rmtree(p, ignore_errors=True)
                log(f"{d}: removed (no longer in the pack)", inst)
        todo = [m for m in content if not (is_done(os.path.join(root, safe_id(m["id"])), m)
                                           and pack.is_packed(os.path.join(root, safe_id(m["id"])))
                                           and tri.fresh(os.path.join(root, safe_id(m["id"]))))]
        todo.sort(key=lambda m: -m["size"])            # the long ones first, so they aren't left for the end
        if not todo:
            if not quiet:
                print(f"All {len(content)} content mods are decompiled and indexed "
                      f"({len(mods) - len(content)} libraries skipped).")
            return 0
        java = find_java(inst)
        if not java[0]:
            raise Problem("No Java found to run the decompiler with.")
        log(f"starting: {len(todo)} of {len(content)} content mods to do, Java {java[1]}", inst)
        if not quiet:
            print(f"Decompiling {len(todo)} mods at low priority; steward decompile status shows progress.")
        t0, done = time.time(), 0
        for m in todo:
            try:
                if decompile_one(m, inst, java):
                    done += 1
            except Problem:
                raise
            except Exception as e:
                log(f"{safe_id(m['id'])}: failed: {e!r}", inst)
        log(f"finished {done} of {len(todo)} in {(time.time() - t0) / 60:.0f} min", inst)
        if not quiet:
            print(f"Done: {done} of {len(todo)} mods decompiled and indexed.")
        return 0
    except Problem as e:
        log(f"stopped: {e}", inst)
        if not quiet:
            print(e)
        return 1
    finally:
        try:
            os.remove(_pid_file(inst))
        except OSError:
            pass


def status(inst=None):
    inst = inst or config.instance()
    root = out_dir(inst)
    mods = find_mods(inst)
    content = [m for m in mods if not m["library"]]
    done = packed = indexed = 0
    for m in content:
        dest = os.path.join(root, safe_id(m["id"]))
        if is_done(dest, m):
            done += 1
            packed += pack.is_packed(dest)
            indexed += tri.fresh(dest)
    lines = [f"{len(mods)} mods in the pack: {len(content)} with content, {len(mods) - len(content)} libraries "
             f"skipped. {done} decompiled, {indexed} searchable."]
    pid = running(inst)
    ok, why = allowed(inst)
    if pid:
        lines.append(f"Running now (process {pid}).")
    elif done < len(content):
        lines.append(f"Not running. {why[0].upper() + why[1:]}." if not ok else
                     "Not running; `steward decompile run --background` does the rest.")
    try:
        with open(_log_path(inst), encoding="utf-8") as f:
            tail = f.read().splitlines()[-8:]
        if tail:
            lines.append("Latest:")
            lines += ["  " + t for t in tail]
    except OSError:
        pass
    return "\n".join(lines)


def main(a):
    if not a or a[0] not in ("run", "status"):
        print(__doc__)
        return 1
    inst = config.instance()
    if a[0] == "status":
        print(status(inst))
        return 0
    force = "--force" in a
    if "--background" in a:
        ok, why = allowed(inst)
        if not ok and not force:
            print(f"Not decompiling: {why}. Add --force to run it anyway.")
            return 0
        pid = running(inst)
        if pid:
            print(f"Decompiling is already running (process {pid}).")
            return 0
        pid = background.spawn(["decompile", "run", "--quiet"] + (["--force"] if force else []),
                               os.path.join(out_dir(inst), "_background.log"))
        print(f"Decompiling in the background at low priority (process {pid}); steward decompile status shows "
              f"progress.")
        return 0
    return run(inst, force=force, quiet="--quiet" in a)
