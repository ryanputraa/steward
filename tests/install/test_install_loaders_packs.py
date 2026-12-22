import io
import json
import os
import zipfile

import pytest

from conftest import fixture, sha
from fakes import progs
from steward import config
from steward.install import keys, loaders, net, packs
from steward.install.net import UserError

MOJANG = "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"
SERVER_JAR = b"fake minecraft server"


def mojang(fakenet):
    fakenet.add(MOJANG, fixture("mojang_manifest.json"))
    meta = fixture("mojang_1.21.1.json")
    meta["downloads"]["server"]["sha1"] = sha("sha1", SERVER_JAR)
    fakenet.add("https://piston-meta.mojang.com/v1/packages/ccc/1.21.1.json", meta)
    fakenet.add(meta["downloads"]["server"]["url"], SERVER_JAR)


def fabric(fakenet):
    fakenet.add("https://meta.fabricmc.net/v2/versions/game", fixture("fabric_game.json"))
    fakenet.add("https://meta.fabricmc.net/v2/versions/loader/1.21.1", fixture("fabric_loader_1.21.1.json"))
    fakenet.add("https://meta.fabricmc.net/v2/versions/installer", fixture("fabric_installer.json"))
    fakenet.add("https://meta.fabricmc.net/v2/versions/loader/1.21.1/0.16.9/1.0.1/server/jar", b"fabric launcher")


# ---------- loaders ----------
def test_version_lists(fakenet):
    mojang(fakenet)
    fabric(fakenet)
    fakenet.add("https://maven.neoforged.net/releases/net/neoforged/neoforge/maven-metadata.xml",
                fixture("neoforge_maven.xml"))
    fakenet.add("https://fill.papermc.io/v3/projects/paper", fixture("paper_fill_project.json"))
    assert loaders.mc_versions("vanilla") == ["1.21.4", "1.21.1", "1.20.1"]
    assert loaders.mc_versions("fabric") == ["1.21.4", "1.21.1"]
    assert loaders.loader_versions("fabric", "1.21.1") == ["0.16.9", "0.16.10"]
    assert loaders.mc_versions("neoforge") == ["1.21.4", "1.21.1", "1.21", "1.20.4"]
    assert loaders.loader_versions("neoforge", "1.21.1") == ["21.1.80", "21.1.77", "21.1.9-beta"]
    assert loaders.mc_versions("paper")[:3] == ["1.21.4", "1.21.3", "1.21.1"]
    assert "1.19-pre1" not in loaders.mc_versions("paper")
    assert loaders.loader_versions("vanilla", "1.21.1") == []
    with pytest.raises(UserError):
        loaders.mc_versions("bukkit")


def test_neoforge_mc_for_new_version_scheme():
    assert loaders.neoforge_mc("21.1.77") == "1.21.1"
    assert loaders.neoforge_mc("21.0.167") == "1.21"
    assert loaders.neoforge_mc("26.1.0.5-beta") == "26.1"


def test_paper_builds_from_fill(fakenet, home, tmp_path):
    builds = fixture("paper_fill_builds.json")
    builds[0]["downloads"]["server:default"]["checksums"]["sha256"] = sha("sha256", b"paper jar")
    fakenet.add("https://fill.papermc.io/v3/projects/paper/versions/1.21.1/builds", builds)
    fakenet.add(builds[0]["downloads"]["server:default"]["url"], b"paper jar")
    assert loaders.loader_versions("paper", "1.21.1") == ["130", "131"]      # stable first
    srv = str(tmp_path / "paper")
    info = loaders.install("paper", "1.21.1", "130", srv, java="java", name="p")
    assert info["loader"] == "paper" and info["loader_version"] == "130"
    assert os.path.exists(os.path.join(srv, "paper-1.21.1-130.jar"))


