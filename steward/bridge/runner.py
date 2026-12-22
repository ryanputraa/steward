"""Runs the user's own Claude Code headless for one message, and reads its answer.

    r = Runner(inst)
    res = r.run(prompt, role="op", thread="public", asker="Alex", reply_to="@a", session=sid)
    res.text, res.session_id, res.kind (None, or an error kind), res.total_cost, res.data

The command is `claude -p --output-format json`, with the message on standard input (a long message would pass
Windows' command line limit), `--resume SESSION` to continue a conversation or `--session-id NEW` to start one,
the model and effort from the settings, Steward's system prompt appended from a file, and only the project's
and local settings (`--setting-sources project,local`) so the user's own hooks and always-on thinking don't slow
chat down. It runs in a work folder of its own (Steward/data/<server>/claude) holding the .claude/settings.json
written here; nothing in it is a CLAUDE.md.

Access per role (the lists are ROLE_TOOLS below):
    owner   the control panel and the terminal, the watchdog when bridge.watchdog_access is "owner", and ops
            when bridge.ops_full_access is on:
            --permission-mode acceptEdits with the shell, files, web and subagents allowed. The deny list still
            holds (rm -rf, disk crawls, Steward's secrets folder).
    op      --permission-mode dontAsk: anything not allowed is refused without asking. Allowed: every Steward
            tool (steward ..., in any of the forms Claude might type), reading the server folder, Steward's data
            and the decompiled sources, and editing files in the server folder except the ones that decide what
            runs when the server starts (LAUNCH_FILES). The web only with bridge.ops_web, never this computer. No other shell
            commands, nothing outside those folders. Server commands go through `steward rcon`, which logs them.
    guest   --permission-mode dontAsk with only the read-only Steward lookups (GUEST_SUBCOMMANDS). No server
            commands, no files, no web: a stranger's messages are an easy way to try prompt injection, so a guest
            conversation can't change or read anything beyond the pack's data. The world, players and live
            position tools are left out because they tell where other people's bases and items are.
Claude Code checks compound commands part by part, so `steward lookup x && rm ...` doesn't pass a prefix rule.
That is not relied on alone: each run gets a random token (STEWARD_RUN) naming a run file in Steward's secrets
folder, and every steward command takes its role, asker and conversation from that file, checked against the
claude process it was issued to (steward.runctx), then refuses what the role may not run. Setting STEWARD_ROLE,
dropping the token or inventing one only ever makes a command a guest's.
"""
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid

from steward import config
from steward.bridge import log
from steward import fsutil

# the ways Claude may type a Steward command (the work folder's bin/ puts a `steward` launcher on PATH)
FORMS = ("steward", "steward.cmd", "python -m steward", "python3 -m steward", "py -m steward")
GUEST_SUBCOMMANDS = ("lookup", "modinfo", "recipes", "loot", "quests", "source", "chatlog", "memory", "chat",
                     "knowledge status")
WEB = ["WebSearch", "WebFetch"]
OWNER_TOOLS = ["Bash", "Read", "Edit", "Write", "Glob", "Grep", "WebFetch", "WebSearch", "Agent", "TodoWrite"]
DENY = ["Bash(rm -rf:*)", "Bash(rm -fr:*)", "Bash(rm -r:*)", "Bash(rm -R:*)", "Bash(rmdir /s:*)", "Bash(rd /s:*)",
        "Bash(del /s:*)", "Bash(Remove-Item -Recurse:*)", "Bash(format:*)", "Bash(mkfs:*)", "Bash(dd:*)",
        "Bash(shutdown:*)", "Bash(reboot:*)", "Bash(sudo:*)",
        # crawling the server folder (the world, backups, decompiled code) took minutes and ran my
        # laptop out of memory; the Glob and Grep tools and steward source do the same jobs quickly
        "Bash(find:*)", "Bash(grep -r:*)", "Bash(grep -R:*)", "Bash(grep -ri:*)", "Bash(grep -ir:*)",
        "Bash(grep -rl:*)", "Bash(grep -ril:*)", "Bash(grep -rn:*)", "Bash(grep -rni:*)", "Bash(grep -Rn:*)",
        "Bash(grep -Ril:*)"]


