"""Modpacks from Modrinth and CurseForge: search, versions, and installing one as a server.

    packs.search("modrinth", "cobblemon")       -> [{"source", "id", "slug", "title", "description", "icon_url",
                                                     "downloads", "loaders", "mc_versions", "url", "author"}]
    packs.versions("modrinth", project_id)      -> [{"id", "name", "mc_versions", "loaders", "date", "type",
                                                     "server_pack"}]   newest first
    plan = packs.resolve("modrinth", project_id, version_id, workdir, progress)
    result = packs.install(plan, server_dir, java, progress)   # {"manual": [...], "skipped": [...], "info": {...}}

Modrinth: the .mrpack's modrinth.index.json lists every file with its hashes and where it may be downloaded from;
files whose env.server is "unsupported" are client-only and skipped; overrides/ then server-overrides/ are
copied on top. CurseForge needs an API key of the user's own (secrets/curseforge_key; Steward ships none). A pack
with an official server pack is installed from it. Otherwise its manifest.json is followed: a mod is downloaded
only when its author allows third-party distribution; the others are listed with their pages so the user can
download them by hand into mods/. Nothing is scraped, bundled or passed on.
"""
import concurrent.futures
import json
import os
import re
import shutil
import urllib.parse
import zipfile

from steward.install import keys, loaders, net, util
from steward.install.net import UserError

MODRINTH = "https://api.modrinth.com/v2"
CURSEFORGE = "https://api.curseforge.com"
CF_GAME = 432            # Minecraft
CF_MODPACKS = 4471       # the Modpacks class
CF_MODS = 6
CF_PLUGINS = 5
CF_LOADERS = {1: "forge", 4: "fabric", 5: "quilt", 6: "neoforge"}
MODRINTH_HOSTS = ("cdn.modrinth.com", "github.com", "raw.githubusercontent.com", "gitlab.com")
MR_LOADERS = {"forge": "forge", "neoforge": "neoforge", "fabric-loader": "fabric", "quilt-loader": "quilt"}
KNOWN_LOADERS = ("fabric", "forge", "neoforge", "quilt", "paper", "purpur", "bukkit", "spigot", "folia")
MANUAL_FILE = "STEWARD-DOWNLOAD-THESE-MODS.txt"
WORKERS = 6


def _key(v):
    return [(0, int(x), "") if x.isdigit() else (-1, 0, x) for x in re.split(r"[.\-+_]", v)]


def _check_source(source):
    if source not in ("modrinth", "curseforge"):
        raise UserError("Pick Modrinth or CurseForge.")


# ---------- CurseForge key ----------
def curseforge_key():
    return keys.read("curseforge_key")


def set_curseforge_key(key):
    key = (key or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9$./_\-]{20,200}", key):
        raise UserError("That doesn't look like a CurseForge API key.")
    keys.write("curseforge_key", key)


def _cf(path, data=None):
    key = curseforge_key()
    if not key:
        raise UserError("CurseForge needs an API key of your own: get one at https://console.curseforge.com/ and save "
                        "it in the panel's Setup (pick CurseForge) or with  steward install curseforge-key  (Steward "
                        "doesn't ship one). Modrinth needs none.")
    try:
        return net.fetch_json(CURSEFORGE + path, {"x-api-key": key}, data=data, method="POST" if data else None)
    except net.NetError as e:
        if e.status in (401, 403):
            raise UserError("CurseForge refused the API key. Check it in the CurseForge console and save it again.")
        raise