def test_vanilla_install_checks_mojang_sha1_and_records_settings(fakenet, home, tmp_path):
    mojang(fakenet)
    srv = str(tmp_path / "srv")
    msgs = []
    info = loaders.install("vanilla", "1.21.1", "", srv, java="java", progress=lambda f, m: msgs.append(m), name="main")
    assert open(os.path.join(srv, "server.jar"), "rb").read() == SERVER_JAR
    assert info["loader"] == "vanilla" and info["launch"] == ["-jar", "server.jar"]
    s = config.load()["servers"]["main"]
    assert s["loader"] == "vanilla" and s["mc_version"] == "1.21.1" and s["dir"] == srv
    assert not os.path.exists(os.path.join(srv, "eula.txt"))


def test_vanilla_install_refuses_bad_hash(fakenet, home, tmp_path):
    mojang(fakenet)
    fakenet.add("https://piston-data.mojang.com/v1/objects/59353fb40c36d304f2035d51e7d6e6baa98dc05c/server.jar", b"bad")
    with pytest.raises(net.HashMismatch):
        loaders.install("vanilla", "1.21.1", "", str(tmp_path / "srv"), java="java")


def test_fabric_install_names_launcher_so_detection_reads_versions(fakenet, home, tmp_path):
    mojang(fakenet)
    fabric(fakenet)
    srv = str(tmp_path / "srv")
    info = loaders.install("fabric", "1.21.1", "", srv, java="java")       # newest stable loader picked
    assert info["loader"] == "fabric" and info["mc_version"] == "1.21.1" and info["loader_version"] == "0.16.9"
    assert info["launch"] == ["-jar", "fabric-server-mc.1.21.1-loader.0.16.9-launcher.1.0.1.jar"]


FAKE_INSTALLER_JAVA = """import os, sys
print("args: " + " ".join(sys.argv[1:]))
d = os.path.join("libraries", "net", "neoforged", "neoforge", "21.1.77")
os.makedirs(d, exist_ok=True)
for name in ("unix_args.txt", "win_args.txt"):
    with open(os.path.join(d, name), "w") as f:
        f.write("-cp x\\n")
open("user_jvm_args.txt", "a").close()
"""


def test_neoforge_install_runs_installer_with_install_server(fakenet, home, tmp_path):
    url = "https://maven.neoforged.net/releases/net/neoforged/neoforge/21.1.77/neoforge-21.1.77-installer.jar"
    fakenet.add(url, b"installer")
    fakenet.add(url + ".sha1", sha("sha1", b"installer"))
    # a fake java that does what the installer does: writes the args file the launcher uses
    fake_java = progs.make_program(str(tmp_path / "bin"), "java", FAKE_INSTALLER_JAVA)
    srv = str(tmp_path / "srv")
    msgs = []
    info = loaders.install("neoforge", "1.21.1", "21.1.77", srv, java=str(fake_java),
                           progress=lambda f, m: msgs.append(m))
    assert info["loader"] == "neoforge" and info["mc_version"] == "1.21.1"
    assert any("--installServer" in (m or "") for m in msgs)
    assert not os.path.exists(os.path.join(srv, "neoforge-installer.jar"))


def test_installer_failure_is_reported(fakenet, home, tmp_path):
    url = "https://maven.neoforged.net/releases/net/neoforged/neoforge/21.1.77/neoforge-21.1.77-installer.jar"
    fakenet.add(url, b"installer")
    fake_java = progs.make_program(str(tmp_path / "bin"), "java", "print('Download failed')\nraise SystemExit(3)\n")
    with pytest.raises(UserError, match="exit code 3"):
        loaders.install("neoforge", "1.21.1", "21.1.77", str(tmp_path / "srv"), java=str(fake_java))


# ---------- Modrinth ----------
JAR_A, JAR_B, JAR_C = b"server mod", b"client only mod", b"bad host mod"


def make_mrpack(files, deps=None, extra=None):
    index = {"formatVersion": 1, "game": "minecraft", "versionId": "2.0.0", "name": "Cobble Pack",
             "files": files, "dependencies": deps or {"minecraft": "1.21.1", "fabric-loader": "0.16.9"}}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("modrinth.index.json", json.dumps(index))
        z.writestr("overrides/config/a.toml", "from overrides")
        z.writestr("overrides/config/b.toml", "client value")
        z.writestr("server-overrides/config/b.toml", "server value")
        z.writestr("client-overrides/options.txt", "client")
        for k, v in (extra or {}).items():
            z.writestr(k, v)
    return buf.getvalue()


