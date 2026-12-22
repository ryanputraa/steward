"""The file browser stays inside the server folder, and deletes go to the trash."""
import os
import urllib.parse

import pytest

from steward.panel.files import TRASH, Browser, Denied


@pytest.fixture
def tree(tmp_path):
    root = tmp_path / "server"
    outside = tmp_path / "outside"
    (root / "config").mkdir(parents=True)
    (root / "mods").mkdir()
    outside.mkdir()
    (root / "config" / "a.toml").write_bytes(b"a = 1\n")
    (root / "mods" / "x.jar").write_bytes(b"PK")
    (outside / "secret.txt").write_text("keep out")
    return root, outside


def q(p):
    return urllib.parse.quote(p, safe="")


def test_dotdot_is_refused(tree):
    root, outside = tree
    fb = Browser(str(root))
    for bad in ("..", "../outside", "config/../../outside/secret.txt", "..\\outside", "config/..",
                "C:/Windows", "con", "a\x00b"):
        with pytest.raises(Denied):
            fb.resolve(bad)


def test_absolute_paths_stay_inside(tree):
    root, outside = tree
    fb = Browser(str(root))
    if os.name == "nt":                                           # a drive letter is never a usable name
        with pytest.raises(Denied):
            fb.resolve(str(outside / "secret.txt"))
    else:
        rel, real = fb.resolve(str(outside / "secret.txt"))
        assert real.startswith(os.path.realpath(root) + os.sep)   # read as a path inside the server folder
    with pytest.raises(Denied):
        fb.read_text(str(outside / "secret.txt"))
    assert fb.resolve("/config/a.toml")[0] == "config/a.toml"


def test_links_out_of_the_folder_are_refused(tree):
    root, outside = tree
    fb = Browser(str(root))
    try:
        os.symlink(outside, root / "escape")
        os.symlink(outside / "secret.txt", root / "config" / "secret_link.txt")
    except (OSError, NotImplementedError):
        pytest.skip("can't make links here")
    for p in ("escape", "escape/secret.txt", "config/secret_link.txt"):
        with pytest.raises(Denied):
            fb.read_text(p)
        with pytest.raises(Denied):
            fb.open_download(p)
    with pytest.raises(Denied):
        fb.listing("escape")
    with pytest.raises(Denied):
        fb.action({"action": "save", "path": "config/secret_link.txt", "text": "pwned"})
    with pytest.raises(Denied):
        fb.action({"action": "mkdir", "path": "escape", "name": "x"})
    with pytest.raises(Denied):
        fb.upload("escape", "x.txt", 2, None)
    entries = {e["name"]: e for e in fb.listing("")["entries"]}
    assert entries["escape"]["link"] and entries["escape"]["outside"]
    # deleting the link moves the link, never what it points to
    r = fb.action({"action": "delete", "path": "escape"})
    assert r["ok"]
    assert (outside / "secret.txt").read_text() == "keep out"
    assert os.path.islink(os.path.join(root, r["trash"]))
    r2 = fb.action({"action": "delete", "path": r["trash"]})
    assert r2["gone"] and (outside / "secret.txt").exists()


def test_zip_skips_links(tree):
    import io
    import zipfile
    root, outside = tree
    try:
        os.symlink(outside, root / "config" / "escape")
    except (OSError, NotImplementedError):
        pytest.skip("can't make links here")
    fb = Browser(str(root))
    buf = io.BytesIO()
    fb.stream_zip(str(root / "config"), buf)
    names = zipfile.ZipFile(io.BytesIO(buf.getvalue())).namelist()
    assert names == ["config/a.toml"]


