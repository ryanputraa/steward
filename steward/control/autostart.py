"""Start Steward when the user logs in.

    enable()    Windows: a hidden .vbs in the Startup folder; macOS: a LaunchAgent; Linux: a systemd user unit
                (an XDG autostart .desktop file where systemd isn't there)
    disable()   removes it
    status()    {"enabled", "path", "kind"}
    sync()      makes it match the setting schedule.start_at_login (called when Steward starts and when the
                setting is saved in the panel); rewrites the file when Steward's Python has moved

Each runs `python -m steward run` (pythonw on Windows, so no console window), with STEWARD_HOME passed along when
it isn't the default. The Minecraft server is started by Steward itself (schedule.start_server_with_steward).

For tests: STEWARD_AUTOSTART_DIR puts the file in that folder, STEWARD_AUTOSTART_OS picks the kind (windows, mac,
linux, desktop), and nothing is registered with launchctl or systemctl while STEWARD_AUTOSTART_DIR is set.
"""
import os
import shutil
import subprocess
import sys

from steward import config

LABEL = "com.steward.daemon"


def _os():
    o = os.environ.get("STEWARD_AUTOSTART_OS")
    if o:
        return o
    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform == "darwin":
        return "mac"
    if shutil.which("systemctl") and os.path.isdir("/run/systemd/system"):
        return "linux"
    return "desktop"


def _dry():
    return bool(os.environ.get("STEWARD_AUTOSTART_DIR"))


def _dir(kind):
    o = os.environ.get("STEWARD_AUTOSTART_DIR")
    if o:
        return o
    home = os.path.expanduser("~")
    if kind == "windows":
        return os.path.join(os.environ.get("APPDATA") or os.path.join(home, "AppData", "Roaming"),
                            "Microsoft", "Windows", "Start Menu", "Programs", "Startup")
    if kind == "mac":
        return os.path.join(home, "Library", "LaunchAgents")
    if kind == "linux":
        return os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.join(home, ".config"), "systemd", "user")
    return os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.join(home, ".config"), "autostart")


FILES = {"windows": "Steward.vbs", "mac": LABEL + ".plist", "linux": "steward.service", "desktop": "steward.desktop"}


def path(kind=None):
    kind = kind or _os()
    return os.path.join(_dir(kind), FILES[kind])


def python(kind=None):
    exe = sys.executable
    if (kind or _os()) == "windows":
        cand = os.path.join(os.path.dirname(exe), "pythonw.exe")
        if os.path.exists(cand) or _dry():
            return cand
    return exe


def _env():
    """STEWARD_HOME when it isn't the default, so the started copy finds the same settings."""
    h = config.home()
    default = os.path.abspath(os.path.join(os.path.expanduser("~"), "Steward"))
    return {"STEWARD_HOME": h} if os.path.normcase(h) != os.path.normcase(default) else {}


def login_path(py=None, current=None):
    """PATH for Steward started at login. launchd and systemd start it with a bare PATH (/usr/bin:/bin...) that
    lacks ~/.local/bin (Claude Code's installer), Homebrew and npm's node; Claude Code installed with npm is a
    node script and fails without node on PATH. Steward's own Python folder, the usual install places and the
    PATH of whoever turned this on (a terminal has the user's real one) go in, in that order."""
    home = os.path.expanduser("~")
    dirs = [os.path.dirname(py or sys.executable), os.path.join(home, ".local", "bin"),
            os.path.join(home, ".claude", "local"), "/opt/homebrew/bin", "/usr/local/bin"]
    dirs += (os.environ.get("PATH", "") if current is None else current).split(":")   # launchd/systemd only
    dirs += ["/usr/bin", "/bin", "/usr/sbin", "/sbin"]
    out = []
    for d in dirs:
        if d and d not in out and ":" not in d and "\n" not in d:
            out.append(d)
    return ":".join(out)


def vbs_string(text):
    """A VBScript string expression for text. Windows Script Host reads a .vbs file in the ANSI code page, so
    letters outside ASCII (a user folder like C:\\Users\\José) are spelled with ChrW() and the file stays ASCII."""
    parts, run = [], ""
    for ch in text:
        if ord(ch) < 128 and ch.isprintable():
            run += '""' if ch == '"' else ch
            continue
        if run:
            parts.append(f'"{run}"')
            run = ""
        units = ch.encode("utf-16-le")
        for i in range(0, len(units), 2):
            parts.append(f"ChrW({int.from_bytes(units[i:i + 2], 'little')})")
    if run or not parts:
        parts.append(f'"{run}"')
    return " & ".join(parts)