def mr_file(path, data, server="required", url=None):
    return {"path": path, "hashes": {"sha1": sha("sha1", data), "sha512": sha("sha512", data)},
            "env": {"client": "required", "server": server},
            "downloads": [url or f"https://cdn.modrinth.com/data/x/versions/y/{os.path.basename(path)}"],
            "fileSize": len(data)}


def modrinth(fakenet, mrpack):
    fakenet.add("https://api.modrinth.com/v2/project/P1abcDEF", fixture("modrinth_project.json"))
    vs = fixture("modrinth_versions.json")
    vs[0]["files"][0]["hashes"] = {"sha1": sha("sha1", mrpack), "sha512": sha("sha512", mrpack)}
    fakenet.add("https://api.modrinth.com/v2/project/P1abcDEF/version", vs)
    fakenet.add("https://api.modrinth.com/v2/version/V2", vs[0])
    fakenet.add(vs[0]["files"][0]["url"], mrpack)


def test_modrinth_search_and_versions_shapes(fakenet):
    import urllib.parse
    q = urllib.parse.urlencode({"query": "cobble", "limit": 5, "facets": json.dumps(
        [["project_type:modpack"], ["server_side:required", "server_side:optional", "server_side:unknown"]]),
        "index": "relevance"})
    fakenet.add(f"https://api.modrinth.com/v2/search?{q}", fixture("modrinth_search.json"))
    r = packs.search("modrinth", "cobble", limit=5)
    assert r == [{"source": "modrinth", "id": "P1abcDEF", "slug": "cobble-pack", "title": "Cobble Pack",
                  "description": "A pack about cobblestone", "icon_url": "https://cdn.modrinth.com/data/P1abcDEF/icon.png",
                  "downloads": 123456, "loaders": ["fabric", "quilt"], "mc_versions": ["1.19.2", "1.20.1", "1.21.1"],
                  "url": "https://modrinth.com/modpack/cobble-pack", "author": "someone"}]
    fakenet.add("https://api.modrinth.com/v2/project/P1abcDEF/version", fixture("modrinth_versions.json"))
    v = packs.versions("modrinth", "P1abcDEF")
    assert [x["id"] for x in v] == ["V2", "V1"]
    assert v[0]["mc_versions"] == ["1.21.1"] and v[0]["name"] == "Cobble Pack 2.0" and v[0]["server_pack"] is None


def test_mrpack_install(fakenet, home, tmp_path, monkeypatch):
    files = [mr_file("mods/a.jar", JAR_A), mr_file("mods/client.jar", JAR_B, server="unsupported"),
             mr_file("mods/elsewhere.jar", JAR_C, url="https://evil.example.com/elsewhere.jar")]
    mrpack = make_mrpack(files)
    modrinth(fakenet, mrpack)
    fakenet.add(files[0]["downloads"][0], JAR_A)
    fakenet.add(files[1]["downloads"][0], JAR_B)
    seen = {}
    monkeypatch.setattr(loaders, "install", lambda *a, **k: seen.setdefault("loader", a) and {})
    plan = packs.resolve("modrinth", "P1abcDEF", "V2", str(tmp_path / "work"))
    assert (plan["mc_version"], plan["loader"], plan["loader_version"]) == ("1.21.1", "fabric", "0.16.9")
    srv = str(tmp_path / "srv")
    res = packs.install(plan, srv, "java")
    assert seen["loader"][:3] == ("fabric", "1.21.1", "0.16.9")
    assert open(os.path.join(srv, "mods", "a.jar"), "rb").read() == JAR_A
    assert not os.path.exists(os.path.join(srv, "mods", "client.jar"))
    assert res["skipped"] == ["mods/client.jar"]
    assert not os.path.exists(os.path.join(srv, "mods", "elsewhere.jar"))
    assert res["manual"][0]["file"] == "mods/elsewhere.jar"
    assert files[1]["downloads"][0] not in fakenet.urls()          # client-only file never downloaded
    assert open(os.path.join(srv, "config", "a.toml")).read() == "from overrides"
    assert open(os.path.join(srv, "config", "b.toml")).read() == "server value"
    assert not os.path.exists(os.path.join(srv, "options.txt"))
    assert os.path.exists(os.path.join(srv, packs.MANUAL_FILE))


