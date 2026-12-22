"""Fixtures for the installer and hosting tests: a Steward home in a temp folder, and a fake internet.

FakeNet replaces net._urlopen (the one place Steward opens a connection) with answers from a dict of
url -> bytes | dict | list | callable(request) -> bytes, and records every request. Unknown addresses get a 404.
"""
import hashlib
import io
import json
import os
import urllib.error

import pytest

FIX = os.path.join(os.path.dirname(__file__), "fixtures")


def fixture(name):
    with open(os.path.join(FIX, name), "rb") as f:
        data = f.read()
    return json.loads(data) if name.endswith(".json") else data


def sha(algo, data):
    return hashlib.new(algo, data).hexdigest()


class FakeResponse(io.BytesIO):
    def __init__(self, data, status=200):
        super().__init__(data)
        self.status = status
        self.headers = {"Content-Length": str(len(data))}


class FakeNet:
    def __init__(self):
        self.routes = {}
        self.requests = []

    def add(self, url, answer):
        self.routes[url] = answer
        return self

    def urls(self):
        return [r.full_url for r in self.requests]

    def __call__(self, req, timeout):
        self.requests.append(req)
        ans = self.routes.get(req.full_url)
        if ans is None:
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, io.BytesIO(b""))
        if callable(ans):
            ans = ans(req)
        if isinstance(ans, Exception):
            raise ans
        if isinstance(ans, (dict, list)):
            ans = json.dumps(ans).encode()
        elif isinstance(ans, str):
            ans = ans.encode()
        return FakeResponse(ans)


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home"
    h.mkdir()
    monkeypatch.setenv("STEWARD_HOME", str(h))
    monkeypatch.setenv("HOME", str(tmp_path / "userhome"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "userhome"))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    (tmp_path / "userhome").mkdir()
    return h


@pytest.fixture
def fakenet(monkeypatch, home):
    from steward.install import net
    fn = FakeNet()
    monkeypatch.setattr(net, "_urlopen", fn)
    monkeypatch.setattr(net.time, "sleep", lambda s: None)
    return fn


SERVER_JAR = b"fake minecraft server"


@pytest.fixture
def vanilla_net(fakenet, monkeypatch):
    from steward.install import java
    fakenet.add("https://piston-meta.mojang.com/mc/game/version_manifest_v2.json", fixture("mojang_manifest.json"))
    meta = fixture("mojang_1.21.1.json")
    meta["downloads"]["server"]["sha1"] = sha("sha1", SERVER_JAR)
    fakenet.add("https://piston-meta.mojang.com/v1/packages/ccc/1.21.1.json", meta)
    fakenet.add(meta["downloads"]["server"]["url"], SERVER_JAR)
    monkeypatch.setattr(java, "ensure", lambda major, progress=None: f"/fake/java{major}")
    return fakenet