def rule_path(p):
    """An absolute path as Claude Code's permission rules spell it: //home/x or //c/Users/x."""
    p = os.path.abspath(p).replace("\\", "/")
    m = re.match(r"^([A-Za-z]):/(.*)$", p)
    if m:
        p = f"/{m.group(1).lower()}/{m.group(2)}"
    return "/" + p.rstrip("/")


def steward_rules(subcommands=None):
    if subcommands is None:
        return [f"Bash({f}:*)" for f in FORMS]
    return [f"Bash({f} {s}:*)" for f in FORMS for s in subcommands]


def ops_web(settings=None):
    """Do ops' conversations get WebFetch and WebSearch? Off by default: with the server folder readable, a web
    request is a way to send what's in it anywhere, and text other players wrote can ask for one."""
    settings = settings or config.load()
    return bool((settings.get("bridge") or {}).get("ops_web"))


def role_tools(role, inst, settings=None):
    """The --allowedTools list for a role."""
    if role == "owner":
        return list(OWNER_TOOLS)
    if role == "guest":
        return steward_rules(GUEST_SUBCOMMANDS)
    out = steward_rules()
    for d in (inst.server_dir, inst.data_dir, inst.sources_dir):
        out.append(f"Read({rule_path(d)}/**)")
    out += [f"Edit({rule_path(inst.server_dir)}/**)", f"Write({rule_path(inst.server_dir)}/**)"]
    return out + (WEB if ops_web(settings) else [])


# files in the server folder only the owner may read or change: the RCON password (server.properties), who is
# an op or let in, and the /claude inbox (a request written there would pass as a player's)
OWNER_FILES = ("server.properties", "ops.json", "whitelist.json", "banned-players.json", "banned-ips.json",
               "steward/**")
# files in the server folder that decide what runs on the computer when the server starts: JVM argument files
# (-XX:OnOutOfMemoryError="any command", -javaagent), the loader's libraries, start scripts and native code. An op
# (or text that talks an op's conversation round) editing one of these would get the owner's computer.
LAUNCH_FILES = ("user_jvm_args.txt", "jvm_args.txt", "**/*args.txt", "libraries/**", "**/*.jar", "**/*.sh",
                "**/*.bat", "**/*.cmd", "**/*.ps1", "**/*.psm1", "**/*.vbs", "**/*.command", "**/*.exe",
                "**/*.dll", "**/*.so", "**/*.dylib", "**/*.jnilib", "**/*.py", "**/*.pyw", "**/*.lnk",
                "**/*.desktop", "**/*.plist", "**/*.service")
# addresses on this computer: the control panel trusts requests from it without a password
LOCAL_HOSTS = ("localhost", "127.0.0.1", "0.0.0.0", "[::1]", "::1", "host.docker.internal")
# Steward's data an op's conversation has no business reading: other conversations (the owner's panel chat,
# players' private chats and notes) and the private replies
PRIVATE_DATA = ("claude/**", "memory/**", "chat_sent.jsonl")
# shell commands that read files, refused for guests on top of everything not on their list
READERS = ("cat", "head", "tail", "less", "more", "type", "ls", "dir", "Get-Content", "gc", "strings", "od",
           "xxd", "env", "printenv", "set", "export")