def test_mrpack_hash_mismatch_refused(fakenet, home, tmp_path, monkeypatch):
    files = [mr_file("mods/a.jar", JAR_A)]
    modrinth(fakenet, make_mrpack(files))
    fakenet.add(files[0]["downloads"][0], b"something else")
    monkeypatch.setattr(loaders, "install", lambda *a, **k: {})
    plan = packs.resolve("modrinth", "P1abcDEF", "V2", str(tmp_path / "work"))
    with pytest.raises(net.HashMismatch):
        packs.install(plan, str(tmp_path / "srv"), "java")
    assert not os.path.exists(str(tmp_path / "srv" / "mods" / "a.jar"))


def test_mrpack_refuses_paths_leaving_the_server_folder(fakenet, home, tmp_path, monkeypatch):
    files = [mr_file("../outside.jar", JAR_A)]
    modrinth(fakenet, make_mrpack(files))
    monkeypatch.setattr(loaders, "install", lambda *a, **k: {})
    plan = packs.resolve("modrinth", "P1abcDEF", "V2", str(tmp_path / "work"))
    with pytest.raises(UserError, match="unsafe path"):
        packs.install(plan, str(tmp_path / "srv"), "java")
    assert not os.path.exists(str(tmp_path / "outside.jar"))


def test_mrpack_download_itself_is_hash_checked(fakenet, home, tmp_path):
    modrinth(fakenet, make_mrpack([]))
    fakenet.add("https://cdn.modrinth.com/data/P1abcDEF/versions/V2/Cobble%20Pack%202.0.mrpack", b"not the pack")
    with pytest.raises(net.HashMismatch):
        packs.resolve("modrinth", "P1abcDEF", "V2", str(tmp_path / "work"))


# ---------- CurseForge ----------
def cf_key():
    keys.write("curseforge_key", "$2a$10$abcdefghijklmnopqrstuv")


def test_curseforge_needs_a_key(fakenet, home):
    with pytest.raises(UserError, match="API key of your own"):
        packs.search("curseforge", "atm")
    assert fakenet.requests == []


def test_curseforge_search_and_versions(fakenet, home):
    cf_key()
    fakenet.add("https://api.curseforge.com/v1/mods/search?gameId=432&classId=4471&searchFilter=atm&pageSize=20"
                "&sortField=1&sortOrder=desc", fixture("curseforge_search.json"))
    r = packs.search("curseforge", "atm")
    assert r[0]["id"] == "925200" and r[0]["loaders"] == ["neoforge"] and r[0]["mc_versions"] == ["1.21.1"]
    assert r[0]["icon_url"].startswith("https://media.forgecdn.net/")
    assert fakenet.requests[0].get_header("X-api-key") == "$2a$10$abcdefghijklmnopqrstuv"
    fakenet.add("https://api.curseforge.com/v1/mods/925200/files?pageSize=50", fixture("curseforge_files.json"))
    v = packs.versions("curseforge", "925200")
    assert [x["id"] for x in v] == ["6000001", "5000001"]            # the server pack file itself isn't a version
    assert v[0]["server_pack"] is False and v[1]["server_pack"] is True
    assert v[0]["loaders"] == ["neoforge"]