def test_delete_goes_to_trash_and_restores(tree):
    root, _ = tree
    fb = Browser(str(root))
    r = fb.action({"action": "delete", "path": "config/a.toml"})
    assert r["ok"] and not (root / "config" / "a.toml").exists()
    assert r["trash"].startswith(TRASH + "/") and r["trash"].endswith("/config/a.toml")
    assert (root / r["trash"]).read_text() == "a = 1\n"
    listing = fb.listing(TRASH)
    assert listing["trash"] and len(listing["entries"]) == 1
    back = fb.action({"action": "restore", "path": r["trash"]})
    assert back == {"ok": True, "path": "config/a.toml"}
    assert (root / "config" / "a.toml").read_text() == "a = 1\n"
    assert fb.listing(TRASH)["entries"] == []                   # the empty dated folder is tidied away
    # a second delete of the same name doesn't overwrite the first in the trash
    fb.action({"action": "delete", "path": "config/a.toml"})
    (root / "config" / "a.toml").write_text("again")
    fb.action({"action": "delete", "path": "config/a.toml"})
    assert len(fb.listing(TRASH)["entries"]) == 2
    # restoring over a file that's there again is refused
    first = fb.listing(TRASH)["entries"][0]["name"]
    (root / "config" / "a.toml").write_text("new")
    with pytest.raises(Denied):
        fb.action({"action": "restore", "path": f"{TRASH}/{first}/config/a.toml"})
    # only trash can be restored; the server folder itself can't be deleted
    with pytest.raises(Denied):
        fb.action({"action": "restore", "path": "config/a.toml"})
    with pytest.raises(Denied):
        fb.action({"action": "delete", "path": ""})
    # emptying the trash
    assert fb.action({"action": "delete", "path": TRASH})["gone"]
    assert not (root / TRASH).exists()


def test_edit_rename_and_mods(tree):
    root, _ = tree
    fb = Browser(str(root))
    f = fb.read_text("config/a.toml")
    assert f["kind"] == "text" and f["text"] == "a = 1\n"
    assert fb.action({"action": "save", "path": "config/a.toml", "text": "a = 2\n", "mtime": f["mtime"]})["ok"]
    stale = fb.action({"action": "save", "path": "config/a.toml", "text": "a = 3\n", "mtime": f["mtime"]})
    assert stale.get("conflict") and (root / "config" / "a.toml").read_text() == "a = 2\n"
    assert fb.action({"action": "rename", "path": "config/a.toml", "name": "b.toml"})["path"] == "config/b.toml"
    with pytest.raises(Denied):
        fb.action({"action": "rename", "path": "config/b.toml", "name": "../b.toml"})
    assert fb.action({"action": "toggle_mod", "path": "mods/x.jar"})["path"] == "mods/x.jar.disabled"
    assert fb.action({"action": "toggle_mod", "path": "mods/x.jar.disabled"})["path"] == "mods/x.jar"
    with pytest.raises(Denied):
        fb.action({"action": "toggle_mod", "path": "config/b.toml"})


def test_files_over_http(panel):
    c = panel.client
    s = panel.home.server
    (s / "config").mkdir()
    (s / "config" / "a.toml").write_bytes(b"a = 1\n")
    code, d, _ = c.get("/api/files?path=")
    assert code == 200 and {"config", "server.properties"} <= {e["name"] for e in d["entries"]}
    for bad in ("..", "../home/steward.json", "config/../../home"):
        code, d, _ = c.get("/api/files/read?path=" + q(bad))
        assert code == 403 and d["ok"] is False
        code, d, _ = c.get("/api/files/download?path=" + q(bad))
        assert code == 403
    code, d, _ = c.get("/api/files/read?path=" + q(str(panel.home.home / "steward.json")))
    assert d.get("ok") is False and "text" not in d
    code, body, r = c.get("/api/files/download?path=config/a.toml")
    assert code == 200 and body == b"a = 1\n" and "attachment" in r.getheader("Content-Disposition")
    code, d, _ = c.post("/api/files", {"action": "delete", "path": "config/a.toml"})
    assert d["ok"] and not (s / "config" / "a.toml").exists()
    code, d, _ = c.post("/api/files", {"action": "restore", "path": d["trash"]})
    assert d["ok"] and (s / "config" / "a.toml").exists()
    code, d, _ = c.post("/api/files", {"action": "delete", "path": "../home/steward.json"})
    assert d["ok"] is False and (panel.home.home / "steward.json").exists()
    code, d, _ = c.post("/api/files/upload?path=config&name=new.txt", raw=b"hello",
                        headers={"Content-Type": "application/octet-stream"})
    assert d["ok"] and (s / "config" / "new.txt").read_bytes() == b"hello"
    code, d, _ = c.post("/api/files/upload?path=config&name=new.txt", raw=b"again",
                        headers={"Content-Type": "application/octet-stream"})
    assert d["ok"] is False and d["exists"]
    code, d, _ = c.post("/api/files/upload?path=..&name=x.txt", raw=b"x",
                        headers={"Content-Type": "application/octet-stream"})
    assert d["ok"] is False and not (panel.home.tmp / "x.txt").exists()
    code, d, _ = c.post("/api/files/upload?path=config&name=up.txt", raw=b"x", panel=False)
    assert code == 403 and not (s / "config" / "up.txt").exists()
