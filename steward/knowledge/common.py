"""Shared helpers for the pack knowledge: the active server's folders, text cleanup and lenient JSON.

    from steward.knowledge import common
    common.active()            the active server (config.Instance), reloaded when steward.json changes
    common.kb("items.tsv")     a file in that server's knowledge folder
"""
import json
import os
import re

from steward import config
from steward import fsutil

_active = {"key": None, "inst": None}


def active():
    """The active server, cached until the settings file (or STEWARD_HOME) changes."""
    path = config.settings_file()
    try:
        m = os.stat(path).st_mtime_ns
    except OSError:
        m = 0
    key = (path, m)
    if _active["key"] != key:
        _active.update(key=key, inst=config.instance())
    return _active["inst"]


def kb(*parts, inst=None):
    return os.path.join((inst or active()).knowledge_dir, *parts)


def stamp(path):
    """(mtime in ns, size) of a file, or None when it's missing: what the caches compare."""
    try:
        st = os.stat(path)
        return st.st_mtime_ns, st.st_size
    except OSError:
        return None


def write_text(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    fsutil.replace(tmp, path)


def write_json(path, data, **kw):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, **kw)
    fsutil.replace(tmp, path)


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


# ---------- text cleanup ----------
ITEM_REF = "\u0001item:{}\u0001"


def clean(s):
    """Guide book and language file text, without its formatting codes."""
    s = str(s)
    s = re.sub(r"\[\]\((?:item|block|entity)://([^)\s]+)\)", lambda m: ITEM_REF.format(m.group(1)), s)
    s = re.sub(r"\[#\]\([^)]*\)", "", s)               # Modonomicon colour markers
    s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s)       # [text](link) keeps the text
    s = re.sub(r"\$\((?:br2?|p)\)", "\n", s)
    s = re.sub(r"\$\(l:[^)]*\)", "", s)
    s = re.sub(r"\$\([^)]*\)", "", s)          # other Patchouli formatting
    s = re.sub(r"[§&][0-9a-fk-or]", "", s)     # Minecraft and FTB colour codes
    s = re.sub(r"\{[a-z_]+:[^}]*\}", "", s)    # Modonomicon formatting
    s = s.replace("\\n", "\n").replace("\r", "")
    s = re.sub(r"[ \t]+\n", "\n", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def strip_markup(text, ns="minecraft"):
    """For markdown and manual pages: item tags like <ItemLink id="x" /> become the item's name; other tags and
    front matter go; the words stay."""
    text = re.sub(r"^---\n.*?\n---\n", "", text, flags=re.S)
    text = re.sub(r'<(?:ItemLink|ItemImage|BlockImage|ItemIcon|Item)\b[^<>]*?\bid="([^"]+)"[^<>]*/>',
                  lambda m: ITEM_REF.format(m.group(1) if ":" in m.group(1) else f"{ns}:{m.group(1)}"), text)
    text = re.sub(r"<[A-Z][^<>]*/>", "", text)
    text = re.sub(r"</?[A-Za-z][^<>]*>", "", text)
    text = re.sub(r"<&[^>]*>", "", text)
    return clean(text)


def fill_items(text, names):
    """Item markers left by clean() become the item's English name."""
    return re.sub("\u0001item:([^\u0001]+)\u0001", lambda m: names.get(m.group(1), m.group(1)), text)


def loose_json(data):
    """JSON as mods write it: a BOM, // comments and trailing commas are all fine. None when unreadable."""
    text = data.decode("utf-8-sig", errors="replace") if isinstance(data, bytes) else data
    try:
        return json.loads(text, strict=False)
    except ValueError:
        text = re.sub(r"^\s*//.*$", "", text, flags=re.M)
        text = re.sub(r",(\s*[}\]])", r"\1", text)
        try:
            return json.loads(text, strict=False)
        except ValueError:
            return None


def num(v, default=0):
    """An SNBT or JSON number written as 12, "12L", "0.5d" or "true"."""
    try:
        return int(str(v).rstrip("LlBbSs") or default)
    except ValueError:
        try:
            return float(str(v).rstrip("DdFf"))
        except ValueError:
            return default


def stdout_utf8():
    import sys
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
