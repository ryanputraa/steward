"""A Steward home in a temp folder, with one server, for the source tests."""
import json

import pytest


@pytest.fixture
def inst(tmp_path, monkeypatch):
    home = tmp_path / "home"
    server = tmp_path / "server"
    home.mkdir()
    (server / "mods").mkdir(parents=True)
    (server / "server.properties").write_text("level-name=world\n", encoding="utf-8")
    (home / "steward.json").write_text(json.dumps({
        "active": "main", "knowledge": {"decompile": "on"},
        "servers": {"main": {"dir": str(server), "loader": "neoforge"}}}), encoding="utf-8")
    monkeypatch.setenv("STEWARD_HOME", str(home))
    from steward import config
    return config.instance()
