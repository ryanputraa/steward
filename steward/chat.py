"""Post a message in the Minecraft chat as Claude (the name and colour come from the bridge settings).

    steward chat "message"              to whoever this conversation is with: everyone in public chat, only the
                                        player in a private /claude chat, nobody for the panel or a test
    steward chat --to NAME "message"    to one player (outside private conversations; not for guests)
    steward chat --ops "message"        to the ops who are online

Each line of the text becomes one chat message; Minecraft wraps long lines itself. Plain text only: markdown
markers and emoji are taken out, since chat shows the first as raw symbols and the second as boxes. Links
become clickable. Items and recipes show properly:
    [[Iron Plate]] or [[mod:iron_plate]]    the item as [Iron Plate]: hovering shows its real tooltip, clicking
                                            suggests asking Claude about it
    [[recipe:Hopper]] or [[recipe:ID]]      the item plus a small recipe card under the message: a 3x3 grid of
                                            coloured squares with a legend for crafting, one line for machines
Unknown items show as plain text (one unknown id breaks the whole message in the game).
RCON drops commands over about 1,450 bytes, so a line too big for one command goes out as several messages,
broken between sentences, then between words.

Every message sent is kept in Steward's data folder (chat_sent.jsonl): the server log never sees tellraw, and
the panel's console and steward chatlog show them alongside the game chat.

In code:
    chat.post(text, to="@a", thread="public")      True when sent
    chat.commands_for(text, to="@a")               the tellraw commands, without sending
"""
import json
import os
import re
import sys
import time

from steward import config, rcon

ITEM_COLOR = "yellow"
LINK_COLOR = "aqua"
URL = re.compile(r"https://[^\s<>\"'\\{}|^`]+")        # only https links become clickable
TOKEN = re.compile(r"\[\[(recipe:)?([^\[\]]{1,80})\]\]")
PALETTE = ["#FF6B6B", "#6BCB77", "#4D96FF", "#FFD93D", "#C77DFF", "#4ECDC4", "#FF9F43", "#F78FB3", "#B8B8B8"]
FULL, EMPTY = "\u25a0", "\u25a1"      # the same width in Minecraft's font, so the grid lines up
NONE = "#none"                          # a conversation nobody in the game sees (the panel, a terminal test)
OPS = "@ops"                            # the ops who are online


def limit():
    """Bytes per tellraw command: a margin under the server's RCON limit."""
    return min(1400, rcon.MAX_BYTES - 40)


# ---------- plain text ----------
EMOJI = re.compile("[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U0000FE00-\U0000FE0F\u200d\u20e3"
                   "\u2b50\u2b55\u231a\u231b\u23e9-\u23fa\U000E0020-\U000E007F]")


def clean(text):
    """Claude's text as plain chat text: no markdown markers, no emoji. [[...]] tokens are kept."""
    text = str(text or "").replace("\r\n", "\n")
    text = re.sub(r"```[A-Za-z0-9_+-]*\n?", "", text)               # code fences: keep what's inside
    lines = []
    for line in text.split("\n"):
        if re.fullmatch(r"\s*([-*_])(\s*\1){2,}\s*", line):            # --- rules
            continue
        line = re.sub(r"^\s{0,3}#{1,6}\s+", "", line)                   # headings
        line = re.sub(r"^\s*>\s?", "", line)                             # quotes
        line = re.sub(r"^\s*[-*+\u2022]\s+", "", line)                   # bullets
        lines.append(line)
    text = "\n".join(lines)
    # [text](https://...) -> text https://... (but never touch [[item]] tokens)
    text = re.sub(r"(?<!\[)\[([^\[\]\n]+)\]\((https?://[^)\s]+)\)", r"\1 \2", text)
    text = text.replace("**", "").replace("__", "")
    text = re.sub(r"(?<![\w*])\*(?=\S)([^*\n]*?\S)\*(?![\w*])", r"\1", text)   # *italic*
    text = text.replace("`", "")
    text = EMOJI.sub("", text)
    text = re.sub("\u00a7.?", "", text)        # legacy colour codes: no fake coloured names or hidden text
    text = re.sub(r"[ \t]{2,}", " ", text)
    return "\n".join(l.strip() for l in text.split("\n")).strip()


# ---------- the game's text components ----------
def _new_format(inst=None):
    """1.21.5 and later spell hover and click events differently (hover_event, click_event)."""
    try:
        v = ((inst or config.instance()).cfg.get("mc_version") or "").strip()
        parts = [int(p) for p in re.findall(r"\d+", v)[:3]]
    except Exception:
        return False
    parts += [0] * (3 - len(parts))
    return tuple(parts) >= (1, 21, 5)


