"""Each player's real quest book progress (FTB Quests), and what they can do next.

    steward quests next NAME [N]          quests NAME can do right now, from the chapters they're working on
                                          first, with their task progress
    steward quests progress NAME          every chapter: how far NAME is, and when they last finished one
    steward quests quest NAME WORDS       one quest in full: text, tasks, what unlocks it, NAME's progress
    steward quests who WORDS              which players have finished a quest
    steward quests recent NAME [N]        the quests NAME finished most recently
    steward quests book [WORDS]           the chapters, or the quests that mention all WORDS (no player needed)

Progress comes from the world's ftbquests/<team>.snbt (the server saves it as players play) and the book from
the knowledge folder's quests.json (steward knowledge build).
"""
import os
import time

from steward.knowledge import common, snbt


class QuestError(Exception):
    pass


def book():
    b = common.read_json(common.kb("quests.json"))
    if not b:
        raise QuestError("This pack has no FTB Quests book (or the knowledge isn't built: steward knowledge build).")
    return b


def players():
    out = {}
    for e in common.read_json(common.active().path("usercache.json"), []) or []:
        if isinstance(e, dict) and e.get("name") and e.get("uuid"):
            out.setdefault(e["name"].lower(), (e["name"], e["uuid"]))
    return out


def team_of(uuid):
    """The quest team a player is in: their own team unless they joined a party (FTB Teams)."""
    party = os.path.join(common.active().world_dir, "ftbteams", "party")
    try:
        for f in sorted(os.listdir(party)):
            with open(os.path.join(party, f), encoding="utf-8") as fh:
                t = fh.read()
            if uuid in t or uuid.replace("-", "") in t:
                return f[:-5]
    except OSError:
        pass
    return uuid


def progress(name):
    p = players().get(name.lower())
    if not p:
        raise QuestError(f"No player called {name} has joined this server.")
    path = os.path.join(common.active().world_dir, "ftbquests", team_of(p[1]) + ".snbt")
    d = snbt.load(path)
    if not isinstance(d, dict):
        raise QuestError(f"{p[0]} has no quest progress yet.")
    done = {k: common.num(v) for k, v in (d.get("completed") or {}).items()}
    tasks = {k: common.num(v) for k, v in (d.get("task_progress") or {}).items()}
    return p[0], done, tasks


def deps_ok(q, done):
    deps = q["deps"]
    if not deps:
        return True
    if str(q.get("dep_req", "all_completed")).startswith("one"):
        return any(x in done for x in deps)
    return all(x in done for x in deps)


def task_line(t, tasks):
    have = tasks.get(t["id"], 0)
    need = t.get("count", 1) or 1
    return f"{t['text']} [{'done' if have >= need else f'{have}/{need}'}]"


def when(ms):
    return time.strftime("%m-%d %H:%M", time.localtime(ms / 1000)) if ms else "?"


def _chapter(c):
    return f"{c['group']} > {c['title']}" if c.get("group") else c["title"]


def cmd_progress(name):
    who, done, _ = progress(name)
    b = book()
    out = [f"{who}'s quest book ({sum(1 for c in b for q in c['quests'] if q['id'] in done)} quests done):"]
    for c in b:
        qs = [q for q in c["quests"] if q["tasks"] and not q["invisible"]]
        if not qs:
            continue
        n = sum(1 for q in qs if q["id"] in done)
        last = max((done[q["id"]] for q in qs if q["id"] in done), default=0)
        if n:
            out.append(f"- {_chapter(c)}: {n}/{len(qs)}" +
                       (" (finished)" if n == len(qs) else f", last one {when(last)}"))
    untouched = [c["title"] for c in b if c["quests"] and not any(q["id"] in done for q in c["quests"])]
    out.append(f"Not started: {', '.join(untouched) or 'none'}")
    return "\n".join(out)


def cmd_next(name, n=8):
    who, done, tasks = progress(name)
    ranked = []
    for ci, c in enumerate(book()):
        qs = [q for q in c["quests"] if q["tasks"]]
        recent = max((done[q["id"]] for q in qs if q["id"] in done), default=0)
        for qi, q in enumerate(qs):
            if q["id"] in done or not deps_ok(q, done):
                continue
            started = any(tasks.get(t["id"], 0) for t in q["tasks"])
            # chapters they've been working on lately first, quests they've started first, then book order
            ranked.append(((not started, -recent, ci, qi), c, q))
    ranked.sort(key=lambda r: r[0])
    if not ranked:
        return f"{who} has nothing unlocked left to do."
    out = [f"Quests {who} can do now, most relevant first ({len(ranked)} unlocked in total):"]
    for _, c, q in ranked[:n]:
        opt = " (optional)" if q["optional"] else ""
        out.append(f"- {c['title']} > {q['title']}{opt}: " + "; ".join(task_line(t, tasks) for t in q["tasks"]))
        if q["desc"]:
            out.append("    " + q["desc"].replace("\n", " ")[:260])
    return "\n".join(out)


