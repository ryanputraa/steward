"""Claude Code, Steward's brain: find it, install it (on the user's request), check it answers, keep an API key.

    claude_setup.status()   -> {"installed", "path", "version", "auth": "account"|"api_key", "api_key_set",
                                "logged_in": True|False|None}
    claude_setup.set_api_key(key) / clear_api_key()
    claude_setup.check()    -> {"ok", "detail"}      asks Claude for a one-word answer
    claude_setup.install(progress)                   runs Anthropic's official installer for this OS

Steward runs the user's own `claude` and never touches its login. logged_in is read from whether Claude Code has
saved a login (not what it holds); None means Steward can't tell (on macOS the login is in the Keychain) and a
check() settles it.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

from steward import config
from steward.install import keys, net, util
from steward.install.net import UserError

WIN = sys.platform.startswith("win")
KEY_NAME = "api_key"
INSTALL_PS1 = "https://claude.ai/install.ps1"
INSTALL_SH = "https://claude.ai/install.sh"
_version_cache = {}


def _exe_names():
    return ("claude.exe", "claude.cmd", "claude") if WIN else ("claude",)


def candidates():
    home = os.path.expanduser("~")
    dirs = [os.path.join(home, ".local", "bin"), os.path.join(home, ".claude", "local")]
    if WIN:
        prof = os.environ.get("USERPROFILE") or home
        dirs = [os.path.join(prof, ".local", "bin"), os.path.join(prof, ".claude", "local")]
        if os.environ.get("APPDATA"):
            dirs.append(os.path.join(os.environ["APPDATA"], "npm"))
    else:
        dirs += ["/opt/homebrew/bin", "/usr/local/bin"]
    return [os.path.join(d, n) for d in dirs for n in _exe_names()]


def find():
    """The claude command: the configured one, on PATH, or in the places the installers put it. None if absent."""
    cfg = (config.get("claude.command") or "").strip()
    if cfg and os.path.isfile(cfg):
        return cfg
    hit = shutil.which("claude")
    if hit:
        return hit
    for c in candidates():
        if os.path.isfile(c) and (WIN or os.access(c, os.X_OK)):
            return c
    return None


def _run(cmd, timeout, env=None, cwd=None):
    from steward.bridge.runner import launch_argv          # an npm claude.cmd runs its node script directly
    cmd = launch_argv(cmd[0]) + list(cmd[1:])
    kw = {"creationflags": 0x08000000} if WIN else {}
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                          env=env, cwd=cwd, stdin=subprocess.DEVNULL, **kw)


def version(path):
    try:
        stamp = os.path.getmtime(path)
    except OSError:
        return ""
    if _version_cache.get(path, (None,))[0] == stamp:
        return _version_cache[path][1]
    try:
        r = _run([path, "--version"], 20)
        m = re.search(r"\d+\.\d+\.\d+[\w.\-]*", r.stdout or "")
        v = m.group(0) if m else ""
    except (OSError, subprocess.SubprocessError):
        v = ""
    _version_cache[path] = (stamp, v)
    return v


def api_key():
    return keys.read(KEY_NAME)


def _config_dir():
    return os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")


def _last_check():
    try:
        with open(os.path.join(config.home(), "data", "claude_check.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save_check(d):
    p = os.path.join(config.home(), "data", "claude_check.json")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(d, f)


def logged_in():
    """Whether Claude Code has an account login saved: True, False, or None when it can't be told from outside."""
    cdir = _config_dir()
    if os.path.isfile(os.path.join(cdir, ".credentials.json")):
        return True
    for p in (os.path.join(os.path.dirname(cdir), ".claude.json"), os.path.join(cdir, ".claude.json")):
        try:
            with open(p, encoding="utf-8") as f:
                if (json.load(f) or {}).get("oauthAccount"):
                    return True
        except (OSError, ValueError):
            continue
    last = _last_check()
    if last.get("auth") == "account":
        return bool(last.get("ok"))
    if sys.platform == "darwin":
        return None                 # the login lives in the Keychain
    return False


GIT_URL = "https://git-scm.com/downloads/win"


def git_bash():
    """Claude Code on Windows runs its commands through Git Bash. The path to bash.exe, or "" when Git for Windows
    isn't installed. Always "/bin/bash"-like truthy on other systems."""
    if os.name != "nt":
        return shutil.which("bash") or "/bin/sh"
    own = os.environ.get("CLAUDE_CODE_GIT_BASH_PATH")
    if own and os.path.isfile(own):
        return own
    for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"),
                 os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs")):
        if base:
            p = os.path.join(base, "Git", "bin", "bash.exe")
            if os.path.isfile(p):
                return p
    git = shutil.which("git")
    if git:     # ...\Git\cmd\git.exe -> ...\Git\bin\bash.exe
        p = os.path.join(os.path.dirname(os.path.dirname(git)), "bin", "bash.exe")
        if os.path.isfile(p):
            return p
    return ""