# ---------- search and versions ----------
def search(source, query, limit=20):
    _check_source(source)
    limit = max(1, min(50, int(limit or 20)))
    if source == "modrinth":
        facets = json.dumps([["project_type:modpack"],
                             ["server_side:required", "server_side:optional", "server_side:unknown"]])
        q = urllib.parse.urlencode({"query": query or "", "limit": limit, "facets": facets,
                                    "index": "relevance" if query else "downloads"})
        d = net.fetch_json(f"{MODRINTH}/search?{q}")
        return [{"source": "modrinth", "id": h.get("project_id"), "slug": h.get("slug") or "",
                 "title": h.get("title") or "", "description": h.get("description") or "",
                 "icon_url": h.get("icon_url") or "", "downloads": h.get("downloads"),
                 "loaders": [c for c in (h.get("categories") or []) if c in KNOWN_LOADERS],
                 "mc_versions": sorted([v for v in h.get("versions") or [] if loaders._release_like(v)], key=_key),
                 "url": f"https://modrinth.com/modpack/{h.get('slug') or h.get('project_id')}",
                 "author": h.get("author") or ""} for h in d.get("hits") or []]
    q = urllib.parse.urlencode({"gameId": CF_GAME, "classId": CF_MODPACKS, "searchFilter": query or "",
                                "pageSize": limit, "sortField": 2 if not query else 1, "sortOrder": "desc"})
    d = _cf(f"/v1/mods/search?{q}")
    out = []
    for m in d.get("data") or []:
        idx = m.get("latestFilesIndexes") or []
        out.append({"source": "curseforge", "id": str(m.get("id")), "slug": m.get("slug") or "",
                    "title": m.get("name") or "", "description": m.get("summary") or "",
                    "icon_url": (m.get("logo") or {}).get("thumbnailUrl") or "", "downloads": m.get("downloadCount"),
                    "loaders": sorted({CF_LOADERS[i["modLoader"]] for i in idx if i.get("modLoader") in CF_LOADERS}),
                    "mc_versions": sorted({i["gameVersion"] for i in idx if loaders._release_like(i.get("gameVersion") or "")},
                                          key=_key),
                    "url": (m.get("links") or {}).get("websiteUrl") or "",
                    "author": ", ".join(a.get("name", "") for a in m.get("authors") or [])})
    return out


def versions(source, pid):
    _check_source(source)
    if source == "modrinth":
        rows = net.fetch_json(f"{MODRINTH}/project/{urllib.parse.quote(str(pid), safe='')}/version")
        return [{"id": v["id"], "name": v.get("name") or v.get("version_number") or v["id"],
                 "version_number": v.get("version_number") or "", "mc_versions": v.get("game_versions") or [],
                 "loaders": v.get("loaders") or [], "date": v.get("date_published") or "",
                 "type": v.get("version_type") or "release", "server_pack": None} for v in rows or []]
    if not str(pid).isdigit():
        raise UserError("That isn't a CurseForge project id.")
    d = _cf(f"/v1/mods/{pid}/files?pageSize=50")
    files = [f for f in d.get("data") or [] if not f.get("isServerPack")]
    files.sort(key=lambda f: f.get("fileDate") or "", reverse=True)
    return [{"id": str(f["id"]), "name": f.get("displayName") or f.get("fileName") or str(f["id"]),
             "mc_versions": [g for g in f.get("gameVersions") or [] if loaders._release_like(g)],
             "loaders": [g.lower() for g in f.get("gameVersions") or [] if g.lower() in KNOWN_LOADERS],
             "date": f.get("fileDate") or "", "type": {1: "release", 2: "beta", 3: "alpha"}.get(f.get("releaseType"), ""),
             "server_pack": bool(f.get("serverPackFileId"))} for f in files]


# ---------- resolving a version to an install plan ----------
def resolve(source, pid, version, workdir, progress=None):
    """Downloads what the install needs into workdir and reads the pack. Returns a plan dict (see install)."""
    _check_source(source)
    os.makedirs(workdir, exist_ok=True)
    if source == "modrinth":
        return _resolve_modrinth(pid, version, workdir, progress)
    return _resolve_curseforge(pid, version, workdir, progress)


def _resolve_modrinth(pid, version, workdir, progress):
    project = net.fetch_json(f"{MODRINTH}/project/{urllib.parse.quote(str(pid), safe='')}")
    if not version:
        vs = versions("modrinth", pid)
        if not vs:
            raise UserError("That modpack has no versions to install.")
        version = vs[0]["id"]
    v = net.fetch_json(f"{MODRINTH}/version/{urllib.parse.quote(str(version), safe='')}")
    if v.get("project_id") and project.get("id") and v["project_id"] != project["id"]:
        raise UserError("That version belongs to another project.")
    files = [f for f in v.get("files") or [] if (f.get("filename") or "").endswith(".mrpack")]
    files.sort(key=lambda f: not f.get("primary"))
    if not files:
        raise UserError("That modpack version has no .mrpack file.")
    f = files[0]
    if not _allowed_host(f["url"], MODRINTH_HOSTS):
        raise UserError("The .mrpack isn't on Modrinth's own download site, so Steward won't use it.")
    archive = os.path.join(workdir, "pack.mrpack")
    util.report(progress, 0.0, f"Downloading {project.get('title') or pid} {v.get('version_number') or ''}")
    net.download(f["url"], archive, sha1=(f.get("hashes") or {}).get("sha1"),
                 sha512=(f.get("hashes") or {}).get("sha512"), size=f.get("size"), progress=util.bytes_cb(progress))
    index = read_mrpack_index(archive)
    deps = index.get("dependencies") or {}
    loader, lv = "vanilla", ""
    for k, name in MR_LOADERS.items():
        if deps.get(k):
            loader, lv = name, deps[k]
    return {"source": "modrinth", "id": project.get("id") or pid, "slug": project.get("slug") or str(pid),
            "title": project.get("title") or index.get("name") or str(pid), "version": v.get("id") or version,
            "version_name": v.get("name") or v.get("version_number") or "", "kind": "mrpack", "archive": archive,
            "mc_version": deps.get("minecraft") or "", "loader": loader, "loader_version": lv}