def role_settings(role, inst):
    """Settings passed with --settings for one role: extra folders, and what is refused."""
    secret = rule_path(config.secrets_dir())
    deny = [f"Read({secret}/**)", f"Edit({secret}/**)", f"Write({secret}/**)", "Read(~/.ssh/**)"]
    dirs = [inst.server_dir, inst.data_dir, inst.sources_dir]
    if role == "guest":
        deny += [f"Read({rule_path(d)}/**)" for d in dirs + [config.home()]]
        deny += ["Read", "Glob", "Grep", "Edit", "Write", "NotebookEdit", "WebFetch", "WebSearch", "Agent"]
        deny += [f"Bash({c}:*)" for c in READERS]
        return {"permissions": {"deny": deny}}
    if role == "op":
        srv, data = rule_path(inst.server_dir), rule_path(inst.data_dir)
        for f in OWNER_FILES:
            deny += [f"Read({srv}/{f})", f"Edit({srv}/{f})", f"Write({srv}/{f})"]
        for f in LAUNCH_FILES:
            deny += [f"Edit({srv}/{f})", f"Write({srv}/{f})", f"NotebookEdit({srv}/{f})"]
        deny += [f"WebFetch(domain:{h})" for h in LOCAL_HOSTS]
        for f in PRIVATE_DATA:
            deny += [f"Read({data}/{f})", f"Edit({data}/{f})", f"Write({data}/{f})"]
    return {"permissions": {"deny": deny, "additionalDirectories": dirs}}


# ---------- errors ----------
ERROR_KINDS = [
    ("refused", ("safeguard", "usage policy", "acceptable use", "/legal/aup", "refus", "flagged")),
    ("login", ("not logged in", "please run /login", "authentication", "invalid api key", "oauth", " 401",
               "invalid x-api-key", "credit balance is too low")),
    ("limit", ("usage limit", "rate limit", "rate_limit", "limit reached", "quota", " 429")),
    ("busy", ("overloaded", " 529", " 500", " 502", " 503", "econnreset", "etimedout", "fetch failed", "network",
              "socket hang up", "connection error", "internal server error")),
]
ERROR_REPLIES = {
    "refused": "{name}, that one didn't pass the AI's safety filter, so I can't answer it. I've started a fresh "
               "conversation so it doesn't get in the way of anything else.",
    "limit": "{name}, I've hit the Claude usage limit, so I can't answer until it resets. ({detail})",
    "busy": "{name}, Claude's servers are overloaded or unreachable right now; I tried twice. Ask again in a "
            "minute. ({detail})",
    "login": "{name}, Claude Code isn't logged in on {owner}'s computer, so I can't answer until that's sorted. "
             "({detail})",
    "missing": "{name}, Claude Code isn't installed on {owner}'s computer, so I can't answer yet.",
    "timeout": "{name}, that ran past my {minutes} minute limit, so I stopped it. Try asking for a smaller piece "
               "of it.",
    "broken": "{name}, something broke on my side and I couldn't answer: {detail}. Try again, and if it keeps "
              "happening {owner} can check Steward's bridge log.",
}
ERROR_FOR_PANEL = {
    "refused": "Refused: the model's safety filter blocked this request, so a fresh session was started.",
    "limit": "Hit the Claude usage limit; it resets after a while.",
    "busy": "The Claude service was overloaded or unreachable, even after a retry.",
    "login": "Claude Code isn't logged in (or the API key was refused). Log in again from Setup.",
    "missing": "Claude Code isn't installed, or Steward can't find it. Install it from Setup.",
    "timeout": "Took longer than the time limit, so it was stopped.",
    "broken": "Something unexpected broke; details are in Steward's bridge log.",
}


def short_error(text):
    """The gist of an error, short enough for chat: its message, without links, JSON or boilerplate."""
    line = next((l.strip() for l in (text or "").splitlines() if l.strip()), "")
    line = line.replace("API Error:", "").strip()
    m = re.search(r'"message"\s*:\s*"([^"]+)"', line)
    status = re.match(r"(\d{3})(?!\d)", line)
    if m:
        line = (status.group(1) + " " if status else "") + m.group(1)
    reset = re.search(r"\|(\d{10})", line)
    if reset:
        line = line[:reset.start()] + time.strftime(", resets at %H:%M", time.localtime(int(reset.group(1))))
    line = re.split(r"\.\s", line)[0]
    line = re.sub(r"\(?https?://\S+\)?", "", line)
    line = line.replace("\u00b7", "-").replace("\ufffd", "-")
    line = re.sub(r"\s+", " ", line).strip(" .:()")
    from steward.bridge import redact
    line = redact(line)
    return line[:140] + ("..." if len(line) > 140 else "")