class Formatter:
    def __init__(self, inst=None):
        self.inst = inst or config.instance()
        self.new = _new_format(self.inst)
        b = self.inst.settings.get("bridge") or {}
        self.name = b.get("display_name") or "Claude"
        self.color = b.get("name_color") or "#D97757"
        words = b.get("wake_words") or ["claude"]
        self.wake = (words[0] if words else "claude").capitalize()

    # events
    def hover_item(self, iid):
        if self.new:
            return {"hover_event": {"action": "show_item", "id": iid, "count": 1}}
        return {"hoverEvent": {"action": "show_item", "contents": {"id": iid, "count": 1}}}

    def click_suggest(self, text):
        if self.new:
            return {"click_event": {"action": "suggest_command", "command": text}}
        return {"clickEvent": {"action": "suggest_command", "value": text}}

    def click_url(self, url):
        if self.new:
            return {"click_event": {"action": "open_url", "url": url}}
        return {"clickEvent": {"action": "open_url", "value": url}}

    @staticmethod
    def item_of(comp):
        h = comp.get("hoverEvent") or comp.get("hover_event") or {}
        return (h.get("contents") or {}).get("id") or h.get("id")

    # pieces
    def item(self, iid, label=None, count=None):
        from steward.knowledge import items
        name = label or items.name_of(iid)
        text = f"[{name}]" + (f" x{count:g}" if count and count > 1 else "")
        comp = {"text": text, "color": ITEM_COLOR}
        comp.update(self.hover_item(iid))
        comp.update(self.click_suggest(f"{self.wake} tell me about {name}"))
        return comp

    def text_parts(self, text):
        parts, pos = [], 0
        for m in URL.finditer(text):
            url = m.group(0).rstrip(".,;:!?)")
            start, end = m.start(), m.start() + len(url)
            if start > pos:
                parts.append({"text": text[pos:start]})
            comp = {"text": url, "color": LINK_COLOR, "underlined": True}
            comp.update(self.click_url(url))
            parts.append(comp)
            pos = end
        if pos < len(text):
            parts.append({"text": text[pos:]})
        return parts

    # recipe cards
    def display_ref(self, ref):
        """(item id to show or None, label) for an ingredient: an item, a #tag or a fluid."""
        from steward.knowledge import items, recipes as R
        real = items.real_ids()
        if ref.startswith("#"):
            members = R.data()["tags"].get(ref[1:], [])
            first = items.display_tag(members)
            if first:
                names = {items.name_of(m) for m in members if not real or m in real}
                label = ("any " + items.name_of(first)) if len(names) == 1 else items.name_of(first) + " (or similar)"
                return first, label
            return None, ref[1:].split("/")[-1].replace("_", " ")
        if not real or ref in real:
            return ref, items.name_of(ref)
        return None, items.name_of(ref)

    def ref_comp(self, ref, count=None):
        iid, label = self.display_ref(ref)
        if iid:
            return self.item(iid, label, count)
        return {"text": label + (f" x{count:g}" if isinstance(count, (int, float)) and count > 1 else ""),
                "color": "aqua"}

    def pick_recipe(self, arg):
        from steward.knowledge import items, recipes as R
        d = R.data()
        for i, row in enumerate(d["rows"]):
            if row[0] == arg:
                return i
        iid = items.resolve(arg)
        ids = [iid] if iid else [i for i in R.resolve(arg) if not i.startswith("#")][:4]
        rows = R.rank(R.recipes_making(ids))
        if not rows:
            return None
        rows.sort(key=lambda i: d["rows"][i][0] not in ids)     # the recipe named after the item first
        crafting = [i for i in rows if "crafting" in d["rows"][i][1]]
        shaped = [i for i in crafting if i in d.get("layout", {})]
        return (shaped or crafting or rows)[0]

    def recipe_card(self, arg):
        """(the result as an inline component, the card's lines as component lists), or None."""
        from steward.knowledge import recipes as R
        i = self.pick_recipe(arg)
        if i is None:
            return None
        d = R.data()
        rid, rtype, ins, outs, steps, loops = d["rows"][i]
        if not outs:
            return None
        main = outs[0]
        result = self.ref_comp(main[0], _amount(main[1]) if _amount(main[1]) > 1 else None)
        how = re.sub(r"\s*\(.*\)$", "", R.kind(rtype)) if steps else R.kind(rtype)
        layout = d.get("layout", {}).get(i)
        if layout:
            pattern, keys = layout
            width = max(len(r) for r in pattern) if pattern else 3
            order = []
            for row in pattern:
                for ch in row:
                    if ch in keys and ch not in order:
                        order.append(ch)
            color = {ch: PALETTE[n % len(PALETTE)] for n, ch in enumerate(order)}
            legend = []
            for ch in order:
                n = sum(r.count(ch) for r in pattern)
                legend.append([{"text": FULL + " ", "color": color[ch]}, self.ref_comp(keys[ch], n if n > 1 else None)])
            lines = [[{"text": "  "}, {"text": how + ": ", "color": "gray"}, result]]
            rows = list(pattern) + [""] * (3 - len(pattern))
            for r_i, row in enumerate(rows[:3]):
                cells = []
                for c_i in range(max(width, 3)):
                    ch = row[c_i] if c_i < len(row) else " "
                    cells.append({"text": (FULL if ch in keys else EMPTY) + " ", "color": color.get(ch, "dark_gray")})
                line = [{"text": "    "}] + cells + [{"text": "  "}]
                if r_i < 2 and r_i < len(legend):
                    line += legend[r_i]
                elif r_i == 2:
                    for n, entry in enumerate(legend[2:]):
                        line += ([{"text": "  "}] if n else []) + entry
                lines.append(line)
            return result, lines
        merged = {}
        for ref, c, _ in ins:
            merged[ref] = merged.get(ref, 0) + _amount(c)
        step_text = (f" ({', '.join(steps)}" + (f", repeated {loops} times" if loops else "") + ")") if steps else ""
        parts = [{"text": "  "}, {"text": how + step_text + ": ", "color": "gray"}]
        for n, (ref, c) in enumerate(list(merged.items())[:6]):
            if n:
                parts.append({"text": " + ", "color": "gray"})
            parts.append(self.ref_comp(ref, c if c > 1 else None))
        parts += [{"text": " \u2192 ", "color": "gray"}, result]
        return result, [parts]

    # a whole line
    def components(self, line):
        """(components for the line, extra card lines to show under it)"""
        from steward.knowledge import items
        parts, cards, pos, shown = [], [], 0, set()
        for m in TOKEN.finditer(line):
            parts += self.text_parts(line[pos:m.start()])
            pos = m.end()
            arg = m.group(2).strip()
            if m.group(1):
                card = None
                if len(cards) < 2:          # at most two cards per line, so chat doesn't fill up
                    try:
                        card = self.recipe_card(arg)
                    except Exception:
                        card = None
                if card:
                    if self.item_of(card[0]) not in shown:
                        parts.append(card[0])
                    else:                      # already named in this line: the card is enough
                        while parts and parts[-1].get("text", "").rstrip() in ("", ":"):
                            parts.pop()
                        if parts and isinstance(parts[-1].get("text"), str):
                            parts[-1] = dict(parts[-1], text=parts[-1]["text"].rstrip(" :") + ".")
                    cards += card[1]
                    continue
            try:
                iid = items.resolve(arg)
            except Exception:
                iid = None
            if iid:
                shown.add(iid)
            parts.append(self.item(iid) if iid else {"text": arg})
        parts += self.text_parts(line[pos:])
        return parts, cards

    def payload(self, parts, to="@a", prefix=True):
        head = ["", {"text": "<"}, {"text": self.name, "color": self.color}, {"text": "> "}] if prefix else [""]
        return "tellraw %s %s" % (to, json.dumps(head + parts, ensure_ascii=False))

    def fits(self, line, to):
        return len(self.payload(self.components(line)[0], to).encode("utf-8")) <= limit()

    def split_to_fit(self, line, to):
        """Only for lines too big for one RCON command: break between sentences, then between words, then
        inside a word as a last resort."""
        if self.fits(line, to):
            return [line]
        pieces, current = [], ""
        for sentence in re.split(r"(?<=[.!?])\s+", line):
            candidate = (current + " " + sentence).strip()
            if self.fits(candidate, to):
                current = candidate
                continue
            if current:
                pieces.append(current)
                current = ""
            if self.fits(sentence, to):
                current = sentence
                continue
            for word in re.findall(r"\S*\[\[[^\[\]]*\]\]\S*|\S+", sentence):     # [[Item Name]] stays whole
                candidate = (current + " " + word).strip()
                if self.fits(candidate, to):
                    current = candidate
                    continue
                if current:
                    pieces.append(current)
                current = word
                while not self.fits(current, to) and len(current) > 1:     # one enormous word
                    cut = len(current) // 2
                    while cut > 1 and not self.fits(current[:cut], to):
                        cut //= 2
                    pieces.append(current[:cut])
                    current = current[cut:]
        if current:
            pieces.append(current)
        return pieces

    def commands_for(self, text, to="@a"):
        out = []
        for line in [l.strip() for l in clean(text).splitlines() if l.strip()]:
            for piece in self.split_to_fit(line, to):
                parts, cards = self.components(piece)
                cmd = self.payload(parts, to)
                if len(cmd.encode("utf-8")) > limit():        # tokens grew past the limit: plain text instead
                    cmd = self.payload([{"text": TOKEN.sub(lambda m: m.group(2), piece)}], to)
                    cards = []
                out.append(cmd)
                for card_line in cards:
                    c = self.payload(card_line, to, prefix=False)
                    if len(c.encode("utf-8")) <= limit():
                        out.append(c)
        return out


