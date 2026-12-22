"""What the bridge looks up before Claude sees a message, so most answers need no tool calls at all.

For each request it prepares, from indexes built ahead of time (steward knowledge build, and the companion mod's
recipe and tag dumps when the server has it):
    - a card for every item named in the message: its ids and mod, how it's made, what it goes into
    - the passages of the pack's guide books, manuals, descriptions and quest book that best match the message
    - for the people asking: where they are, what they're holding and what's in their inventory (live, over RCON,
      through steward.world.mc), and their quest book when the message mentions quests

Everything stays loaded in the bridge's memory and is reloaded when the files change.

    from steward.knowledge.reference import Reference
    ref = Reference()
    ref.build([{"name": "Alex", "text": "how do I make a hopper"}], askers=["Alex"])
"""
import contextlib
import io
import os
import re
from collections import Counter, defaultdict

from steward.knowledge import common, items
from steward.knowledge import recipes as R
from steward.knowledge.search import STOP, Search

MAX_CARDS = 3
PASSAGES = True       # attach guide passages found by keyword. Off: Claude searches the guides itself (modinfo
                      # search). Off was as accurate on 12 test questions but slower in real chat
                      # (median 11.4 s against 7.3 s), so they stay on.
MAX_CHARS = 7000


def words(text):
    out = []
    for w in re.findall(r"[a-z0-9]+", text.lower()):
        if len(w) > 4 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]                       # plate/plates, jar/jars
        out.append(w)
    return out


# ---------- items named in the message ----------
class Items:
    def __init__(self, path=None):
        self.path = path or common.kb("items.tsv")
        self.src = None
        self.load()

    def load(self):
        self.src = common.stamp(self.path)
        self.by_first = defaultdict(list)          # first word -> [(word tuple, display name)]
        self.ids = defaultdict(list)               # display name lower -> ids
        try:
            with open(self.path, encoding="utf-8") as f:
                lines = f.readlines()
        except OSError:
            lines = []
        for line in lines:
            p = line.rstrip("\n").split("\t")
            if len(p) < 2 or "%" in p[1] or not p[1].strip():
                continue
            name = p[1].strip()
            key = tuple(words(name))
            if not key or len(key) > 6:
                continue
            if name.lower() not in self.ids:
                self.by_first[key[0]].append((key, name))
            self.ids[name.lower()].append(p[0])
        for v in self.by_first.values():
            v.sort(key=lambda x: -len(x[0]))

    def fresh(self):
        if common.stamp(self.path) != self.src:
            self.load()

    def find(self, text, df=lambda w: 0.0):
        """Item names in the text, longest first. A one-word name counts only when it's a vanilla item (diamond,
        glass, bucket) or a word the guides rarely use (glue, charcoal): modded items called "Range", "Filter"
        or "Upgrade" would otherwise match ordinary words."""
        toks = words(text)
        found, i = [], 0
        while i < len(toks):
            hit = None
            for key, name in self.by_first.get(toks[i], []):
                if tuple(toks[i:i + len(key)]) == key:
                    if len(key) == 1:
                        vanilla = any(x.startswith("minecraft:") for x in self.ids[name.lower()])
                        if key[0] in STOP or len(key[0]) < 3 or not (vanilla or df(key[0]) < 0.01):
                            continue
                    hit = (key, name)
                    break
            if hit:
                if hit[1] not in [f[0] for f in found]:
                    found.append((hit[1], len(hit[0])))
                i += len(hit[0])
            else:
                i += 1
        # names of two or more words are the surest; single words after them
        found.sort(key=lambda f: -min(f[1], 2))
        return [(name, items.prefer(self.ids[name.lower()])) for name, _ in found[:MAX_CARDS]]


def strip_id(line):
    return re.sub(r"\s+\([a-z0-9_.-]+:[^)]*\)$", "", line)


# what players say -> words in a recipe's machine label
VERBS = {"saw": ["saw", "cutting"], "cut": ["saw", "cutting", "cutter"], "press": ["press"], "smelt": ["furnace"],
         "cook": ["furnace", "smoker", "campfire"], "crush": ["crush", "macerat", "mill"], "grind": ["mill", "crush",
         "macerat"], "mix": ["mix"], "melt": ["melt"], "wash": ["splash", "wash"], "infuse": ["infus"],
         "enchant": ["enchant"], "deploy": ["deploy"], "fill": ["fill"], "compact": ["compact"],
         "hammer": ["hammer"], "roll": ["roll"], "assemble": ["assembl"], "sequence": ["sequenced"]}


