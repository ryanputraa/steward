"""A small SNBT reader (the text format FTB Quests, FTB Teams and Minecraft commands use).

    from steward.knowledge import snbt
    d = snbt.parse(text)       dicts, lists and strings; numbers stay as written ("12L", "0.5d", "true")
    d = snbt.load(path)        the same from a file; None when it's missing or unreadable

Numbers are left as strings on purpose: callers know which fields are numbers (common.num reads them).
"""
import json
import re

_TOKENS = re.compile(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|[{}\[\]:,;]|[^\s{}\[\]:,;"\']+')


def _unquote(t):
    if t.startswith('"'):
        return json.loads(t)
    if t.startswith("'"):
        return t[1:-1].replace("\\'", "'").replace("\\\\", "\\")
    return t


def parse(text):
    toks = _TOKENS.findall(text)
    pos = 0

    def value():
        nonlocal pos
        t = toks[pos]
        pos += 1
        if t == "{":
            d = {}
            while toks[pos] != "}":
                if toks[pos] == ",":
                    pos += 1
                    continue
                k = _unquote(toks[pos])
                pos += 2  # key and ':'
                d[k] = value()
            pos += 1
            return d
        if t == "[":
            arr = []
            while toks[pos] != "]":
                if toks[pos] == ",":
                    pos += 1
                    continue
                if re.fullmatch(r"[BIL]", toks[pos]) and toks[pos + 1] == ";":
                    pos += 2
                    continue
                arr.append(value())
            pos += 1
            return arr
        return _unquote(t)

    return value() if toks else None


def load(path):
    try:
        with open(path, encoding="utf-8") as f:
            return parse(f.read())
    except (OSError, IndexError, ValueError):
        return None