def _amount(c):
    try:
        return float(c)
    except (TypeError, ValueError):
        return 1.0


def commands_for(text, to="@a", inst=None):
    return Formatter(inst).commands_for(text, to)


def plain(command):
    """The text a tellraw command shows, as players read it."""
    try:
        parts = json.loads(command.split(" ", 2)[2])
    except (IndexError, ValueError):
        return command
    parts = parts if isinstance(parts, list) else [parts]
    return "".join(p if isinstance(p, str) else p.get("text", "") for p in parts)


# ---------- who gets it ----------
def ops_online(inst=None):
    """Names of the ops who are online (ops.json against the server's list)."""
    inst = inst or config.instance()
    try:
        with open(inst.path("ops.json"), encoding="utf-8") as f:
            ops = {str(o.get("name", "")).lower() for o in json.load(f) if isinstance(o, dict)}
    except (OSError, ValueError, AttributeError):
        return []
    online = rcon.online_players(inst) or []
    return [n for n in online if n.lower() in ops]


def targets(to, inst=None):
    if to == OPS:
        return ops_online(inst)
    if not to or to == NONE:
        return []
    if to != "@a" and not re.fullmatch(r"[A-Za-z0-9_]{1,16}", to):
        return []                         # a tellraw target is spliced into the command: names and @a only
    return [to]


