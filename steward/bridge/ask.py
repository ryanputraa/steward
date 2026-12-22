"""Ask Claude from the terminal: one exchange, printed here. Nothing is posted to the game chat.

    steward ask "question"                          as the owner, in the control panel's conversation
    steward ask "question" --as op --player Alex    as an op called Alex (a separate test conversation)
    steward ask "question" --as guest [--player N]  as a guest: the read-only tools and the hard cheat guard

For trying out the character, the cheat guard and the guest limits without anyone in the game seeing it. The
run is a real one: it costs the same as an answer in the game, the change journal notes what it changed, and the
access is the role's (an op test can run server commands).
"""
import json
import sys
import time

from steward import config


def main(args):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    role, player, words = "owner", None, []
    i = 0
    args = list(args)
    while i < len(args):
        a = args[i]
        if a == "--as" and i + 1 < len(args):
            role = args[i + 1].lower()
            i += 2
        elif a == "--player" and i + 1 < len(args):
            player = args[i + 1]
            i += 2
        else:
            words.append(a)
            i += 1
    text = " ".join(words).strip()
    if not text or role not in ("owner", "op", "guest"):
        print(__doc__)
        return 2
    from steward.bridge.runner import find_claude
    if not find_claude():
        print("Claude Code wasn't found. Install it (steward setup), or set claude.command in steward.json.")
        return 1
    from steward.bridge.service import Bridge
    b = Bridge(config.instance())
    b.indicator_on = False
    t0 = time.time()
    answer = b.ask_once(text, role=role, player=player)
    if answer:
        print(answer)
        return 0
    err = _error_since(b, t0) if role == "owner" and not player else ""
    if err:
        print("Claude didn't answer: " + err)
        return 1
    print("Claude had nothing to say to that (it answered [silent]).")
    return 0


def _error_since(bridge, t0):
    """The panel conversation's newest error written since t0, or ""."""
    try:
        with open(bridge.panel_file(), encoding="utf-8") as f:
            lines = f.read().splitlines()[-20:]
    except OSError:
        return ""
    for line in reversed(lines):
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("role") == "error" and float(e.get("ts") or 0) >= t0 - 1:
            return str(e.get("text") or "")
    return ""
