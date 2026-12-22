import os
import plistlib

import pytest

from steward.control import autostart


@pytest.fixture
def where(tmp_path, monkeypatch, home):
    d = tmp_path / "autostart"
    monkeypatch.setenv("STEWARD_AUTOSTART_DIR", str(d))
    return d


def test_windows_startup_vbs(where, monkeypatch, home):
    monkeypatch.setenv("STEWARD_AUTOSTART_OS", "windows")
    st = autostart.enable()
    assert st["enabled"] and st["path"] == str(where / "Steward.vbs")
    text = (where / "Steward.vbs").read_text()
    assert "pythonw.exe" in text and "-m steward run" in text and ", 0, False" in text
    assert f'("STEWARD_HOME") = "{home.home}"' in text
    assert not autostart.disable()["enabled"]
    assert not (where / "Steward.vbs").exists()


def test_mac_launch_agent(where, monkeypatch, home):
    monkeypatch.setenv("STEWARD_AUTOSTART_OS", "mac")
    autostart.enable()
    with open(where / "com.steward.daemon.plist", "rb") as f:
        p = plistlib.load(f)
    assert p["Label"] == "com.steward.daemon" and p["RunAtLoad"] is True
    assert p["AbandonProcessGroup"] is True        # stopping Steward leaves the Minecraft server running
    assert p["ProgramArguments"][1:] == ["-P", "-m", "steward", "run"]
    assert "/opt/homebrew/bin" in p["EnvironmentVariables"]["PATH"].split(":")      # launchd's PATH is bare
    assert p["EnvironmentVariables"]["STEWARD_HOME"] == str(home.home)
    autostart.disable()
    assert not os.listdir(where)


def test_linux_systemd_unit_keeps_the_server_alive(where, monkeypatch):
    monkeypatch.setenv("STEWARD_AUTOSTART_OS", "linux")
    autostart.enable()
    text = (where / "steward.service").read_text()
    assert "-m steward run" in text and "KillMode=process" in text and "WantedBy=default.target" in text
    assert autostart.status()["enabled"]


def test_desktop_fallback(where, monkeypatch):
    monkeypatch.setenv("STEWARD_AUTOSTART_OS", "desktop")
    autostart.enable()
    text = (where / "steward.desktop").read_text()
    assert text.startswith("[Desktop Entry]") and "-m steward run" in text


def test_sync_follows_the_setting(where, monkeypatch, home):
    from steward import config
    monkeypatch.setenv("STEWARD_AUTOSTART_OS", "windows")
    assert autostart.sync()["enabled"]                      # on by default
    (where / "Steward.vbs").write_text("old")
    assert autostart.sync()["enabled"] and "-m steward run" in (where / "Steward.vbs").read_text()
    config.set_value("schedule.start_at_login", False)
    assert not autostart.sync()["enabled"] and not (where / "Steward.vbs").exists()