def classify(text):
    low = " " + (text or "").lower()
    for kind, words in ERROR_KINDS:
        if any(w in low for w in words):
            return kind
    return "broken"


def error_reply(kind, name="there", detail="", owner="the owner", minutes=30):
    t = ERROR_REPLIES.get(kind, ERROR_REPLIES["broken"])
    if not detail:
        t = t.replace(" ({detail})", "").replace(": {detail}", "")
    return t.format(name=name or "there", detail=detail, owner=owner, minutes=minutes)


# ---------- finding Claude Code ----------
def find_claude(settings=None):
    """The claude command: the setting, then PATH, then the usual install places. None when not found."""
    s = (settings or config.load()).get("claude") or {}
    if s.get("command"):
        c = os.path.expanduser(s["command"])
        return c if os.path.exists(c) or shutil.which(c) else None
    found = shutil.which("claude")
    if found:
        return found
    home = os.path.expanduser("~")
    places = [os.path.join(home, ".local", "bin", "claude"), os.path.join(home, ".claude", "local", "claude"),
              "/usr/local/bin/claude", "/opt/homebrew/bin/claude"]
    if config.is_windows():
        appdata = os.environ.get("APPDATA") or os.path.join(home, "AppData", "Roaming")
        places = [os.path.join(home, ".local", "bin", "claude.exe"), os.path.join(appdata, "npm", "claude.cmd"),
                  os.path.join(home, ".claude", "local", "claude.exe")] + places
    return next((p for p in places if os.path.exists(p)), None)