# ---------- sending ----------
def record(to, text, commands, thread="", by="Claude", inst=None):
    """Keeps a copy of a message sent with tellraw (the server log never sees those)."""
    inst = inst or config.instance()
    row = {"ts": round(time.time(), 3), "to": to, "text": clean(text), "thread": thread or "", "by": by,
           "lines": [plain(c) for c in commands]}
    try:
        os.makedirs(inst.data_dir, exist_ok=True)
        with open(inst.data("chat_sent.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass


def sent_since(ts, thread=None, inst=None):
    """Messages recorded since ts (for one conversation when thread is given), oldest first."""
    inst = inst or config.instance()
    path = inst.data("chat_sent.jsonl")
    out = []
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            f.seek(max(0, size - 400_000))
            data = f.read().decode("utf-8", errors="replace")
    except OSError:
        return out
    for raw in data.splitlines():
        try:
            e = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(e, dict) or float(e.get("ts") or 0) < ts:
            continue
        if thread is not None and e.get("thread") != thread:
            continue
        out.append(e)
    return out


def post(text, to="@a", thread="", inst=None, tries=60, wait=5.0, by="Claude"):
    """Sends to the chat. Retries for a few minutes when the server is restarting. Returns True when sent."""
    inst = inst or config.instance()
    if to == NONE:
        return False
    from steward import redact
    text = redact.text(text, loose=False)      # a key or the RCON password never reaches the game chat
    fmt = Formatter(inst)
    for attempt in range(max(1, tries)):
        try:
            who = targets(to, inst)
            if to == OPS and not who:
                return False
            commands = []
            for t in who:
                commands += fmt.commands_for(text, t)
            if not commands:
                return True
            rcon.run_many(commands, inst)
            record(to, text, fmt.commands_for(text, who[0]), thread, by, inst)
            return True
        except (OSError, rcon.RconError):
            if attempt + 1 < tries:
                time.sleep(wait)
    return False


PLAYER = re.compile(r"[A-Za-z0-9_]{1,16}")
GUEST_POSTS_PER_RUN = 4         # a guest's conversation can't spam the chat through steward chat


def main(args):
    from steward import runctx
    ctx = runctx.current()
    to = ctx.reply_to or "@a"
    if to not in ("@a", OPS, NONE) and not PLAYER.fullmatch(to):
        to = NONE
    thread = ctx.thread
    guest = ctx.role == "guest"
    args = list(args)
    if args[:1] == ["--to"] and len(args) >= 2:
        if not PLAYER.fullmatch(args[1]):
            print("--to takes one player's name.")
            return 2
        if to == "@a" and not guest:
            to = args[1]
        args = args[2:]
    elif args[:1] == ["--ops"]:
        if to == "@a" and not guest:
            to = OPS
        args = args[1:]
    text = " ".join(args).strip()
    if not text:
        print(__doc__)
        return 1
    if to == NONE:
        print("Not posted: this conversation is in the control panel or a test, so nobody in the game sees it. "
              "Put it in your answer instead.")
        return 0
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    if guest and ctx.in_run and len(sent_since(float(ctx.started or 0), thread)) >= GUEST_POSTS_PER_RUN:
        print("Not posted: that's enough messages for one answer. Put the rest in your final answer.")
        return 1
    if post(text, to, thread, tries=3, wait=2.0):
        print("Posted." if to != OPS else "Posted to the ops online.")
        return 0
    print("Not posted: the server isn't answering over RCON (or no op is online).")
    return 1
