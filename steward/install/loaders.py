"""The server side of each loader: which versions exist, and installing one into a server folder.

    loaders.mc_versions("fabric")                    -> ["1.21.4", "1.21.3", ...]   newest first, releases only
    loaders.loader_versions("fabric", "1.21.1")      -> ["0.16.9", ...]             newest first
    loaders.install("fabric", "1.21.1", "0.16.9", server_dir, java, progress)

Sources (all official): Mojang's version manifest (vanilla, and the server jar the others start from), Fabric meta,
Quilt meta and its installer, NeoForge's and Forge's Maven repositories and installers (run with --installServer),
and PaperMC's download API. Hashes are checked whenever the source publishes one.
"""
import os
import re
import xml.etree.ElementTree as ET

from steward import config, detect
from steward.install import net, util
from steward.install.net import UserError

LOADERS = ("vanilla", "fabric", "quilt", "neoforge", "forge", "paper")

MOJANG_MANIFEST = "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"
FABRIC_META = "https://meta.fabricmc.net/v2"
QUILT_META = "https://meta.quiltmc.org/v3"
QUILT_MAVEN = "https://maven.quiltmc.org/repository/release/org/quiltmc/quilt-installer"
NEOFORGE_MAVEN = "https://maven.neoforged.net/releases/net/neoforged/neoforge"
FORGE_MAVEN = "https://maven.minecraftforge.net/net/minecraftforge/forge"
PAPER_FILL = "https://fill.papermc.io/v3/projects/paper"
PAPER_V2 = "https://api.papermc.io/v2/projects/paper"


def _key(v):
    return [(0, int(x), "") if x.isdigit() else (-1, 0, x) for x in re.split(r"[.\-+_]", v)]


def _check(loader):
    if loader not in LOADERS:
        raise UserError(f"Unknown loader {loader!r}. Steward knows {', '.join(LOADERS)}.")


def _release_like(v):
    return bool(re.fullmatch(r"\d+(\.\d+)+", v))


# ---------- the version lists ----------
def mojang_manifest():
    return net.fetch_json(MOJANG_MANIFEST)


def maven_versions(base):
    xml = net.fetch(f"{base}/maven-metadata.xml")
    root = ET.fromstring(xml)
    return [v.text.strip() for v in root.iter("version") if v.text]


def neoforge_mc(version):
    """NeoForge's version names the Minecraft version: 21.1.77 -> 1.21.1. From Minecraft 26.1 on (year-based
    versions) NeoForge uses the Minecraft version itself as its first parts: 26.1.0.5 -> 26.1."""
    m = re.match(r"(\d+)\.(\d+)\.(\d+)", version)
    if m and int(m.group(1)) >= 25:
        mc = f"{m.group(1)}.{m.group(2)}"
        return mc + (f".{m.group(3)}" if m.group(3) != "0" else "")
    return detect.neoforge_mc(version)


def mc_versions(loader):
    """Minecraft versions this loader has a server for, newest first (full releases only)."""
    _check(loader)
    if loader == "vanilla":
        return [v["id"] for v in mojang_manifest().get("versions", []) if v.get("type") == "release"]
    if loader == "fabric":
        return [v["version"] for v in net.fetch_json(f"{FABRIC_META}/versions/game") if v.get("stable")]
    if loader == "quilt":
        return [v["version"] for v in net.fetch_json(f"{QUILT_META}/versions/game")
                if v.get("stable", _release_like(v.get("version", "")))]
    if loader == "neoforge":
        seen = []
        for v in sorted(maven_versions(NEOFORGE_MAVEN), key=_key, reverse=True):
            mc = neoforge_mc(v)
            if mc and mc not in seen:
                seen.append(mc)
        return sorted(seen, key=_key, reverse=True)
    if loader == "forge":
        seen = []
        for v in maven_versions(FORGE_MAVEN):
            mc = v.split("-", 1)[0]
            if _release_like(mc) and mc not in seen:
                seen.append(mc)
        return sorted(seen, key=_key, reverse=True)
    if loader == "paper":
        return _paper_versions()


