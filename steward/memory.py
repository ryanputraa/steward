"""Claude's notes: what's worth remembering beyond one conversation, since conversations get reset.

    steward memory show                    this conversation's notes and the server notes, numbered
    steward memory add "text"              a note for this conversation
    steward memory add --server "text"     a fact every conversation should know (not from a private chat)
    steward memory remove N                remove note N (numbers from show)
    steward memory edit N "text"           replace note N

Each conversation has its own notes: public chat, the private chat with each player who uses /claude, the
control panel and the watchdog. Which one this is comes from STEWARD_THREAD, set by the bridge. The bridge puts
the server notes and this conversation's notes in front of every message, so whatever is saved here is
remembered from then on. Each file is kept under MAX_CHARS as handed to Claude: the oldest notes drop off first.
"""
import os
import re
import sys
import threading
import time

from steward import config
from steward import fsutil

SERVER = "server"
MAX_CHARS = 3000
_lock = threading.Lock()


def folder(inst=None):
    return (inst or config.instance()).data("memory")


def path(key, inst=None):
    return os.path.join(folder(inst), re.sub(r"[^A-Za-z0-9_-]", "_", key or "none") + ".md")


def read(key, inst=None):
    try:
        with open(path(key, inst), encoding="utf-8") as f:
            return [l.rstrip("\n") for l in f if l.strip()]
    except OSError:
        return []


def write(key, lines, inst=None):
    p = path(key, inst)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + ("\n" if lines else ""))
    fsutil.replace(tmp, p)


def trimmed(lines):
    """The newest notes that fit in MAX_CHARS."""
    lines = list(lines)
    while lines and len("\n".join(lines)) > MAX_CHARS:
        lines = lines[1:]
    return lines


def add(key, text, inst=None):
    text = re.sub(r"\s+", " ", str(text)).strip()
    if not text:
        return False
    with _lock:
        write(key, trimmed(read(key, inst) + [f"- {time.strftime('%Y-%m-%d')}: {text}"]), inst)
    return True


def clear(key, inst=None):
    with _lock:
        write(key, [], inst)


def for_prompt(key, inst=None):
    """The notes the bridge hands Claude for one conversation: the server's and this conversation's own."""
    out = []
    pairs = [(SERVER, "Server notes (every conversation sees these)")]
    if key and key != SERVER:
        pairs.append((key, "Your notes for this conversation"))
    for k, title in pairs:
        text = "\n".join(trimmed(read(k, inst)))
        if text:
            out.append(f"{title}:\n{text}")
    return "\n\n".join(out)


def private(key):
    return (key or "").startswith("player-")


def main(a):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    from steward import runctx
    ctx = runctx.current()
    key = ctx.thread
    guest = ctx.role == "guest"
    if not key:
        print("No conversation: this is meant to run inside a conversation the bridge started.")
        return 1
    a = list(a)
    cmd = a[0] if a else ""
    if guest and cmd in ("add", "remove", "edit") and not private(key):
        # a guest's note would be read in every later public conversation, ops' included
        print("Guests can't change the notes here. In a private chat (/claude) I can keep notes for you.")
        return 1
    if cmd == "add" and len(a) > 1:
        target = key
        if a[1] == "--server":
            a = a[1:]
            if private(key) or guest:
                print("Not from a private chat or a guest: server notes are seen by every conversation. "
                      "Saved it to this conversation instead.")
            else:
                target = SERVER
        if not add(target, " ".join(a[1:]), None):
            print(__doc__)
            return 1
        print(f"Saved to {'the server notes' if target == SERVER else 'this conversation'}.")
        return 0
    if cmd in ("show", "list", ""):
        n = 0
        for k, title in ((SERVER, "Server notes"), (key, "This conversation")):
            print(f"{title}:")
            lines = read(k)
            if not lines:
                print("  (none)")
            for line in lines:
                n += 1
                print(f"  {n}. {line}")
        return 0
    if cmd in ("remove", "edit") and len(a) > 1 and a[1].isdigit():
        n = int(a[1])
        with _lock:
            srv, mine = read(SERVER), read(key)
            if 1 <= n <= len(srv):
                if private(key) or guest:
                    print("Server notes can't be changed from a private chat or by a guest.")
                    return 1
                target, lines, i = SERVER, srv, n - 1
            elif len(srv) < n <= len(srv) + len(mine):
                target, lines, i = key, mine, n - len(srv) - 1
            else:
                print("No note with that number; see steward memory show.")
                return 1
            if cmd == "remove":
                del lines[i]
            else:
                text = re.sub(r"\s+", " ", " ".join(a[2:])).strip()
                if not text:
                    print(__doc__)
                    return 1
                lines[i] = f"- {time.strftime('%Y-%m-%d')}: {text}"
            write(target, lines)
        print("Removed." if cmd == "remove" else "Changed.")
        return 0
    print(__doc__)
    return 2
