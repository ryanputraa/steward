"""A stand-in for the claude CLI. The tests copy it into a temp folder (with this Python as its interpreter) and
point claude.command at it.

Every call (except --help) is appended to $FAKE_CLAUDE_DIR/calls.jsonl: argv, the prompt from standard input,
the working folder and the environment variables the bridge sets. What it does is read from
$FAKE_CLAUDE_DIR/script.json: a list of steps, the Nth call taking the Nth step (the last one repeats):
    {"result": "text", "cost": 0.01, "mode": "ok" | "login" | "error_result" | "garbage" | "hang" | "no_session",
     "post": "text to send with `steward chat` first", "write": {"/abs/path": "content"},
     "run": ["shell command", ...]}     (each one's output goes to $FAKE_CLAUDE_DIR/run_out.jsonl)
"""
import json
import os
import shlex
import shutil
import subprocess
import sys
import time
import uuid

HELP = """Usage: claude [options] [command] [prompt]
  --effort <level>                      Effort level
  --system-prompt-snapshot <on|off>     Record the system prompt
  --setting-sources <sources>           Setting sources
  --fork-session                        Fork
  --settings <file-or-json>             Settings
  --max-turns <n>                       Maximum agentic turns
  --max-budget-usd <amount>             Maximum dollar amount to spend on API calls
"""
KEEP = ("STEWARD_HOME", "STEWARD_THREAD", "STEWARD_ASKER", "STEWARD_REPLY_TO", "STEWARD_ROLE", "STEWARD_SERVER",
        "ANTHROPIC_API_KEY", "CLAUDE_CODE_PROMPT_CACHE_TTL", "BASH_DEFAULT_TIMEOUT_MS", "PATH")


def bash():
    """The shell Claude Code's Bash tool uses: sh here, Git Bash on Windows (never WSL's bash.exe)."""
    if os.name != "nt":
        return None
    git = shutil.which("git")
    roots = [os.path.dirname(os.path.dirname(git))] if git else []      # ...\Git\cmd\git.exe
    roots += [os.path.join(os.environ.get(k) or "", "Git") for k in ("ProgramFiles", "ProgramW6432")]
    for r in roots:
        for sub in (("bin", "bash.exe"), ("usr", "bin", "bash.exe")):
            c = os.path.join(r, *sub)
            if os.path.isfile(c):
                return c
    raise SystemExit("fake claude: Git Bash not found")


def shell(command):
    sh = bash()
    argv = [sh, "-c", command] if sh else command
    return subprocess.run(argv, shell=sh is None, env=os.environ, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=60)


def arg(argv, name):
    return argv[argv.index(name) + 1] if name in argv and argv.index(name) + 1 < len(argv) else None


def main():
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")         # Claude Code speaks UTF-8 on every system
    argv = sys.argv[1:]
    if argv == ["--help"]:
        print(HELP)
        return 0
    d = os.environ["FAKE_CLAUDE_DIR"]
    prompt = sys.stdin.read()
    calls = os.path.join(d, "calls.jsonl")
    try:
        with open(calls, encoding="utf-8") as f:
            n = sum(1 for _ in f)
    except OSError:
        n = 0
    with open(calls, "a", encoding="utf-8") as f:
        f.write(json.dumps({"argv": argv, "prompt": prompt, "cwd": os.getcwd(),
                            "env": {k: os.environ.get(k) for k in KEEP}}) + "\n")
    try:
        with open(os.path.join(d, "script.json"), encoding="utf-8") as f:
            steps = json.load(f)
    except (OSError, ValueError):
        steps = []
    step = (steps[min(n, len(steps) - 1)] if steps else {}) or {}
    mode = step.get("mode", "ok")
    resume = arg(argv, "--resume")
    sid = arg(argv, "--session-id") or resume
    if resume and "--fork-session" in argv:
        sid = str(uuid.uuid4())
    if mode == "no_session" and resume:
        print(f"No conversation found with session ID: {resume}", file=sys.stderr)
        return 1
    if mode == "login":
        print("Invalid API key \u00b7 Please run /login", file=sys.stderr)
        return 1
    if mode == "garbage":
        print("not json at all")
        return 1
    if mode == "hang":
        time.sleep(60)
        return 0
    for path, content in (step.get("write") or {}).items():
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
    if step.get("post"):
        shell(shlex.join(["steward", "chat", step["post"]]))
    for command in step.get("run") or []:         # shell commands, as Claude's Bash tool would run them
        r = shell(command)
        with open(os.path.join(d, "run_out.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps({"command": command, "code": r.returncode, "out": r.stdout + r.stderr}) + "\n")
    out = {"type": "result", "subtype": "success", "is_error": False, "result": step.get("result", "ok answer"),
           "session_id": sid, "total_cost_usd": step.get("cost", 0.01), "num_turns": step.get("turns", 2),
           "duration_ms": 1200, "usage": {"input_tokens": 10, "cache_creation_input_tokens": 1000,
                                          "cache_read_input_tokens": 5000, "output_tokens": 50},
           "modelUsage": {"claude-sonnet-x": {}}}
    if mode == "error_result":
        out.update(is_error=True, result="API Error: 429 rate_limit_error: usage limit reached")
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