def read_mrpack_index(archive):
    try:
        with zipfile.ZipFile(archive) as z:
            index = json.loads(z.read("modrinth.index.json").decode("utf-8"))
    except (KeyError, zipfile.BadZipFile, ValueError) as e:
        raise UserError(f"The .mrpack couldn't be read ({e}).")
    if index.get("formatVersion") != 1 or index.get("game") != "minecraft":
        raise UserError("This .mrpack is in a format Steward doesn't know.")
    return index


def _cf_versions_of(f):
    gv = f.get("gameVersions") or []
    mc = sorted([g for g in gv if loaders._release_like(g)], key=_key)
    loader = next((g.lower() for g in gv if g.lower() in ("neoforge", "forge", "fabric", "quilt")), "")
    return (mc[-1] if mc else ""), loader


def _resolve_curseforge(pid, version, workdir, progress):
    if not str(pid).isdigit():
        raise UserError("That isn't a CurseForge project id.")
    mod = _cf(f"/v1/mods/{pid}")["data"]
    if not version:
        vs = versions("curseforge", pid)
        if not vs:
            raise UserError("That modpack has no files to install.")
        version = vs[0]["id"]
    if not str(version).isdigit():
        raise UserError("That isn't a CurseForge file id.")
    f = _cf(f"/v1/mods/{pid}/files/{version}")["data"]
    mc, loader = _cf_versions_of(f)
    plan = {"source": "curseforge", "id": str(pid), "slug": mod.get("slug") or str(pid), "title": mod.get("name") or "",
            "version": str(version), "version_name": f.get("displayName") or "", "mc_version": mc, "loader": loader,
            "loader_version": "", "page": (mod.get("links") or {}).get("websiteUrl") or ""}
    if f.get("serverPackFileId"):
        sp = _cf(f"/v1/mods/{pid}/files/{f['serverPackFileId']}")["data"]
        archive = os.path.join(workdir, "serverpack.zip")
        util.report(progress, 0.0, f"Downloading the official server pack: {sp.get('displayName') or sp.get('fileName')}")
        _cf_download(pid, sp, archive, progress)
        plan.update(kind="cf_serverpack", archive=archive)
        return plan
    archive = os.path.join(workdir, "pack.zip")
    util.report(progress, 0.0, f"Downloading {plan['title']} {plan['version_name']} (no server pack, using its manifest)")
    _cf_download(pid, f, archive, progress)
    manifest = read_cf_manifest(archive)
    m = manifest.get("minecraft") or {}
    plan["mc_version"] = m.get("version") or mc
    ml = next((x for x in m.get("modLoaders") or [] if x.get("primary")), None) or (m.get("modLoaders") or [{}])[0]
    if ml.get("id"):
        name, _, ver = ml["id"].partition("-")
        plan["loader"], plan["loader_version"] = name.lower(), ver
    plan.update(kind="cf_manifest", archive=archive)
    return plan


def _cf_sha1(f):
    return next((h.get("value") for h in f.get("hashes") or [] if h.get("algo") == 1), None)


def _cf_download(pid, f, dest, progress=None):
    url = f.get("downloadUrl")
    if not url:
        try:
            url = _cf(f"/v1/mods/{pid}/files/{f['id']}/download-url").get("data")
        except net.NetError:
            url = None
    if not url:
        raise UserError("CurseForge doesn't allow this file to be downloaded by other apps; download it from its page "
                        "instead.")
    net.download(url, dest, sha1=_cf_sha1(f), size=f.get("fileLength"), progress=util.bytes_cb(progress))


def read_cf_manifest(archive):
    try:
        with zipfile.ZipFile(archive) as z:
            return json.loads(z.read("manifest.json").decode("utf-8"))
    except (KeyError, zipfile.BadZipFile, ValueError) as e:
        raise UserError(f"The pack's manifest.json couldn't be read ({e}).")