def item_card(name, ids, query=()):
    mods = sorted({items.mod_name(i.split(":")[0]) for i in ids})
    lines = [f"{name}: {', '.join(ids[:4])}{' and more' if len(ids) > 4 else ''} (from {', '.join(mods)})"]
    made = R.rank(R.recipes_making(ids))
    used = R.rank(R.recipes_using(ids))
    # when the message names an action (saw, press, smelt...), the recipes that do it to this item come first
    verbs = [q for q in query if q in VERBS]
    wanted = [w for q in verbs for w in VERBS[q]]
    if wanted:
        hits = list(dict.fromkeys(i for i in made + used if any(w in R.label(i).lower() for w in wanted)))
        if hits:
            lines.append(f"Recipes that {'/'.join(verbs)} it, as the message asks:")
            lines += [strip_id(R.show(i)) for i in hits[:3]]
    if made:
        lines.append(f"Made by ({len(made)} recipes):")
        lines += [strip_id(R.show(i)) for i in made[:3]]
    else:
        lines.append("No recipe makes it (found, dropped, traded or given by a mod mechanic).")
    if used:
        counts = Counter(R.label(i) for i in used)
        lines.append(f"Goes into ({len(used)} recipes): " + "; ".join(f"{k} {v}" for k, v in counts.most_common()))
        seen, ex = set(), []
        for i in sorted(used, key=lambda i: counts[R.label(i)]):
            if R.label(i) not in seen:
                seen.add(R.label(i))
                ex.append(i)
        lines += [strip_id(R.show(i)) for i in ex[:5]]
    return "\n".join(lines)


# ---------- the people asking ----------
def player_context(name):
    """Where the player is, what they hold and carry: one line from steward.world.mc, or "" when the server is
    down, the player is offline, or that module isn't there."""
    try:
        from steward.world import mc
        return (mc.player_context(name) or "").strip()
    except Exception:
        return ""


def quest_context(name, n=5):
    try:
        from steward.knowledge import quests
        return quests.cmd_next(name, n)
    except Exception:
        return ""


# ---------- putting it together ----------
class Reference:
    def __init__(self):
        self.search = Search()
        self.items = Items()

    def fresh(self):
        kb = common.kb()
        if os.path.dirname(self.search.chunks) != kb:        # the active server changed
            self.search, self.items = Search(), Items()
        self.search.fresh()
        self.items.fresh()

    def build(self, batch, askers=(), live=True):
        """The reference block for one request, or "" when there's nothing useful to add."""
        self.fresh()
        text = " ".join(e["text"] for e in batch if e.get("name"))
        for w in common.active().settings.get("bridge", {}).get("wake_words") or ["claude"]:
            text = re.sub(r"\b" + re.escape(w) + r"\b", " ", text, flags=re.I)
        parts = []
        if live:
            people = [p for p in (player_context(a) for a in list(dict.fromkeys(askers))[:2]) if p]
            if people:
                parts.append("The people asking:\n" + "\n".join(people))
        if live and re.search(r"\bquests?\b", text, re.I):
            for a in list(dict.fromkeys(askers))[:1]:
                q = quest_context(a)
                if q:
                    parts.append(f"{a}'s quest book:\n" + q)
        q = [w for w in words(text) if w not in STOP]
        try:
            cards = [item_card(n, ids, q) for n, ids in self.items.find(text, self.search.df)]
        except Exception:
            cards = []
        if cards:
            parts.append("Items named in the message:\n" + "\n\n".join(cards))
        passages = self.search.search(text) if PASSAGES else []
        if passages:
            parts.append("From the pack's guide books, manuals, descriptions and quest book:\n" +
                         "\n\n".join(f"[{src}]\n{body}" for src, body in passages))
        out = "\n\n".join(parts)
        if len(out) > MAX_CHARS:
            out = out[:MAX_CHARS].rsplit("\n", 1)[0] + "\n..."
        return out


def main(args):
    """steward reference NAME "message": what the bridge would hand Claude (for testing)."""
    common.stdout_utf8()
    if len(args) < 2:
        print(__doc__)
        return 0
    import time
    t0 = time.time()
    ref = Reference()
    t1 = time.time()
    buf = io.StringIO()
    with contextlib.redirect_stderr(buf):
        out = ref.build([{"name": args[0], "text": " ".join(args[1:])}], [args[0]])
    print(out or "(nothing)")
    print(f"\n[loaded in {t1 - t0:.2f} s, built in {time.time() - t1:.3f} s, {len(out)} chars]")
    return 0