def status():
    path = find()
    key_set = bool(api_key())
    gb = git_bash()
    return {"installed": bool(path), "path": path or "", "version": version(path) if path else "",
            "auth": "api_key" if key_set else "account", "api_key_set": key_set,
            "logged_in": logged_in() if path else False,
            "git_bash": bool(gb), "git_help": "" if gb else
            f"Claude Code on Windows needs Git for Windows. Install it from {GIT_URL}, then check again."}


def set_api_key(key):
    key = (key or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_\-]{20,300}", key):
        raise UserError("That doesn't look like an API key. Copy the whole key from the Claude Console.")
    keys.write(KEY_NAME, key)
    config.update({"claude": {"auth": "api_key"}})
    return True


def clear_api_key():
    keys.delete(KEY_NAME)
    config.update({"claude": {"auth": "account"}})
    return True


def login_help():
    return ("To use your Claude account (Pro or Max):\n"
            "  1. Open a terminal: Command Prompt or PowerShell on Windows, Terminal on a Mac or Linux.\n"
            "  2. Type  claude  and press Enter.\n"
            "  3. Pick \"Claude account\" when it asks how to log in, and finish in the browser window it opens.\n"
            "  4. Type  /exit  to leave, then come back here and check that Claude works.\n"
            "\n"
            "Or use an API key instead: create one in the Claude Console (console.anthropic.com, under API keys)\n"
            "and paste it here. Use is then billed to that Console account.")


def env():
    """The environment to run claude with: the saved API key when there is one."""
    e = dict(os.environ)
    key = api_key()
    if key:
        e["ANTHROPIC_API_KEY"] = key
    return e


def check(timeout=90):
    """Asks Claude for a one-word answer. {"ok": bool, "detail": plain words}."""
    path = find()
    if not path:
        return {"ok": False, "detail": "Claude Code isn't installed yet."}
    if not git_bash():
        return {"ok": False, "detail": f"Claude Code on Windows needs Git for Windows. Install it from {GIT_URL}, "
                                      "then check again."}
    auth = "api_key" if api_key() else "account"
    with tempfile.TemporaryDirectory(prefix="steward-check-") as cwd:
        try:
            r = _run([path, "-p", "Reply with OK", "--output-format", "json"], timeout, env=env(), cwd=cwd)
        except subprocess.TimeoutExpired:
            return {"ok": False, "detail": f"Claude didn't answer within {timeout} seconds."}
        except OSError as e:
            return {"ok": False, "detail": f"Couldn't run Claude Code: {e.strerror or e}"}
    out = (r.stdout or "").strip()
    data = {}
    for line in reversed(out.splitlines()):
        try:
            data = json.loads(line)
            break
        except ValueError:
            continue
    text = str(data.get("result") or "").strip()
    ok = r.returncode == 0 and not data.get("is_error") and bool(data)
    if ok:
        detail = "Claude answered" + (f": {text[:60]}" if text else ".")
    else:
        lines = (r.stderr or out or "").strip().splitlines()
        msg = text or (lines[-1] if lines else f"exit code {r.returncode}")
        if re.search(r"log ?in|/login|not logged|authenticat|invalid api key|401", msg, re.I):
            detail = ("Claude Code isn't logged in" + (" (the API key was refused)" if auth == "api_key" else "")
                      + f": {msg[:200]}")
        else:
            detail = f"Claude didn't answer: {msg[:300]}"
    _save_check({"ok": ok, "auth": auth, "at": time.time()})
    return {"ok": ok, "detail": detail}


def install_command():
    if WIN:
        return ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", f"irm {INSTALL_PS1} | iex"]
    if shutil.which("curl"):
        return ["bash", "-c", f"curl -fsSL {INSTALL_SH} | bash"]
    return None


def install(progress=None):
    """Runs Anthropic's official Claude Code installer. Only call this from the user's own request."""
    util.report(progress, 0.05, "Running the Claude Code installer from claude.ai")
    cmd = install_command()
    with tempfile.TemporaryDirectory(prefix="steward-claude-") as tmp:
        if cmd is None:                   # no curl: fetch the script ourselves and give it to bash
            script = os.path.join(tmp, "install.sh")
            with open(script, "wb") as f:
                f.write(net.fetch(INSTALL_SH))
            cmd = ["bash", script]
        util.run_logged(cmd, cwd=tmp, progress=lambda f, m: util.report(progress, None, m), timeout=900)
    path = find()
    if not path:
        raise UserError("The installer finished but Steward can't find the claude command. Open a new terminal and "
                        "run  claude --version  to see whether it worked.")
    _version_cache.pop(path, None)
    util.report(progress, 1.0, f"Claude Code {version(path)} is installed at {path}.")
    return path
