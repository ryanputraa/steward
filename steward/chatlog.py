"""Everything said in the game chat: players' messages, joins and leaves (from the server logs, the packed older
ones included), and what Claude and the server sent (Steward's chat_sent.jsonl, private replies marked).

    steward chatlog [N] [--player NAME] [--days D]               the last N lines (default 40, last 3 days)
    steward chatlog search REGEX [--player NAME] [--days D] [--n N]
                                                                  matching lines, oldest first (default 14 days)

REGEX is case-insensitive. --player keeps lines said by that player or sent to them. Private replies to
other players are left out unless the conversation is the owner's. Much faster than searching the server
folder.

In code (the bridge uses these to read chat from the log as it's written):
    chatlog.parse_line(raw)      (clock, thread, level, logger, message) for a log line, or None
    chatlog.parse_chat(message, known_names)   (name, text) for a chat message, or None
"""
import gzip
import json
import os
import re
import sys
import time

from steward import config, fsutil

# NeoForge/Forge:  [06Dec2026 13:46:52.564] [Server thread/INFO] [net.minecraft.server.MinecraftServer/]: msg
# vanilla, Fabric, Paper:  [13:46:52] [Server thread/INFO]: msg
LINE_RE = re.compile(r"^\[([^\]]*?)(\d\d:\d\d:\d\d)(?:\.\d+)?\] \[([^\]]*)/(\w+)\](?: \[([^\]]*)\])?: ?(.*)$")
NAME = r"[A-Za-z0-9_]{2,16}"
TAGS = r"(?:\[[^\]\n]{1,24}\]\s*)*"            # [Not Secure], [Admin], [Team] ... before the name
ANGLE = re.compile(rf"^{TAGS}<(?:[^>\s]*\s)?({NAME})> (.*)$")          # <Name> text, <[Rank] Name> text
COLON = re.compile(rf"^{TAGS}({NAME})\s*(?::|\u00bb|>>|->)\s+(.*)$")     # Name: text, Name » text
JOIN = re.compile(rf"^({NAME}) (joined|left) the game$")
SERVER_SAYS = re.compile(r"^\[(Rcon|Server)\] (.*)$")


def parse_line(raw):
    m = LINE_RE.match(raw.rstrip("\r\n"))
    if not m:
        return None
    stamp, clock, thread, level, logger, msg = m.groups()
    return stamp.strip(), clock, thread, level, logger, msg


def chat_logger(logger, thread=""):
    """Chat comes from the server itself (MinecraftServer, or no logger name on vanilla and Paper) or from a
    chat mod or plugin; never from other mods' log lines."""
    if not logger:
        return True
    low = logger.lower()
    return "minecraftserver" in low or "dedicatedserver" in low or "chat" in low or "chat" in (thread or "").lower()


def parse_chat(msg, known=None):
    """(name, text) when the message is a player's chat line. "Name: text" style lines only count when Name is a
    player the server knows (usercache), since plenty of other log lines look like that."""
    msg = msg.strip()
    if SERVER_SAYS.match(msg):
        return None
    m = ANGLE.match(msg)
    if m:
        return None if _said_by_someone_else(msg, m, known) else (m.group(1), m.group(2))
    m = COLON.match(msg)
    if m and known is not None and m.group(1).lower() in known:
        return None if _said_by_someone_else(msg, m, known) else (m.group(1), m.group(2))
    return None


def _said_by_someone_else(msg, m, known):
    """"[Alex] <Sam> hi" is Alex using /say (or a command block, "[@]"), not Sam talking."""
    for tag in re.findall(r"\[([^\]\n]{1,24})\]", msg[:m.start(1)].split("<", 1)[0]):
        t = tag.strip().lower()
        if t.startswith("@") or (known is not None and t in known):
            return True
    return False


def known_names(inst=None):
    inst = inst or config.instance()
    try:
        with open(inst.path("usercache.json"), encoding="utf-8") as f:
            return {str(e.get("name", "")).lower() for e in json.load(f) if isinstance(e, dict)}
    except (OSError, ValueError, AttributeError):
        return set()


def _day_of(path):
    m = re.search(r"(\d{4}-\d\d-\d\d)-\d+\.log", os.path.basename(path))
    if m:
        return m.group(1)
    try:
        return time.strftime("%Y-%m-%d", time.localtime(os.path.getmtime(path)))
    except OSError:
        return time.strftime("%Y-%m-%d")


def _when(stamp, clock, day):
    try:
        if stamp:
            return time.mktime(time.strptime(stamp + " " + clock, "%d%b%Y %H:%M:%S"))
    except ValueError:
        pass
    try:
        return time.mktime(time.strptime(day + " " + clock, "%Y-%m-%d %H:%M:%S"))
    except ValueError:
        return None


def log_files(inst, since):
    folder = inst.path("logs")
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    out = []
    for f in names:
        p = os.path.join(folder, f)
        if f == "latest.log" or re.fullmatch(r"\d{4}-\d\d-\d\d-\d+\.log(\.gz)?", f):
            try:
                if os.path.getmtime(p) >= since:
                    out.append(p)
            except OSError:
                pass
    return sorted(out)