def _xml(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def content(kind=None):
    kind = kind or _os()
    py = python(kind)
    env = _env()
    if kind == "windows":
        lines = ['Set sh = CreateObject("WScript.Shell")']
        for k, v in env.items():
            lines.append(f'sh.Environment("Process")("{k}") = {vbs_string(v)}')
        # -P: the folder the Startup script runs in never stands in for the steward package
        lines.append(f'sh.Run {vbs_string(chr(34) + py + chr(34) + " -P -m steward run")}, 0, False')
        return "\r\n".join(lines) + "\r\n"
    if kind == "mac":
        envxml = "".join(f"\n      <key>{_xml(k)}</key><string>{_xml(v)}</string>" for k, v in env.items())
        logs = config.logs_dir()
        return f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
  <dict>
    <key>Label</key><string>{LABEL}</string>
    <key>ProgramArguments</key>
    <array><string>{_xml(py)}</string><string>-P</string><string>-m</string><string>steward</string><string>run</string></array>
    <key>RunAtLoad</key><true/>
    <key>KeepAlive</key><dict><key>SuccessfulExit</key><false/></dict>
    <key>ProcessType</key><string>Interactive</string>
    <key>AbandonProcessGroup</key><true/>
    <key>StandardOutPath</key><string>{_xml(os.path.join(logs, "launchd.log"))}</string>
    <key>StandardErrorPath</key><string>{_xml(os.path.join(logs, "launchd.log"))}</string>
    <key>EnvironmentVariables</key>
    <dict>{envxml}
      <key>PYTHONUNBUFFERED</key><string>1</string>
      <key>PATH</key><string>{_xml(login_path(py))}</string>
    </dict>
  </dict>
</plist>
"""
    if kind == "linux":
        envlines = "".join(f'Environment="{k}={v}"\n' for k, v in env.items())
        # KillMode=process: stopping Steward must not take the Minecraft server (started detached) down with it
        return f"""[Unit]
Description=Steward (Minecraft server manager)
After=network-online.target

[Service]
Type=simple
ExecStart="{py}" -P -m steward run
Environment="PATH={login_path(py)}"
{envlines}Restart=on-failure
RestartSec=10
KillMode=process

[Install]
WantedBy=default.target
"""
    envprefix = "env " + " ".join(f"{k}={v}" for k, v in env.items()) + " " if env else ""
    return f"""[Desktop Entry]
Type=Application
Name=Steward
Comment=Minecraft server manager
Exec={envprefix}"{py}" -P -m steward run
Terminal=false
X-GNOME-Autostart-enabled=true
"""


def _register(kind, on):
    if _dry():
        return
    try:
        if kind == "mac":
            subprocess.run(["launchctl", "unload" if not on else "load", "-w", path(kind)], capture_output=True,
                           timeout=30)
        elif kind == "linux":
            subprocess.run(["systemctl", "--user", "daemon-reload"], capture_output=True, timeout=30)
            subprocess.run(["systemctl", "--user", "enable" if on else "disable", "steward.service"],
                           capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        pass


def enable():
    kind = _os()
    p = path(kind)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8", newline="") as f:
        f.write(content(kind))
    _register(kind, True)
    return status()


def disable():
    kind = _os()
    p = path(kind)
    if os.path.exists(p):
        _register(kind, False)
        os.remove(p)
    return status()


def status():
    kind = _os()
    p = path(kind)
    return {"enabled": os.path.exists(p), "path": p, "kind": kind}


def sync():
    """Turns start at login on or off to match schedule.start_at_login. Returns status(), or None if it failed."""
    want = bool(config.get("schedule.start_at_login", True))
    kind = _os()
    p = path(kind)
    try:
        if not want:
            return disable() if os.path.exists(p) else status()
        try:
            with open(p, encoding="utf-8", newline="") as f:
                current = f.read()
        except OSError:
            current = None
        return enable() if current != content(kind) else status()
    except OSError:
        return None


def main(args):
    a = args[:1]
    if a == ["on"]:
        print(enable())
    elif a == ["off"]:
        print(disable())
    else:
        print(status())
    return 0