# ---------- installing ----------
def install(plan, server_dir, java, progress=None):
    """Installs a resolved pack into server_dir: the loader (when needed), the files, the overrides.

    Returns {"manual": [{"name", "file", "url", "why"}], "skipped": [paths], "info": detect info}.
    """
    os.makedirs(server_dir, exist_ok=True)
    kind = plan["kind"]
    if kind == "mrpack":
        return _install_mrpack(plan, server_dir, java, progress)
    if kind == "cf_serverpack":
        return _install_cf_serverpack(plan, server_dir, java, progress)
    if kind == "cf_manifest":
        return _install_cf_manifest(plan, server_dir, java, progress)
    raise UserError(f"Unknown kind of pack: {kind}")


def _loader(plan, server_dir, java, progress):
    if plan["loader"] == "neoforge" and plan["mc_version"] == "1.20.1":
        raise UserError("This pack uses NeoForge for Minecraft 1.20.1, which Steward can't install yet. Use the "
                        "pack's server files instead.")
    return loaders.install(plan["loader"] or "vanilla", plan["mc_version"], plan["loader_version"], server_dir, java,
                           progress)


def _allowed_host(url, hosts):
    u = urllib.parse.urlparse(url)
    return u.scheme == "https" and (u.hostname or "") in hosts


def _parallel(jobs, progress, label):
    """Runs (callable) jobs a few at a time, reporting a count. Raises the first error after the rest finish."""
    total = len(jobs)
    if not total:
        return
    done, errors = 0, []
    with concurrent.futures.ThreadPoolExecutor(WORKERS) as ex:
        futs = [ex.submit(j) for j in jobs]
        for fut in concurrent.futures.as_completed(futs):
            done += 1
            try:
                fut.result()
            except Exception as e:       # noqa: BLE001 - reported together below
                errors.append(e)
            if done % 10 == 0 or done == total:
                util.report(progress, done / total, f"{label}: {done} of {total}")
    if errors:
        raise errors[0]


def _install_mrpack(plan, server_dir, java, progress):
    index = read_mrpack_index(plan["archive"])
    util.report(progress, 0.0, f"Installing {plan['loader']} {plan['loader_version']} for Minecraft {plan['mc_version']}")
    info = _loader(plan, server_dir, java, util.scaled(progress, 0.0, 0.3))
    skipped, manual, jobs = [], [], []
    for f in index.get("files") or []:
        rel = f.get("path") or ""
        dest = util.safe_join(server_dir, rel)
        if ((f.get("env") or {}).get("server") or "required") == "unsupported":
            skipped.append(rel)
            continue
        hashes = f.get("hashes") or {}
        if not hashes.get("sha1") and not hashes.get("sha512"):
            raise UserError(f"{rel} has no checksum in the pack, so Steward won't download it.")
        urls = [u for u in f.get("downloads") or [] if _allowed_host(u, MODRINTH_HOSTS)]
        if not urls:
            manual.append({"name": os.path.basename(rel), "file": rel, "url": (f.get("downloads") or [""])[0],
                           "why": "not on a download site Modrinth allows"})
            continue
        jobs.append(lambda urls=urls, dest=dest, h=hashes, size=f.get("fileSize"):
                    _download_any(urls, dest, h.get("sha1"), h.get("sha512"), size))
    util.report(progress, 0.3, f"Downloading {len(jobs)} files ({len(skipped)} client-only files skipped)")
    _parallel(jobs, util.scaled(progress, 0.3, 0.92), "Downloaded")
    util.report(progress, 0.93, "Copying the pack's settings and files")
    for prefix in ("overrides/", "server-overrides/"):
        util.extract_zip(plan["archive"], server_dir, prefix=prefix)
    return _finish(plan, server_dir, info, manual, skipped, progress)


def _download_any(urls, dest, sha1, sha512, size):
    last = None
    for u in urls:
        try:
            return net.download(u, dest, sha1=sha1, sha512=sha512, size=size)
        except net.HashMismatch:
            raise
        except net.NetError as e:
            last = e
    raise last


