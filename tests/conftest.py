"""Shared by every test folder: no test ever reaches the internet (STEWARD_OFFLINE makes every download fail)."""
import pytest


@pytest.fixture(autouse=True)
def _offline(monkeypatch, tmp_path_factory):
    monkeypatch.setenv("STEWARD_OFFLINE", "1")
    # Steward turns on start at login when it starts: never on the computer running the tests
    monkeypatch.setenv("STEWARD_AUTOSTART_DIR", str(tmp_path_factory.mktemp("autostart")))
