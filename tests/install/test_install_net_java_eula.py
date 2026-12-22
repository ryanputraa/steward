import io
import os
import stat
import tarfile
import urllib.error
import zipfile

import pytest

from conftest import fixture, sha
from steward.install import eula, java, net


# ---------- net ----------
def test_fetch_sends_plain_user_agent_and_retries_server_errors(fakenet):
    calls = {"n": 0}

    def flaky(req):
        calls["n"] += 1
        if calls["n"] < 3:
            return urllib.error.HTTPError(req.full_url, 503, "busy", {}, io.BytesIO(b""))
        return b"hello"
    fakenet.add("https://example.org/x", flaky)
    assert net.fetch("https://example.org/x") == b"hello"
    assert calls["n"] == 3
    ua = fakenet.requests[0].get_header("User-agent")
    assert ua.startswith("Steward/") and "@" not in ua


def test_fetch_does_not_retry_client_errors(fakenet):
    with pytest.raises(net.NetError) as e:
        net.fetch("https://example.org/missing")
    assert e.value.status == 404
    assert len(fakenet.requests) == 1


def test_fetch_refuses_other_schemes(fakenet):
    with pytest.raises(net.NetError):
        net.fetch("file:///etc/passwd")


def test_download_checks_every_hash(fakenet, tmp_path):
    data = b"jar bytes" * 1000
    fakenet.add("https://example.org/a.jar", data)
    dest = str(tmp_path / "a.jar")
    seen = []
    net.download("https://example.org/a.jar", dest, sha1=sha("sha1", data), sha512=sha("sha512", data),
                 progress=lambda d, t: seen.append((d, t)))
    assert open(dest, "rb").read() == data
    assert seen[-1] == (len(data), len(data))
    assert not os.path.exists(dest + ".part")


def test_download_hash_mismatch_leaves_nothing(fakenet, tmp_path):
    fakenet.add("https://example.org/a.jar", b"tampered")
    dest = str(tmp_path / "a.jar")
    with pytest.raises(net.HashMismatch):
        net.download("https://example.org/a.jar", dest, sha256="00" * 32)
    assert not os.path.exists(dest) and not os.path.exists(dest + ".part")


# ---------- java ----------
def _tar(entries):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        for name, data, mode in entries:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = mode
            t.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _adoptium(fakenet, archive, link=None, os_="linux", image="jre", major=21):
    assets = fixture("adoptium_assets.json")
    pkg = assets[0]["binary"]["package"]
    pkg["checksum"] = sha("sha256", archive)
    if link:
        pkg["link"] = link
    fakenet.add(f"https://api.adoptium.net/v3/assets/latest/{major}/hotspot?architecture={java.arch()}"
                f"&image_type={image}&os={os_}&vendor=eclipse", assets)
    fakenet.add(pkg["link"], archive)
    return pkg


def test_java_install_linux_tar_layout(fakenet, home, monkeypatch):
    monkeypatch.setattr(java, "os_name", lambda: "linux")
    archive = _tar([("jdk-21.0.5+11-jre/bin/java", b"#!/bin/sh\necho java\n", 0o755),
                    ("jdk-21.0.5+11-jre/lib/modules", b"mods", 0o644),
                    ("jdk-21.0.5+11-jre/release", b'JAVA_VERSION="21.0.5"\n', 0o644)])
    _adoptium(fakenet, archive)
    msgs = []
    exe = java.ensure(21, lambda f, m: msgs.append((f, m)))
    root = os.path.join(str(home), "runtime", "java", "21")
    assert exe == os.path.join(root, "bin", "java")
    assert os.name == "nt" or os.stat(exe).st_mode & stat.S_IXUSR      # Windows has no execute bit
    assert os.path.exists(os.path.join(root, "lib", "modules"))
    assert java.find(21) == exe
    assert java.info(21)["release"] == "jdk-21.0.5+11"
    assert msgs[-1][0] == 1.0
    assert not os.listdir(os.path.join(str(home), "runtime", "java", ".downloads"))
    # ensure again: no download
    n = len(fakenet.requests)
    assert java.ensure(21) == exe and len(fakenet.requests) == n
    # the server finds it where it looks
    from steward import config, server
    config.update({"servers": {"main": {"mc_version": "1.21.1"}}})
    assert server.java_path(config.instance()) == exe


def test_java_install_mac_contents_home_is_flattened(fakenet, home, monkeypatch):
    monkeypatch.setattr(java, "os_name", lambda: "mac")
    monkeypatch.setattr(java, "arch", lambda: "x64")
    archive = _tar([("jdk-17.0.13+11-jre/Contents/Home/bin/java", b"x", 0o755),
                    ("jdk-17.0.13+11-jre/Contents/Info.plist", b"<plist/>", 0o644)])
    _adoptium(fakenet, archive, os_="mac", major=17)
    exe = java.install(17)
    assert exe == os.path.join(str(home), "runtime", "java", "17", "bin", "java")
    assert os.path.isfile(exe)


def test_java_install_windows_zip(fakenet, home, monkeypatch):
    monkeypatch.setattr(java, "os_name", lambda: "windows")
    monkeypatch.setattr(java, "exe_name", lambda: "java.exe")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("jdk-21.0.5+11-jre/bin/java.exe", b"MZ")
        z.writestr("jdk-21.0.5+11-jre/bin/server/jvm.dll", b"MZ")
    archive = buf.getvalue()
    _adoptium(fakenet, archive, os_="windows",
              link="https://github.com/adoptium/temurin21-binaries/releases/download/x/OpenJDK21U-jre_x64_windows.zip")
    exe = java.install(21)
    assert exe.endswith(os.path.join("21", "bin", "java.exe"))


def test_java_bad_checksum_installs_nothing(fakenet, home, monkeypatch):
    monkeypatch.setattr(java, "os_name", lambda: "linux")
    archive = _tar([("jdk/bin/java", b"x", 0o755)])
    pkg = _adoptium(fakenet, archive)
    fakenet.add(pkg["link"], archive + b"evil")
    with pytest.raises(net.HashMismatch):
        java.install(21)
    assert java.find(21) is None


def test_java_falls_back_to_jdk(fakenet, home, monkeypatch):
    monkeypatch.setattr(java, "os_name", lambda: "linux")
    archive = _tar([("jdk/bin/java", b"x", 0o755)])
    _adoptium(fakenet, archive, image="jdk", major=8)
    assert java.install(8).endswith(os.path.join("8", "bin", "java"))


def test_java_refuses_archive_escaping_its_folder(fakenet, home, monkeypatch):
    monkeypatch.setattr(java, "os_name", lambda: "linux")
    archive = _tar([("../../evil", b"x", 0o644), ("jdk/bin/java", b"x", 0o755)])
    _adoptium(fakenet, archive)
    with pytest.raises(Exception):
        java.install(21)
    assert not os.path.exists(os.path.join(str(home), "evil"))


# ---------- EULA ----------
def test_eula_accept_writes_true_with_a_note(tmp_path):
    d = str(tmp_path / "srv")
    assert not eula.accepted(d)
    eula.accept(d)
    text = open(os.path.join(d, "eula.txt")).read()
    assert "eula=true" in text and "accepted the Minecraft EULA in Steward on" in text
    assert eula.EULA_URL in text
    assert eula.accepted(d)


def test_eula_false_is_not_accepted(tmp_path):
    (tmp_path / "eula.txt").write_text("#hi\neula=false\n")
    assert not eula.accepted(str(tmp_path))