def test_curseforge_manifest_lists_mods_that_may_not_be_downloaded(fakenet, home, tmp_path, monkeypatch):
    cf_key()
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("manifest.json", json.dumps(fixture("curseforge_manifest.json")))
        z.writestr("overrides/config/atm.toml", "x=1")
    packzip = buf.getvalue()
    files = fixture("curseforge_files.json")["data"]
    files[0]["hashes"][0]["value"] = sha("sha1", packzip)
    fakenet.add("https://api.curseforge.com/v1/mods/925200", {"data": fixture("curseforge_search.json")["data"][0]})
    fakenet.add("https://api.curseforge.com/v1/mods/925200/files/6000001", {"data": files[0]})
    fakenet.add(files[0]["downloadUrl"], packzip)
    batch = fixture("curseforge_files_batch.json")
    batch["data"][0]["hashes"][0]["value"] = sha("sha1", b"jei jar")
    fakenet.add("https://api.curseforge.com/v1/mods", fixture("curseforge_mods.json"))
    fakenet.add("https://api.curseforge.com/v1/mods/files", batch)
    fakenet.add(batch["data"][0]["downloadUrl"], b"jei jar")
    monkeypatch.setattr(loaders, "install", lambda *a, **k: {})
    plan = packs.resolve("curseforge", "925200", "6000001", str(tmp_path / "work"))
    assert (plan["kind"], plan["loader"], plan["loader_version"], plan["mc_version"]) == \
        ("cf_manifest", "neoforge", "21.1.77", "1.21.1")
    srv = str(tmp_path / "srv")
    res = packs.install(plan, srv, "java")
    assert open(os.path.join(srv, "mods", "jei-1.21.1-19.0.0.1.jar"), "rb").read() == b"jei jar"
    assert not os.path.exists(os.path.join(srv, "mods", "closed-1.0.jar"))
    assert [m["name"] for m in res["manual"]] == ["Closed Mod"]
    assert res["manual"][0]["url"] == "https://www.curseforge.com/minecraft/mc-mods/closed-mod/files/7000002"
    assert res["skipped"] == ["pretty-1.0.jar"]                        # client-only
    assert all("closed" not in u for u in fakenet.urls())                # never fetched, never scraped
    assert "closed-mod/files/7000002" in open(os.path.join(srv, packs.MANUAL_FILE)).read()
    assert open(os.path.join(srv, "config", "atm.toml")).read() == "x=1"
    body = json.loads(next(r for r in fakenet.requests if r.full_url.endswith("/v1/mods/files")).data)
    assert body == {"fileIds": [7000001, 7000002, 7000003]}             # the optional file isn't asked for


def test_curseforge_prefers_the_server_pack(fakenet, home, tmp_path, monkeypatch):
    cf_key()
    files = fixture("curseforge_files.json")["data"]
    old = files[2]                                                       # has serverPackFileId 5000002
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("ServerFiles-1.0/server.jar", b"x")
        z.writestr("ServerFiles-1.0/mods/a.jar", b"a")
        z.writestr("ServerFiles-1.0/startserver.sh", b"#!/bin/sh")
    sp = {"id": 5000002, "displayName": "Server Files 1.0", "fileName": "ServerFiles-1.0.zip", "hashes": [],
          "downloadUrl": "https://edge.forgecdn.net/files/5000/2/ServerFiles-1.0.zip", "isServerPack": True,
          "gameVersions": ["1.21.1", "NeoForge"]}
    fakenet.add("https://api.curseforge.com/v1/mods/925200", {"data": fixture("curseforge_search.json")["data"][0]})
    fakenet.add("https://api.curseforge.com/v1/mods/925200/files/5000001", {"data": old})
    fakenet.add("https://api.curseforge.com/v1/mods/925200/files/5000002", {"data": sp})
    fakenet.add(sp["downloadUrl"], buf.getvalue())
    called = []
    monkeypatch.setattr(loaders, "install", lambda *a, **k: called.append(a) or {})
    plan = packs.resolve("curseforge", "925200", "5000001", str(tmp_path / "work"))
    assert plan["kind"] == "cf_serverpack"
    assert old["downloadUrl"] is None and not any("ATM10-1.0" in u for u in fakenet.urls())
    srv = str(tmp_path / "srv")
    res = packs.install(plan, srv, "java")
    assert os.path.exists(os.path.join(srv, "mods", "a.jar")) and os.path.exists(os.path.join(srv, "server.jar"))
    assert called == [] and res["info"]["launch"]                        # the pack's own server jar is used
