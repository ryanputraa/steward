"""Works out what kind of server a folder holds: the loader, the Minecraft version, and how to launch it.

    from steward import detect
    info = detect.server(path)
    # {"loader": "neoforge", "mc_version": "1.21.1", "loader_version": "21.1.250",
    #  "launch": ["@libraries/net/neoforged/neoforge/21.1.250/unix_args.txt"], "jvm_args_file": "user_jvm_args.txt"}

launch is what goes after the JVM flags (an @args file or -jar JAR), without "nogui". It is relative to the server
folder, which is the working directory when the server runs.
"""
import glob
import json
import os
import re
import sys
import zipfile


def _args_file():
    return "win_args.txt" if sys.platform.startswith("win") else "unix_args.txt"


def _rel(base, p):
    return os.path.relpath(p, base).replace("\\", "/")


def _version_key(v):
    return [int(x) if x.isdigit() else x for x in re.split(r"[.\-+]", v)]


def neoforge_mc(version):
    """NeoForge versions encode the Minecraft version: 21.1.250 -> 1.21.1, 20.4.237 -> 1.20.4, 21.0.x -> 1.21."""
    m = re.match(r"(\d+)\.(\d+)\.", version)
    if not m:
        return ""
    major, minor = int(m.group(1)), int(m.group(2))
    return f"1.{major}" + (f".{minor}" if minor else "")


def _jar_version(jar):
    """The Minecraft version inside a server jar (version.json), or ''."""
    try:
        with zipfile.ZipFile(jar) as z:
            if "version.json" in z.namelist():
                return json.loads(z.read("version.json")).get("id", "")
            # bundler jars (1.18+) keep the real server inside META-INF/versions
            for n in z.namelist():
                m = re.match(r"META-INF/versions/([^/]+)/", n)
                if m:
                    return m.group(1)
    except (OSError, zipfile.BadZipFile, ValueError):
        pass
    return ""


def mc_from_libraries(base):
    hits = []
    for d in glob.glob(os.path.join(base, "libraries", "net", "minecraft", "server", "*")):
        m = re.match(r"(\d+\.\d+(?:\.\d+)?)", os.path.basename(d))
        if m:
            hits.append(m.group(1))
    return max(hits, key=_version_key) if hits else ""


def server(base):
    base = os.path.abspath(base)
    info = {"loader": "", "mc_version": "", "loader_version": "", "launch": [], "jvm_args_file": ""}
    if os.path.exists(os.path.join(base, "user_jvm_args.txt")):
        info["jvm_args_file"] = "user_jvm_args.txt"

    # NeoForge (1.20.2+), and NeoForge's 1.20.1 fork which still calls itself forge
    for d in sorted(glob.glob(os.path.join(base, "libraries", "net", "neoforged", "neoforge", "*")),
                    key=lambda p: _version_key(os.path.basename(p))):
        args = os.path.join(d, _args_file())
        if os.path.exists(args):
            ver = os.path.basename(d)
            info.update(loader="neoforge", loader_version=ver, mc_version=neoforge_mc(ver) or mc_from_libraries(base),
                        launch=["@" + _rel(base, args)])
    if info["loader"]:
        return info
    for d in sorted(glob.glob(os.path.join(base, "libraries", "net", "neoforged", "forge", "*"))):
        args = os.path.join(d, _args_file())
        if os.path.exists(args):
            mc, _, ver = os.path.basename(d).partition("-")
            info.update(loader="neoforge", loader_version=ver, mc_version=mc, launch=["@" + _rel(base, args)])
    if info["loader"]:
        return info

    # Forge 1.17+ (args files), then older Forge (a jar in the folder)
    for d in sorted(glob.glob(os.path.join(base, "libraries", "net", "minecraftforge", "forge", "*"))):
        args = os.path.join(d, _args_file())
        if os.path.exists(args):
            mc, _, ver = os.path.basename(d).partition("-")
            info.update(loader="forge", loader_version=ver, mc_version=mc, launch=["@" + _rel(base, args)])
    if info["loader"]:
        return info
    for jar in glob.glob(os.path.join(base, "forge-*.jar")):
        m = re.match(r"forge-(\d[\d.]*)-([\d.]+)(?:-universal)?\.jar$", os.path.basename(jar))
        if m and "installer" not in jar:
            info.update(loader="forge", mc_version=m.group(1), loader_version=m.group(2),
                        launch=["-jar", os.path.basename(jar)])
            return info

    # Fabric and Quilt
    for name, loader in (("fabric-server-launch.jar", "fabric"), ("quilt-server-launch.jar", "quilt")):
        if os.path.exists(os.path.join(base, name)):
            info.update(loader=loader, launch=["-jar", name])
    for jar in glob.glob(os.path.join(base, "fabric-server-mc.*-loader.*.jar")):
        m = re.match(r"fabric-server-mc\.([\d.]+)-loader\.([\d.]+)-launcher", os.path.basename(jar))
        if m:
            info.update(loader="fabric", mc_version=m.group(1), loader_version=m.group(2),
                        launch=["-jar", os.path.basename(jar)])
    if info["loader"] in ("fabric", "quilt"):
        if not info["mc_version"]:
            for candidate in ("server.jar", os.path.join(".fabric", "server", "*.jar")):
                for jar in glob.glob(os.path.join(base, candidate)):
                    info["mc_version"] = info["mc_version"] or _jar_version(jar)
            info["mc_version"] = info["mc_version"] or mc_from_libraries(base)
        if not info["loader_version"]:
            libs = glob.glob(os.path.join(base, "libraries", "net", "fabricmc", "fabric-loader", "*"))
            if libs:
                info["loader_version"] = os.path.basename(max(libs, key=lambda p: _version_key(os.path.basename(p))))
        return info

    # Paper / Purpur and vanilla
    for jar in glob.glob(os.path.join(base, "*.jar")):
        b = os.path.basename(jar)
        m = re.match(r"(paper|purpur)-(\d[\d.]*)-(\d+)\.jar$", b)
        if m:
            info.update(loader="paper", mc_version=m.group(2), loader_version=m.group(3), launch=["-jar", b])
            return info
    for b in ["server.jar"] + [os.path.basename(j) for j in glob.glob(os.path.join(base, "minecraft_server*.jar"))]:
        if os.path.exists(os.path.join(base, b)):
            info.update(loader="vanilla", mc_version=_jar_version(os.path.join(base, b)), launch=["-jar", b])
            return info
    return info


def java_major_for(mc_version):
    """The Java a Minecraft version needs: 21 from 1.20.5, 17 from 1.18, 16 for 1.17, 8 before."""
    parts = [int(x) for x in re.findall(r"\d+", mc_version or "")[:3]] + [0, 0, 0]
    major, minor, patch = parts[:3]
    if major == 1:
        if (minor, patch) >= (20, 5):
            return 21
        if minor >= 18:
            return 17
        if minor == 17:
            return 16
        return 8
    return 21          # new version scheme (26.x and later): assume the newest LTS


def count_mods(inst):
    try:
        return len([f for f in os.listdir(inst.mods_dir) if f.endswith(".jar")])
    except OSError:
        return 0


def default_memory_gb(mods, total_ram_gb):
    """A heap that suits the pack and leaves the computer enough to breathe."""
    want = 3 if mods == 0 else 5 if mods < 60 else 7 if mods < 200 else 9 if mods < 350 else 11
    room = max(2, int(total_ram_gb - 4))
    return max(2, min(want, room, int(total_ram_gb * 0.6)))
