"""The log of server commands run, with who asked.

    steward actions [N] [--match TEXT]      the last N (default 30), optionally only those mentioning TEXT
"""
import time

from steward import actions


def main(args):
    a = list(args)
    match = None
    if "--match" in a:
        i = a.index("--match")
        match = " ".join(a[i + 1:i + 2]) or None
        del a[i:i + 2]
    if a and a[0] in ("-h", "--help"):
        print(__doc__)
        return 0
    n = int(a[0]) if a and a[0].isdigit() else 30
    rows = actions.recent(n, match=match)
    if not rows:
        print("No actions recorded" + (f" mentioning {match}." if match else "."))
        return 0
    for r in rows:
        when = time.strftime("%m-%d %H:%M:%S", time.localtime(r.get("ts", 0)))
        line = f"{when}  {r.get('asker', '?')} ({r.get('thread', '?')})  {r.get('kind')}: {r.get('what')}"
        if r.get("result"):
            res = " ".join(str(r["result"]).split())
            line += f"  -> {res[:160]}"
        print(line)
    return 0