def loader_versions(loader, mc_version):
    """Versions of the loader for this Minecraft version, newest (and stable) first. [] for vanilla."""
    _check(loader)
    mc = (mc_version or "").strip()
    if loader == "vanilla":
        return []
    if loader == "fabric":
        rows = net.fetch_json(f"{FABRIC_META}/versions/loader/{mc}") or []
        stable = [r["loader"]["version"] for r in rows if (r.get("loader") or {}).get("stable")]
        return stable + [r["loader"]["version"] for r in rows if r["loader"]["version"] not in stable]
    if loader == "quilt":
        rows = net.fetch_json(f"{QUILT_META}/versions/loader/{mc}") or []
        vs = [r["loader"]["version"] for r in rows]
        return [v for v in vs if "-" not in v] + [v for v in vs if "-" in v]
    if loader == "neoforge":
        vs = sorted((v for v in maven_versions(NEOFORGE_MAVEN) if neoforge_mc(v) == mc), key=_key, reverse=True)
        return [v for v in vs if "beta" not in v and "alpha" not in v] + [v for v in vs if "beta" in v or "alpha" in v]
    if loader == "forge":
        vs = [v.split("-", 1)[1] for v in maven_versions(FORGE_MAVEN) if v.split("-", 1)[0] == mc and "-" in v]
        # some old ones carry the Minecraft version again at the end (1.12.2-14.23.5.2860 vs 1.7.10-10.13.4.1614-1.7.10)
        return sorted(dict.fromkeys(vs), key=_key, reverse=True)
    if loader == "paper":
        return [str(b["id"]) for b in _paper_builds(mc)]


def _paper_versions():
    try:
        d = net.fetch_json(PAPER_FILL)
        groups = d.get("versions") or {}
        flat = [v for vs in groups.values() for v in vs]
    except net.NetError:
        flat = list(net.fetch_json(PAPER_V2).get("versions") or [])
    return sorted((v for v in flat if _release_like(v)), key=_key, reverse=True)


def _paper_builds(mc):
    """[{"id", "channel", "name", "url", "sha256"}] newest first."""
    try:
        rows = net.fetch_json(f"{PAPER_FILL}/versions/{mc}/builds")
        out = []
        for b in rows or []:
            dl = (b.get("downloads") or {}).get("server:default") or {}
            if dl.get("url"):
                out.append({"id": int(b["id"]), "channel": (b.get("channel") or "").upper(), "name": dl.get("name"),
                            "url": dl["url"], "sha256": (dl.get("checksums") or {}).get("sha256")})
    except net.NetError as e:
        if e.status == 404:
            return []
        d = net.fetch_json(f"{PAPER_V2}/versions/{mc}/builds")
        out = []
        for b in d.get("builds") or []:
            app = (b.get("downloads") or {}).get("application") or {}
            if app.get("name"):
                out.append({"id": int(b["build"]), "channel": (b.get("channel") or "").upper(), "name": app["name"],
                            "url": f"{PAPER_V2}/versions/{mc}/builds/{b['build']}/downloads/{app['name']}",
                            "sha256": app.get("sha256")})
    out.sort(key=lambda b: (b["channel"] in ("STABLE", "RECOMMENDED", "DEFAULT"), b["id"]), reverse=True)
    return out


# ---------- installing ----------
def vanilla_server(mc_version, dest, progress=None):
    """Mojang's server jar for mc_version to dest, sha1 checked."""
    entry = next((v for v in mojang_manifest().get("versions", []) if v.get("id") == mc_version), None)
    if not entry:
        raise UserError(f"Mojang has no Minecraft {mc_version}.")
    meta = net.fetch_json(entry["url"])
    server = (meta.get("downloads") or {}).get("server")
    if not server:
        raise UserError(f"Mojang has no server jar for Minecraft {mc_version}.")
    util.report(progress, None, f"Downloading the Minecraft {mc_version} server from Mojang")
    net.download(server["url"], dest, sha1=server.get("sha1"), size=server.get("size"),
                 progress=util.bytes_cb(progress))
    return dest


def _maven_sha1(url):
    try:
        return net.fetch_text(url + ".sha1", retries=1).split()[0].strip()
    except (net.NetError, IndexError):
        return None


def _run_installer(java, jar, server_dir, args, progress):
    util.report(progress, None, "Running the installer (this downloads the libraries; it takes a few minutes)")
    util.run_logged([java, "-jar", jar] + args, cwd=server_dir, progress=lambda f, m: util.report(progress, None, m))