def find_quest(words):
    w = [x.lower() for x in words]
    best = []
    for c in book():
        for q in c["quests"]:
            hay = (q["title"] + " " + c["title"] + " " + q.get("desc", "") + " " +
                   " ".join(t["text"] for t in q["tasks"])).lower()
            if all(x in hay for x in w):
                best.append((0 if all(x in q["title"].lower() for x in w) else 1, c, q))
    best.sort(key=lambda b: b[0])
    return best


def cmd_quest(name, words):
    who, done, tasks = progress(name)
    hits = find_quest(words)
    if not hits:
        return "No quest matches that."
    titles = {q["id"]: q["title"] for c in book() for q in c["quests"]}
    out = []
    for _, c, q in hits[:2]:
        state = "done " + when(done[q["id"]]) if q["id"] in done else ("unlocked" if deps_ok(q, done) else "locked")
        out.append(f"{_chapter(c)} > {q['title']}  ({who}: {state})")
        if q["subtitle"]:
            out.append(q["subtitle"])
        if q["desc"]:
            out.append(q["desc"])
        out.append("Tasks: " + "; ".join(task_line(t, tasks) for t in q["tasks"]))
        if q["deps"]:
            out.append("Needs first: " + "; ".join(f"{titles.get(d, d)} ({'done' if d in done else 'not done'})"
                                                   for d in q["deps"]))
        out.append("")
    if len(hits) > 2:
        out.append(f"... {len(hits) - 2} more quests match; add words to narrow it.")
    return "\n".join(out).rstrip()


def cmd_who(words):
    hits = find_quest(words)
    if not hits:
        return "No quest matches that."
    _, c, q = hits[0]
    out = [f"{c['title']} > {q['title']}:"]
    for _, (name, _uuid) in sorted(players().items()):
        try:
            _, done, _ = progress(name)
        except QuestError:
            continue
        out.append(f"- {name}: " + (f"done {when(done[q['id']])}" if q["id"] in done else "not yet"))
    return "\n".join(out)


def cmd_recent(name, n=10):
    who, done, _ = progress(name)
    where = {q["id"]: (c, q) for c in book() for q in c["quests"]}
    got = sorted(((t, where[k]) for k, t in done.items() if k in where), key=lambda x: -x[0])
    return "\n".join([f"{who}'s latest finished quests:"] +
                     [f"- {when(t)}  {c['title']} > {q['title']}" for t, (c, q) in got[:n]])


def cmd_book(words=()):
    b = book()
    if not words:
        return "\n".join(f"- {_chapter(c)}: {len(c['quests'])} quests" for c in b)
    hits = find_quest(words)
    if not hits:
        return "No quest matches that."
    out = []
    for _, c, q in hits[:8]:
        out.append(f"- {_chapter(c)} > {q['title']}: " + "; ".join(t["text"] for t in q["tasks"]))
        if q["desc"]:
            out.append("    " + q["desc"].replace("\n", " ")[:260])
    return "\n".join(out)


def main(a):
    common.stdout_utf8()
    a = list(a)
    try:
        if len(a) >= 2 and a[0] == "next":
            print(cmd_next(a[1], int(a[2]) if len(a) > 2 and a[2].isdigit() else 8))
        elif len(a) >= 2 and a[0] == "progress":
            print(cmd_progress(a[1]))
        elif len(a) >= 3 and a[0] == "quest":
            print(cmd_quest(a[1], a[2:]))
        elif len(a) >= 2 and a[0] == "who":
            print(cmd_who(a[1:]))
        elif len(a) >= 2 and a[0] == "recent":
            print(cmd_recent(a[1], int(a[2]) if len(a) > 2 and a[2].isdigit() else 10))
        elif a[:1] == ["book"]:
            print(cmd_book(a[1:]))
        else:
            print(__doc__)
            return 0 if not a else 2
    except QuestError as e:
        print(e)
        return 1
    return 0