def lines(days=14, inst=None):
    """(epoch, who, text, to) for everything in the window, oldest first. who is "*" for joins and leaves."""
    inst = inst or config.instance()
    since = time.time() - days * 86400
    me = ((inst.settings.get("bridge") or {}).get("display_name") or "Claude")
    known = known_names(inst)
    out, seen = [], set()
    for p in log_files(inst, since):
        try:
            with (gzip.open(p) if p.endswith(".gz") else open(p, "rb")) as f:
                raw = fsutil.decode_log(f.read())        # UTF-8, or cp1252 (Java before 18 on Windows)
        except (OSError, EOFError):
            continue
        day = _day_of(p)
        for l in raw.splitlines():
            parsed = parse_line(l)
            if not parsed:
                continue
            stamp, clock, thread, level, logger, msg = parsed
            if not chat_logger(logger, thread):
                continue
            ts = _when(stamp, clock, day)
            if ts is None or ts < since or (ts, msg) in seen:
                continue
            s = SERVER_SAYS.match(msg)
            if s:
                seen.add((ts, msg))
                out.append((ts, s.group(1), s.group(2), ""))
                continue
            c = parse_chat(msg, known)
            if c:
                seen.add((ts, msg))
                out.append((ts, c[0], c[1], ""))
                continue
            j = JOIN.match(msg.strip())
            if j:
                seen.add((ts, msg))
                out.append((ts, "*", msg.strip(), ""))
    try:
        with open(inst.data("chat_sent.jsonl"), encoding="utf-8") as f:
            for raw in f:
                try:
                    e = json.loads(raw)
                    ts = float(e.get("ts") or 0)
                except (ValueError, AttributeError, TypeError):
                    continue
                if ts < since:
                    continue
                to = "" if e.get("to") in (None, "", "@a") else str(e["to"])
                who = me if e.get("by", "Claude") in ("Claude", me) else "Server"
                for text in e.get("lines") or ([e["text"]] if e.get("text") else []):
                    text = re.sub(r"^<[^>]{1,32}> ", "", str(text))
                    out.append((ts, who, text, to))
    except OSError:
        pass
    out.sort(key=lambda r: r[0])
    return out


def visible(rows, role, asker):
    """Private replies to someone else stay private, except for the owner."""
    if role == "owner":
        return rows
    me = {a.strip().lower() for a in (asker or "").split(",") if a.strip()}
    return [r for r in rows if not r[3] or r[3].lower() in me]


def keep_player(rows, who):
    w = who.lower()
    return [r for r in rows if r[1].lower() == w or r[3].lower() == w or
            (r[1] == "*" and r[2].lower().startswith(w + " "))]


def show(rows):
    out = []
    for ts, who, text, to in rows:
        when = time.strftime("%m-%d %H:%M", time.localtime(ts))
        if who == "*":
            out.append(f"{when} * {text}")
        else:
            out.append(f"{when} <{who}>{' (to ' + to + ')' if to else ''} {text}")
    return "\n".join(out)


def _opts(a, *names):
    o, rest, i = {}, [], 0
    while i < len(a):
        if a[i].startswith("--") and a[i][2:] in names and i + 1 < len(a):
            o[a[i][2:]] = a[i + 1]
            i += 2
        else:
            rest.append(a[i])
            i += 1
    return o, rest


def main(a):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    a = list(a)
    from steward import runctx
    ctx = runctx.current()
    role, asker = ctx.role, ctx.asker
    o, rest = _opts(a, "player", "who", "days", "n")
    if role != "owner":
        try:
            if "days" in o:
                o["days"] = str(min(float(o["days"]), 60.0))        # reading years of logs takes a while
            if "n" in o:
                o["n"] = str(min(int(o["n"]), 200))
        except ValueError:
            print(__doc__)
            return 2
        if rest[:1] == ["search"]:
            why = runctx.risky_regex(" ".join(rest[1:]))
            if why:
                print(why)
                return 2
    who = o.get("player") or o.get("who")
    try:
        if rest[:1] == ["search"]:
            if len(rest) < 2:
                print(__doc__)
                return 2
            try:
                rx = re.compile(" ".join(rest[1:]), re.I)
            except re.error as e:
                print(f"Bad regex: {e}")
                return 2
            n = int(o.get("n", 40))
            rows = [r for r in lines(float(o.get("days", 14))) if rx.search(r[2]) or rx.search(r[1])]
        elif not rest or rest[:1] == ["recent"] or (len(rest) == 1 and rest[0].isdigit()):
            n = int(rest[0]) if rest and rest[0].isdigit() else int(o.get("n", 40))
            rows = lines(float(o.get("days", 3)))
        else:
            print(__doc__)
            return 2
    except ValueError:
        print(__doc__)
        return 2
    rows = visible(rows, role, asker)
    if who:
        rows = keep_player(rows, who)
    rows = rows[-max(1, n):]
    print(show(rows) if rows else "Nothing matched.")
    return 0
