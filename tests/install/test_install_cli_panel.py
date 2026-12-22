"""The installer through the panel's API functions and the steward command, as setup.js and a terminal use them."""
from steward import cli, config


def test_panel_setup_flow(vanilla_net, home, capsys):
    from steward.panel import api
    s = api.setup_get()
    assert s["needed"] is True and s["installed"] is False and s["eula"] is False
    assert set(s["claude"]) >= {"installed", "path", "version", "auth", "api_key_set", "logged_in"}
    assert s["eula_url"] == "https://aka.ms/MinecraftEULA" and "claude" in s["login_help"]
    # the install is refused until the user accepts the EULA
    r = api.setup_post({"action": "install", "kind": "loader", "spec": {"loader": "vanilla", "mc_version": "1.21.1"}})
    assert r["ok"] is False
    assert api.setup_post({"action": "accept_eula", "accept": True})["ok"]
    r = api.setup_post({"action": "install", "kind": "loader",
                        "spec": {"loader": "vanilla", "mc_version": "1.21.1", "loader_version": ""}})
    assert r["ok"] and r["job"]
    from steward.install import jobs
    jobs.wait(r["job"], 30)
    st = api.job_status(r["job"])
    assert st["ok"] and st["state"] == "done" and st["progress"] == 1.0 and isinstance(st["log"], list)
    s = api.setup_get()
    assert s["installed"] and s["eula"] and not s["needed"]          # same folder: the acceptance still counts
    assert api.mc_versions("vanilla")["versions"][0] == "1.21.4"


def test_panel_hosting_status(fakenet, home):
    from steward.panel import api
    d = api.hosting_get()
    assert d["status"]["game_port"] == 25565 and "status_error" not in d and fakenet.urls() == []


def test_cli_install_loader(vanilla_net, home, capsys):
    assert cli.main(["install", "loader", "vanilla", "1.21.1"]) == 0
    out = capsys.readouterr().out
    assert "Done: Installed vanilla for Minecraft 1.21.1." in out
    assert config.load()["servers"]["main"]["loader"] == "vanilla"


def test_cli_install_usage_and_errors(home, capsys):
    assert cli.main(["install"]) == 2
    assert cli.main(["install", "loader", "bukkit", "1.21.1"]) == 1
    assert "Unknown loader" in capsys.readouterr().out


def test_cli_hosting_status(fakenet, home, capsys):
    fakenet.add("https://api.ipify.org", "203.0.113.7")
    assert cli.main(["hosting", "status"]) == 0
    assert "Public IP:         203.0.113.7" in capsys.readouterr().out


def test_terminal_wizard_eula_needs_the_words(home, monkeypatch, capsys):
    from steward.install import eula, setup
    inst = config.instance()
    monkeypatch.setattr("builtins.input", lambda prompt="": "yes")
    assert setup.eula_step(inst) is False and not eula.accepted(inst)
    monkeypatch.setattr("builtins.input", lambda prompt="": "I accept")
    assert setup.eula_step(inst) is True and eula.accepted(inst)


def test_terminal_wizard_eula_explains_and_retries(home, monkeypatch, capsys):
    from steward.install import eula, setup
    inst = config.instance()
    answers = iter(["yes", '"I accept"'])
    monkeypatch.setattr("builtins.input", lambda prompt="": next(answers))
    assert setup.eula_step(inst) is True and eula.accepted(inst)
    assert "two words" in capsys.readouterr().out


def test_terminal_wizard_eula_enter_stops(home, monkeypatch):
    from steward.install import eula, setup
    inst = config.instance()
    monkeypatch.setattr("builtins.input", lambda prompt="": "")
    assert setup.eula_step(inst) is False and not eula.accepted(inst)


def test_cli_hosting_status_certificate_in_words(fakenet, home, capsys):
    fakenet.add("https://api.ipify.org", "203.0.113.7")
    assert cli.main(["hosting", "status"]) == 0
    out = capsys.readouterr().out
    assert "Certificate:       none" in out and "{" not in out


def test_cli_status_and_start_before_anything_is_installed(home, capsys):
    assert cli.main(["status"]) == 0
    assert "No Minecraft server is installed yet" in capsys.readouterr().out
    assert cli.main(["start"]) == 1
    assert "steward setup" in capsys.readouterr().out


def test_setup_panel_opens_the_wizard(home, monkeypatch):
    from steward.install import setup
    from steward.panel import window
    seen = {}
    monkeypatch.setattr(window, "main", lambda args=None: seen.setdefault("args", args) and 0)
    setup.main(["--panel"])
    assert seen["args"] == ["--setup"]