def launch_argv(cmd, win=None):
    """The words that start Claude Code. On Windows an npm install leaves claude.cmd, a batch file: run through
    cmd.exe, every argument is parsed again by cmd (%, ^, & and parentheses in paths and permission rules), and
    cmd caps a command line at 8191 characters. So the shim is looked into and its target run directly: node with
    the package's cli.js, or the .exe it points at. A shim that can't be read is run as it is."""
    win = config.is_windows() if win is None else win
    if not (win and cmd and cmd.lower().endswith((".cmd", ".bat"))):
        return [cmd]
    try:
        with open(cmd, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return [cmd]
    here = os.path.dirname(os.path.abspath(cmd))
    for m in re.finditer(r'"%(?:~?dp0)%?\\?([^"%]+?\.(?:js|cjs|mjs|exe))"', text, re.I):
        target = os.path.join(here, m.group(1).replace("/", os.sep).replace("\\", os.sep))
        if os.path.basename(target).lower() == "node.exe" or not os.path.isfile(target):
            continue
        if target.lower().endswith(".exe"):
            return [target]
        node = os.path.join(here, "node.exe")
        node = node if os.path.isfile(node) else shutil.which("node")
        if node:
            return [node, target]
    return [cmd]


_features = {}
_features_lock = threading.Lock()


def features(cmd):
    """Which optional flags this Claude Code understands, from `claude --help` (run once per install)."""
    try:
        key = (cmd, os.path.getmtime(cmd) if os.path.exists(cmd) else 0)
    except OSError:
        key = (cmd, 0)
    with _features_lock:
        if key in _features:
            return _features[key]
        try:
            out = subprocess.run(launch_argv(cmd) + ["--help"], capture_output=True, text=True, timeout=30, encoding="utf-8",
                                 errors="replace", creationflags=_NO_WINDOW).stdout or ""
        except (OSError, subprocess.SubprocessError):
            out = ""
        found = {f for f in ("--effort", "--system-prompt-snapshot", "--setting-sources", "--fork-session",
                             "--append-system-prompt-file", "--settings", "--max-turns", "--max-budget-usd")
                 if f in out}
        _features[key] = found
        return found


_NO_WINDOW = 0x08000000 if sys.platform.startswith("win") else 0


# ---------- the work folder ----------
def work_dir(inst):
    """Steward/data/<server>/claude, with the project settings and a `steward` launcher on PATH."""
    d = inst.data("claude")
    os.makedirs(os.path.join(d, ".claude"), exist_ok=True)
    os.makedirs(os.path.join(d, "roles"), exist_ok=True)
    os.makedirs(os.path.join(d, "bin"), exist_ok=True)
    project = {"permissions": {"deny": DENY + [f"Read({rule_path(config.secrets_dir())}/**)",
                                               f"Edit({rule_path(config.secrets_dir())}/**)"]},
               "includeCoAuthoredBy": False}
    _write_if_changed(os.path.join(d, ".claude", "settings.json"), json.dumps(project, indent=2))
    for role in ("owner", "op", "guest"):
        _write_if_changed(os.path.join(d, "roles", role + ".json"), json.dumps(role_settings(role, inst), indent=2))
    write_launchers(os.path.join(d, "bin"))
    return d


def console_python(exe=None):
    """The python that runs steward commands for Claude: python.exe even when Steward itself runs under pythonw.exe
    (started at login, no console), whose output would go nowhere and leave Claude with empty answers."""
    exe = exe or sys.executable
    base = os.path.basename(exe)
    if base.lower().startswith("pythonw"):
        cand = os.path.join(os.path.dirname(exe), "python" + base[len("pythonw"):])
        if os.path.exists(cand):
            return cand
    return exe


def cmd_quote_path(p, env=None):
    """A path written into a .cmd file. cmd.exe reads batch files in the console's OEM code page, so a path with
    letters outside ASCII (C:\\Users\\José) is written with an environment variable standing for the part that
    holds them (%USERPROFILE%, %LOCALAPPDATA%, ...) when one does; % in the path is doubled."""
    env = os.environ if env is None else env
    if not p.isascii():
        for var in ("STEWARD_HOME", "LOCALAPPDATA", "APPDATA", "USERPROFILE"):
            v = env.get(var) or ""
            if v and p.lower().startswith(v.lower().rstrip("\\") + "\\") and p[len(v.rstrip("\\")):].isascii():
                return "%" + var + "%" + p[len(v.rstrip("\\")):].replace("%", "%%")
    return p.replace("%", "%%")


def _oem_encoding():
    """The code page cmd.exe reads batch files in (the console's OEM code page), as a Python codec name."""
    try:
        import ctypes
        return f"cp{ctypes.windll.kernel32.GetOEMCP()}"
    except Exception:
        return "utf-8"


def write_launchers(bin_dir, py=None, win=None):
    """bin/steward (and bin/steward.cmd on Windows): `steward ...` runs `python -P -m steward ...`.
    -P: never import from the current folder, so a steward/ package written into the server folder can't stand in
    for the real one after a cd.
    On Windows Claude Code's Bash tool is Git Bash, which runs a .cmd file only when it is typed with its
    extension; the extensionless sh script is what `steward` finds there (cmd.exe and PowerShell find the .cmd,
    the same pair npm installs)."""
    win = config.is_windows() if win is None else win
    py = console_python(py)
    os.makedirs(bin_dir, exist_ok=True)
    p = os.path.join(bin_dir, "steward")
    if win:
        line = f'@"{cmd_quote_path(py)}" -P -m steward %*\r\n'
        _write_if_changed(os.path.join(bin_dir, "steward.cmd"), line,
                          encoding="ascii" if line.isascii() else _oem_encoding())
        sh_py = py.replace("\\", "/")
    else:
        sh_py = py
    sh_py = sh_py.replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$").replace("`", "\\`")
    _write_if_changed(p, f'#!/bin/sh\nexec "{sh_py}" -P -m steward "$@"\n', newline="\n")
    try:
        os.chmod(p, 0o755)
    except OSError:
        pass


def _write_if_changed(path, text, encoding="utf-8", newline=None):
    try:
        with open(path, encoding=encoding, errors="replace", newline="") as f:
            if f.read() == text:
                return
    except OSError:
        pass
    tmp = path + ".tmp"
    with open(tmp, "w", encoding=encoding, errors="replace", newline=newline if newline is not None else "") as f:
        f.write(text)
    fsutil.replace(tmp, path)


def api_key():
    """The stored API key, or "" (secrets/api_key)."""
    try:
        with open(os.path.join(config.secrets_dir(), "api_key"), encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def build_env(inst, settings, thread, asker, reply_to, role, token=None):
    s = settings.get("claude") or {}
    env = {k: v for k, v in os.environ.items()
           if k not in ("ANTHROPIC_API_KEY", "CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_TAB", "STEWARD_RUN")
           and not k.startswith("STEWARD_")}
    if s.get("auth") == "api_key":
        key = api_key()
        if key:
            env["ANTHROPIC_API_KEY"] = key
            if s.get("cache_ttl") == "1h":
                # with an API key Claude Code drops to the 5 minute prompt cache; chat often goes quiet longer
                env["CLAUDE_CODE_PROMPT_CACHE_TTL"] = "1h"
    bin_dir = os.path.join(inst.data("claude"), "bin")
    env["PATH"] = os.pathsep.join([bin_dir, os.path.dirname(sys.executable), env.get("PATH", "")])
    src = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    if "site-packages" not in src and "dist-packages" not in src:
        # running from a source checkout: let `python -m steward` find the package
        env["PYTHONPATH"] = os.pathsep.join(p for p in (src, env.get("PYTHONPATH", "")) if p)
    # STEWARD_RUN is what steward commands go by (steward.runctx): the run file it names holds the role, asker,
    # thread and reply target. The other STEWARD_ values are informational; a command never trusts them in a run.
    env.update(STEWARD_HOME=config.home(), STEWARD_SERVER=inst.name, STEWARD_THREAD=thread or "",
               STEWARD_ASKER=asker or "", STEWARD_REPLY_TO=reply_to or "#none", STEWARD_ROLE=role,
               STEWARD_RUN=token or "", PYTHONIOENCODING="utf-8", PYTHONSAFEPATH="1",
               # a command past Claude Code's 2 minute default gets moved to the background, and when it ends its
               # notice arrives as a new turn whose reply replaces the real answer. Let commands finish instead.
               BASH_DEFAULT_TIMEOUT_MS="600000", BASH_MAX_TIMEOUT_MS="600000")
    return env


def run_limits(role, settings, feats):
    """--max-turns and --max-budget-usd for a player's run (bridge.guest_max_turns, op_usd_per_run, ...), for the
    Claude Code versions that have them. The owner's runs aren't capped. A value of 0 leaves that cap off."""
    if role not in ("op", "guest"):
        return []
    b = settings.get("bridge") or {}
    out = []
    try:
        turns = int(b.get(f"{role}_max_turns", 12 if role == "guest" else 40) or 0)
    except (TypeError, ValueError):
        turns = 0
    if turns > 0 and "--max-turns" in feats:
        out += ["--max-turns", str(turns)]
    try:
        usd = float(b.get(f"{role}_usd_per_run", 0.25 if role == "guest" else 1.0) or 0)
    except (TypeError, ValueError):
        usd = 0.0
    if usd > 0 and "--max-budget-usd" in feats:
        out += ["--max-budget-usd", f"{usd:g}"]
    return out


class Result:
    def __init__(self, text="", data=None, kind=None, detail="", session_id=None, fresh=False):
        self.text, self.data, self.kind, self.detail = text, data or {}, kind, detail
        self.session_id, self.fresh = session_id, fresh

    @property
    def total_cost(self):
        try:
            return float(self.data.get("total_cost_usd") or 0)
        except (TypeError, ValueError):
            return 0.0

    @property
    def usage(self):
        return self.data.get("usage") or {}

    @property
    def num_turns(self):
        return self.data.get("num_turns")

    def __repr__(self):
        return f"Result(kind={self.kind!r}, text={self.text[:60]!r}, session={self.session_id})"


def kill_tree(proc):
    try:
        import psutil
        for p in psutil.Process(proc.pid).children(recursive=True):
            try:
                p.kill()
            except psutil.Error:
                pass
    except Exception:
        pass
    if not sys.platform.startswith("win"):
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (OSError, AttributeError):
            pass
    try:
        proc.kill()
    except OSError:
        pass


def parse_output(out):
    """The result object from Claude Code's JSON output, or None."""
    out = (out or "").strip()
    if not out:
        return None
    try:
        data = json.loads(out)
    except ValueError:
        # some versions print other lines first; the result is the last JSON object
        data = None
        for line in reversed(out.splitlines()):
            try:
                data = json.loads(line)
                break
            except ValueError:
                continue
    if isinstance(data, list):
        data = next((d for d in reversed(data) if isinstance(d, dict) and d.get("type") == "result"), None)
    return data if isinstance(data, dict) else None


class Runner:
    """Runs Claude Code; at most claude.max_parallel at once (a semaphore shared by every conversation)."""

    def __init__(self, inst=None):
        self.inst = inst or config.instance()
        n = int((self.inst.settings.get("claude") or {}).get("max_parallel") or 3)
        self.slots = threading.BoundedSemaphore(max(1, n))

    def command(self, settings, role, session=None, fresh_id=None, fork=False, system_file=None):
        s = settings.get("claude") or {}
        cmd = find_claude(settings)
        if not cmd:
            return None
        feats = features(cmd)
        argv = launch_argv(cmd) + ["-p", "--output-format", "json"]
        if s.get("model"):
            argv += ["--model", str(s["model"])]
        if s.get("effort") and "--effort" in feats:
            argv += ["--effort", str(s["effort"])]
        if system_file:
            argv += ["--append-system-prompt-file", system_file]
        argv += ["--setting-sources", "project,local"]
        if "--system-prompt-snapshot" in feats:
            argv += ["--system-prompt-snapshot", "off"]     # persona and guard changes apply at once
        work = work_dir(self.inst)
        argv += ["--settings", os.path.join(work, "roles", role + ".json")]
        if session:
            argv += ["--resume", session] + (["--fork-session"] if fork else [])
        else:
            argv += ["--session-id", fresh_id or str(uuid.uuid4())]
        argv += ["--permission-mode", "acceptEdits" if role == "owner" else "dontAsk"]
        argv += run_limits(role, settings, feats)
        argv += ["--disallowedTools"] + DENY
        argv += ["--allowedTools"] + role_tools(role, self.inst, settings)
        return argv

    def _once(self, argv, prompt, env, timeout, on_proc):
        work = work_dir(self.inst)
        kw = {}
        if sys.platform.startswith("win"):
            kw["creationflags"] = _NO_WINDOW
        else:
            kw["start_new_session"] = True
        try:
            proc = subprocess.Popen(argv, cwd=work, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", **kw)
        except OSError as e:
            return None, f"could not start Claude Code: {e}", False
        if on_proc:
            on_proc(proc)
        try:
            out, err = proc.communicate(prompt, timeout=timeout)
            return out, err, False
        except subprocess.TimeoutExpired:
            kill_tree(proc)
            try:
                out, err = proc.communicate(timeout=10)
            except (subprocess.TimeoutExpired, ValueError, OSError):
                out, err = "", ""
            return out, err, True
        finally:
            if on_proc:
                on_proc(None)

    def run(self, prompt, role="guest", thread="", asker="", reply_to="#none", session=None, fork=False,
            full_prompt=None, on_proc=None, cancelled=None, settings=None, system_file=None):
        """One exchange. A session that can't be resumed is replaced by a new one, with full_prompt() as the
        message (the short prompt for a resumed session leans on what that session already holds)."""
        settings = settings or config.load()
        s = settings.get("claude") or {}
        timeout = max(1.0, float(s.get("timeout_min") or 30) * 60)
        if role not in ("owner", "op", "guest"):
            role = "guest"
        from steward import runctx
        token = runctx.issue(role, thread, asker, reply_to, ttl=2 * timeout + 300)
        try:
            return self._run(prompt, role, thread, asker, reply_to, session, fork, full_prompt, on_proc, cancelled,
                             settings, system_file, timeout, token)
        finally:
            runctx.revoke(token)

    def _run(self, prompt, role, thread, asker, reply_to, session, fork, full_prompt, on_proc, cancelled, settings,
             system_file, timeout, token):
        from steward import runctx
        env = build_env(self.inst, settings, thread, asker, reply_to, role, token)

        def bound(proc):
            if proc is not None:
                runctx.bind(token, proc.pid)          # before the prompt goes in, so before any tool runs
            if on_proc:
                on_proc(proc)
        if system_file is None:
            from steward.bridge import prompts
            system_file = prompts.system_file(self.inst, settings)
        new_id = str(uuid.uuid4())
        argv = self.command(settings, role, session, new_id, fork, system_file)
        if argv is None:
            return Result(kind="missing", detail="Claude Code wasn't found")
        with self.slots:
            out, err, timed_out = self._once(argv, prompt, env, timeout, bound)
            fresh = not session
            if session and not timed_out and not (cancelled and cancelled()) and parse_output(out) is None:
                log(f"resume failed [{thread}]: {(err or '').strip()[:300]}; starting a new session")
                if full_prompt:
                    prompt = full_prompt()
                argv = self.command(settings, role, None, new_id, False, system_file)
                out, err, timed_out = self._once(argv, prompt, env, timeout, bound)
                fresh = True
        if timed_out:
            return Result(kind="timeout", session_id=None if fresh else session, fresh=fresh)
        data = parse_output(out)
        if data is None:
            blob = f"{err or ''} {out or ''}"
            kind = classify(blob)
            log(f"unreadable output [{thread}] ({kind}): {(out or '')[:300]} {(err or '')[:300]}")
            return Result(kind=kind, detail=short_error(blob) or "no readable answer came back", fresh=fresh)
        sid = data.get("session_id") or (new_id if fresh else session)
        text = str(data.get("result") or "").strip()
        if data.get("is_error") or data.get("stop_reason") == "refusal" or data.get("subtype", "success") not in \
                ("success", None) and not text:
            kind = "refused" if data.get("stop_reason") == "refusal" else \
                classify(f"{text} {data.get('api_error_status') or ''} {data.get('subtype') or ''} {err or ''}")
            log(f"error result [{thread}] ({kind}): {text[:300]}")
            return Result(text, data, kind, short_error(text or str(data.get("subtype") or "")), sid, fresh)
        return Result(text, data, None, "", sid, fresh)


def session_tokens(sid, inst, data=None):
    """How many tokens the session's last model call carried: what the next one starts from. Read from the
    session's transcript, which Claude Code keeps under ~/.claude/projects (or CLAUDE_CONFIG_DIR); failing
    that, an estimate from the last run's usage."""
    base = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(os.path.expanduser("~"), ".claude")
    folder = os.path.join(base, "projects", re.sub(r"[^A-Za-z0-9]", "-", os.path.abspath(inst.data("claude"))))
    try:
        with open(os.path.join(folder, sid + ".jsonl"), "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - 400_000))
            tail = f.read().decode("utf-8", errors="replace").splitlines()
        for line in reversed(tail):
            if '"usage"' not in line:
                continue
            try:
                u = json.loads(line).get("message", {}).get("usage") or {}
            except (ValueError, AttributeError):
                continue
            if u:
                return u.get("input_tokens", 0) + u.get("cache_creation_input_tokens", 0) + \
                    u.get("cache_read_input_tokens", 0)
    except OSError:
        pass
    if data:
        u = data.get("usage") or {}
        total = u.get("input_tokens", 0) + u.get("cache_creation_input_tokens", 0) + u.get("cache_read_input_tokens", 0)
        return int(total / max(1, int(data.get("num_turns") or 1)))
    return 0
