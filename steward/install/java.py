"""Java for the Minecraft server: Eclipse Temurin from the Adoptium API, kept in Steward/runtime/java/<major>/.

    from steward.install import java
    java.find(21)                  # path to bin/java(.exe) in Steward's runtime, or None
    java.ensure(21, progress)      # finds it, or installs it; returns the path
    java.install(21, progress)     # downloads and unpacks (checksum from the API checked), replacing any old one

The layout is the same on every OS: runtime/java/<major>/bin/java. macOS archives keep Java in
Contents/Home; that folder's contents are moved up so bin/java is where the rest of Steward looks.
"""
import json
import os
import platform
import shutil
import sys
import time
import urllib.parse

from steward import config
from steward.install import net, util
from steward.install.net import UserError
from steward import fsutil

API = "https://api.adoptium.net/v3"


def os_name():
    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform == "darwin":
        return "mac"
    if sys.platform.startswith("linux") and _is_musl():
        return "alpine-linux"
    return "linux"


def _is_musl():
    try:
        return "musl" in (platform.libc_ver()[0] or "") or os.path.exists("/etc/alpine-release")
    except Exception:
        return False


def _rosetta():
    """True when this Python is an Intel build running under Rosetta on Apple silicon (the machine reports
    x86_64 then, but a native arm64 Java runs the server much faster)."""
    if sys.platform != "darwin":
        return False
    try:
        import subprocess
        r = subprocess.run(["sysctl", "-in", "sysctl.proc_translated"], capture_output=True, text=True, timeout=10)
        return r.stdout.strip() == "1"
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def arch():
    m = platform.machine().lower()
    if m in ("x86_64", "amd64") and _rosetta():
        return "aarch64"
    if m in ("x86_64", "amd64", "x64"):
        return "x64"
    if m in ("arm64", "aarch64", "armv8", "armv8l"):
        return "aarch64"
    if m in ("i386", "i686", "x86"):
        return "x32"
    if m.startswith("arm"):
        return "arm"
    return m


def exe_name():
    return "java.exe" if os_name() == "windows" else "java"


def home_for(major):
    return os.path.join(config.runtime_dir(), "java", str(int(major)))


def find(major):
    """bin/java of Steward's Java <major>, or None."""
    root = home_for(major)
    for cand in (os.path.join(root, "bin", exe_name()), os.path.join(root, "Contents", "Home", "bin", exe_name())):
        if os.path.isfile(cand):
            return cand
    return None


def info(major):
    """What Steward recorded when it installed Java <major> ({} when unknown)."""
    try:
        with open(os.path.join(home_for(major), "steward-java.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def assets(major, image="jre", os_=None, arch_=None):
    """The Adoptium API's answer for the newest GA Temurin <major> build for this computer (a list)."""
    q = urllib.parse.urlencode({"architecture": arch_ or arch(), "image_type": image, "os": os_ or os_name(),
                                "vendor": "eclipse"})
    try:
        return net.fetch_json(f"{API}/assets/latest/{int(major)}/hotspot?{q}") or []
    except net.NetError as e:
        if e.status == 404:
            return []
        raise


def pick(major):
    """(package dict, release name, image type) for this computer, trying a JRE first, then a JDK.

    macOS on Apple silicon falls back to the Intel build (runs under Rosetta) for old Java that has no arm64 build.
    Java 16 (Minecraft 1.17) falls back to 17, which runs 1.17 fine.
    """
    tries = [(major, "jre", None), (major, "jdk", None)]
    if os_name() == "mac" and arch() == "aarch64":
        tries += [(major, "jre", "x64"), (major, "jdk", "x64")]
    if int(major) == 16:
        tries += [(17, "jre", None), (17, "jdk", None)]
    for m, image, a in tries:
        for entry in assets(m, image, arch_=a):
            pkg = (entry.get("binary") or {}).get("package") or {}
            if pkg.get("link") and pkg.get("checksum"):
                return pkg, entry.get("release_name") or (entry.get("version") or {}).get("openjdk_version", ""), image
    raise UserError(f"Adoptium has no Java {major} for {os_name()} on {arch()}.")


def install(major, progress=None):
    """Downloads Temurin <major>, checks its SHA-256, unpacks it to runtime/java/<major>/. Returns bin/java."""
    major = int(major)
    util.report(progress, 0.0, f"Looking up Java {major} for {os_name()} ({arch()})")
    pkg, release, image = pick(major)
    root = home_for(major)
    base = os.path.dirname(root)
    os.makedirs(base, exist_ok=True)
    dl_dir = os.path.join(base, ".downloads")
    archive = os.path.join(dl_dir, os.path.basename(urllib.parse.urlparse(pkg["link"]).path) or f"java{major}")
    util.report(progress, 0.02, f"Downloading {release} ({image}, {(pkg.get('size') or 0) // 2 ** 20} MB)")
    net.download(pkg["link"], archive, sha256=pkg["checksum"], size=pkg.get("size"),
                 progress=util.bytes_cb(util.scaled(progress, 0.02, 0.85)))
    util.report(progress, 0.86, "Unpacking Java")
    tmp = os.path.join(base, f".unpack-{major}-{int(time.time())}")
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        if archive.lower().endswith(".zip"):
            util.extract_zip(archive, tmp)
        else:
            util.extract_tar(archive, tmp)
        top = util.single_top_dir(tmp)
        java_home = top
        if os.path.isdir(os.path.join(top, "Contents", "Home")):
            java_home = os.path.join(top, "Contents", "Home")
        if not os.path.isfile(os.path.join(java_home, "bin", exe_name())):
            raise UserError(f"The Java download didn't contain bin/{exe_name()}.")
        old = root + ".old"
        shutil.rmtree(old, ignore_errors=True)
        if os.path.exists(root):
            fsutil.replace(root, old)
        os.makedirs(root)
        util.move_contents(java_home, root)
        shutil.rmtree(old, ignore_errors=True)
        exe = os.path.join(root, "bin", exe_name())
        if not sys.platform.startswith("win"):
            os.chmod(exe, 0o755)
        util.clear_quarantine(root)
        with open(os.path.join(root, "steward-java.json"), "w", encoding="utf-8") as f:
            json.dump({"release": release, "image": image, "source": pkg["link"], "sha256": pkg["checksum"],
                       "installed": time.strftime("%Y-%m-%d %H:%M:%S")}, f, indent=1)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
        try:
            os.remove(archive)
        except OSError:
            pass
    util.report(progress, 1.0, f"Java {major} is ready: {exe}")
    return exe


def ensure(major, progress=None):
    """bin/java for <major>, installing it first if Steward doesn't have it yet."""
    have = find(major)
    if have:
        util.report(progress, 1.0, f"Java {major} is already installed.")
        return have
    return install(major, progress)