def install(loader, mc_version, loader_version, server_dir, java, progress=None, name=None):
    """Installs the loader's server into server_dir and records it in the settings. Returns detect.server's info.

    java is the path of the java to run installers with (Forge, NeoForge, Quilt). Doesn't touch eula.txt.
    """
    _check(loader)
    server_dir = os.path.abspath(server_dir)
    os.makedirs(server_dir, exist_ok=True)
    mc, lv = (mc_version or "").strip(), (loader_version or "").strip()
    if not mc and loader != "neoforge":
        raise UserError("Pick a Minecraft version.")
    if loader != "vanilla" and not lv:
        versions = loader_versions(loader, mc)
        if not versions:
            raise UserError(f"There's no {loader} for Minecraft {mc}.")
        lv = versions[0]
    util.report(progress, 0.0, f"Installing {loader} {lv} for Minecraft {mc}".replace("  ", " ").strip())

    if loader == "vanilla":
        vanilla_server(mc, os.path.join(server_dir, "server.jar"), util.scaled(progress, 0.05, 0.95))

    elif loader == "fabric":
        inst = [v["version"] for v in net.fetch_json(f"{FABRIC_META}/versions/installer") if v.get("stable")]
        if not inst:
            raise UserError("Fabric meta lists no installer.")
        jar = os.path.join(server_dir, f"fabric-server-mc.{mc}-loader.{lv}-launcher.{inst[0]}.jar")
        for old in os.listdir(server_dir):
            if old.startswith("fabric-server-mc.") and old.endswith(".jar") and old != os.path.basename(jar):
                os.remove(os.path.join(server_dir, old))
        util.report(progress, 0.05, "Downloading the Fabric server launcher")
        net.download(f"{FABRIC_META}/versions/loader/{mc}/{lv}/{inst[0]}/server/jar", jar)
        # the launcher fetches server.jar itself on first start; getting it here checks Mojang's hash
        vanilla_server(mc, os.path.join(server_dir, "server.jar"), util.scaled(progress, 0.2, 0.95))

    elif loader == "quilt":
        iv = sorted(maven_versions(QUILT_MAVEN), key=_key, reverse=True)
        if not iv:
            raise UserError("Quilt's Maven lists no installer.")
        url = f"{QUILT_MAVEN}/{iv[0]}/quilt-installer-{iv[0]}.jar"
        jar = os.path.join(server_dir, "quilt-installer.jar")
        net.download(url, jar, sha1=_maven_sha1(url))
        _run_installer(java, jar, server_dir, ["install", "server", mc, lv, "--download-server",
                                               f"--install-dir={server_dir}"], util.scaled(progress, 0.1, 0.95))
        _rm(jar)

    elif loader in ("neoforge", "forge"):
        if loader == "neoforge":
            url = f"{NEOFORGE_MAVEN}/{lv}/neoforge-{lv}-installer.jar"
            mc = mc or neoforge_mc(lv)
        else:
            full = f"{mc}-{lv}"
            url = f"{FORGE_MAVEN}/{full}/forge-{full}-installer.jar"
        jar = os.path.join(server_dir, f"{loader}-installer.jar")
        util.report(progress, 0.05, f"Downloading the {loader} installer")
        net.download(url, jar, sha1=_maven_sha1(url))
        _run_installer(java, jar, server_dir, ["--installServer", server_dir], util.scaled(progress, 0.1, 0.95))
        _rm(jar)
        _rm(jar + ".log")

    elif loader == "paper":
        builds = _paper_builds(mc)
        b = next((x for x in builds if str(x["id"]) == lv), None)
        if not b:
            raise UserError(f"Paper has no build {lv} for Minecraft {mc}.")
        name_ = b.get("name") or f"paper-{mc}-{b['id']}.jar"
        if not re.fullmatch(r"paper-[\w.\-]+\.jar", name_):
            name_ = f"paper-{mc}-{b['id']}.jar"
        for old in os.listdir(server_dir):
            if re.fullmatch(r"paper-.*\.jar", old) and old != name_:
                os.remove(os.path.join(server_dir, old))
        util.report(progress, 0.05, f"Downloading Paper {mc} build {b['id']}")
        net.download(b["url"], os.path.join(server_dir, name_), sha256=b.get("sha256"),
                     progress=util.bytes_cb(util.scaled(progress, 0.05, 0.95)))

    info = detect.server(server_dir)
    if not info.get("launch"):
        raise UserError(f"The {loader} install finished, but Steward can't find a server to start in {server_dir}.")
    record(server_dir, info, fallback={"loader": loader, "mc_version": mc, "loader_version": lv}, name=name)
    util.report(progress, 1.0, f"Installed {info.get('loader') or loader} for Minecraft "
                               f"{info.get('mc_version') or mc}.")
    return info


def record(server_dir, info, fallback=None, name=None, extra=None):
    """Writes the server's loader and versions to the settings (under name, or the entry using that folder)."""
    fallback = fallback or {}
    s = config.load()
    if not name:
        for n, v in s["servers"].items():
            if v.get("dir") and os.path.normcase(os.path.abspath(v["dir"])) == os.path.normcase(server_dir):
                name = n
                break
    name = name or os.path.basename(server_dir.rstrip("/\\")) or "main"
    entry = {"dir": server_dir}
    for k in ("loader", "mc_version", "loader_version"):
        entry[k] = info.get(k) or fallback.get(k) or ""
    entry.update(extra or {})
    config.update({"servers": {name: entry}})
    return name


def _rm(p):
    try:
        os.remove(p)
    except OSError:
        pass