def _install_cf_serverpack(plan, server_dir, java, progress):
    util.report(progress, 0.0, "Unpacking the server pack")
    tmp = os.path.join(server_dir, ".steward-unpack")
    shutil.rmtree(tmp, ignore_errors=True)
    util.extract_zip(plan["archive"], tmp)
    util.move_contents(util.single_top_dir(tmp), server_dir)
    shutil.rmtree(tmp, ignore_errors=True)
    from steward import detect
    info = detect.server(server_dir)
    if not info.get("launch"):
        # many server packs ship the loader's installer, or only a script that runs it
        inst = [n for n in os.listdir(server_dir) if re.fullmatch(r"(neo)?forge-.*-installer\.jar", n)]
        if inst and java:
            util.report(progress, 0.3, f"Running {inst[0]} from the server pack")
            util.run_logged([java, "-jar", inst[0], "--installServer", server_dir], cwd=server_dir,
                            progress=lambda f, m: util.report(progress, None, m))
            info = detect.server(server_dir)
    if not info.get("launch") and plan.get("loader") and plan.get("mc_version"):
        util.report(progress, 0.3, "Installing the loader the pack needs")
        info = _loader(plan, server_dir, java, util.scaled(progress, 0.3, 0.9))
    return _finish(plan, server_dir, info, [], [], progress)


def _install_cf_manifest(plan, server_dir, java, progress):
    manifest = read_cf_manifest(plan["archive"])
    info = _loader(plan, server_dir, java, util.scaled(progress, 0.0, 0.3))
    entries = [e for e in manifest.get("files") or [] if e.get("required", True)]
    pids = sorted({int(e["projectID"]) for e in entries})
    fids = [int(e["fileID"]) for e in entries]
    mods, files = {}, {}
    for i in range(0, len(pids), 500):
        for m in _cf("/v1/mods", {"modIds": pids[i:i + 500]}).get("data") or []:
            mods[m["id"]] = m
    for i in range(0, len(fids), 500):
        for f in _cf("/v1/mods/files", {"fileIds": fids[i:i + 500]}).get("data") or []:
            files[f["id"]] = f
    manual, skipped, jobs = [], [], []
    for e in entries:
        m, f = mods.get(int(e["projectID"]), {}), files.get(int(e["fileID"]))
        name = m.get("name") or str(e["projectID"])
        page = (m.get("links") or {}).get("websiteUrl") or ""
        if not f:
            manual.append({"name": name, "file": "", "url": page, "why": "CurseForge didn't return the file"})
            continue
        gv = f.get("gameVersions") or []
        if "Client" in gv and "Server" not in gv:
            skipped.append(f.get("fileName") or name)
            continue
        cls = m.get("classId")
        folder = "plugins" if cls == CF_PLUGINS else "mods" if cls in (CF_MODS, None) else None
        if folder is None:
            skipped.append(f.get("fileName") or name)       # resource packs, shaders: client side only
            continue
        fname = os.path.basename(f.get("fileName") or "")
        if not fname or fname != f.get("fileName"):
            manual.append({"name": name, "file": f.get("fileName") or "", "url": page, "why": "odd file name"})
            continue
        if m.get("allowModDistribution") is not True:
            manual.append({"name": name, "file": fname, "url": f"{page}/files/{f['id']}" if page else "",
                           "folder": folder, "why": "its author doesn't allow other apps to download it"})
            continue
        dest = util.safe_join(server_dir, f"{folder}/{fname}")
        jobs.append(lambda pid=m.get("id") or e["projectID"], f=f, dest=dest: _cf_download(pid, f, dest))
    util.report(progress, 0.3, f"Downloading {len(jobs)} mods ({len(manual)} to download by hand, "
                               f"{len(skipped)} client-only skipped)")
    _parallel(jobs, util.scaled(progress, 0.3, 0.92), "Downloaded")
    util.report(progress, 0.93, "Copying the pack's settings and files")
    over = (manifest.get("overrides") or "overrides").strip("/") + "/"
    util.extract_zip(plan["archive"], server_dir, prefix=over)
    return _finish(plan, server_dir, info, manual, skipped, progress)


def _finish(plan, server_dir, info, manual, skipped, progress):
    from steward import detect
    info = detect.server(server_dir) if not (info or {}).get("launch") else info
    path = os.path.join(server_dir, MANUAL_FILE)
    if manual:
        lines = [f"{plan.get('title') or 'This pack'} needs these files, which Steward may not download for you.",
                 "Download each one from its page and put it in the folder shown, then start the server.", ""]
        for m in manual:
            lines.append(f"- {m['name']}  ({m.get('file') or '?'})  -> {m.get('folder') or 'mods'}/")
            lines.append(f"  {m['url'] or 'no page given'}   [{m['why']}]")
        with open(path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        util.report(progress, None, f"{len(manual)} file(s) must be downloaded by hand: see {MANUAL_FILE} "
                                    "in the server folder.")
        for m in manual:
            util.report(progress, None, f"  by hand: {m['name']} {m['url']}")
    elif os.path.exists(path):
        os.remove(path)
    util.report(progress, 1.0, "Pack files in place.")
    return {"manual": manual, "skipped": skipped, "info": info}
