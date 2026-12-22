"""Claude's instructions: system.md, a character from personas/ and the cheat guard level from guards/.

Templated with {owner}, {pack}, {mc_version}, {loader}, {server_dir}, {data_dir}, {display_name}, {wake_word}
and {tools}. Users can add their own characters as Steward/personas/<name>.md; those win over the built-in ones
of the same name. A character's "Reminder:" line is repeated at the end of every chat message (the long system
prompt alone loses to the chat history).
"""
import glob
import os
import re
import threading

from steward import config
from steward import fsutil

HERE = os.path.dirname(os.path.abspath(__file__))
GUARD_LEVELS = ("off", "soft", "hard")
_lock = threading.Lock()


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def persona_dirs():
    return [os.path.join(config.home(), "personas"), os.path.join(HERE, "personas")]


def personas():
    names = set()
    for d in persona_dirs():
        names.update(os.path.splitext(os.path.basename(p))[0] for p in glob.glob(os.path.join(d, "*.md")))
    return sorted(names)


def persona_path(name):
    name = re.sub(r"[^A-Za-z0-9_-]", "", name or "") or "plain"
    for d in persona_dirs():
        p = os.path.join(d, name + ".md")
        if os.path.exists(p):
            return p
    return os.path.join(HERE, "personas", "plain.md")


def persona_reminder(name):
    for line in _read(persona_path(name)).splitlines():
        if line.startswith("Reminder:"):
            return line[len("Reminder:"):].strip()
    return ""


def tools_block():
    from steward import cli
    return "\n".join(f"- steward {k}: {v[1]}" for k, v in cli.TOOLS.items())


def mod_list(inst):
    """The mods players see, from the knowledge build's mods.md, as one compact paragraph."""
    text = _read(os.path.join(inst.knowledge_dir, "mods.md"))
    names = []
    for line in text.splitlines():
        m = re.match(r"- (.*?) \(([^)]+)\)", line)
        if m and "[library]" not in line:
            names.append(f"{m.group(1)} ({m.group(2)})")
    if not names:
        return ""
    return ("## Mods in this pack\n\nThe server's mods that players see (libraries left out; steward modinfo has the "
            "details on each, and lists everything).\n\n" + "; ".join(names))


def values(inst, settings):
    b = settings.get("bridge") or {}
    pack = (inst.cfg.get("pack") or {}).get("name") or "a modded pack"
    loader = inst.cfg.get("loader") or "an unknown loader"
    loader = {"neoforge": "NeoForge", "forge": "Forge", "fabric": "Fabric", "quilt": "Quilt", "paper": "Paper",
              "vanilla": "vanilla"}.get(loader, loader)
    if inst.cfg.get("loader_version"):
        loader += " " + str(inst.cfg["loader_version"])
    words = b.get("wake_words") or ["claude"]
    return {"owner": settings.get("owner") or "the owner", "pack": pack,
            "mc_version": inst.cfg.get("mc_version") or "unknown version", "loader": loader,
            "server_dir": inst.server_dir, "data_dir": inst.data_dir,
            "display_name": b.get("display_name") or "Claude",
            "wake_word": ", ".join(f'"{w}"' for w in words), "tools": tools_block()}


def render(text, vals):
    return re.sub(r"\{([a-z_]+)\}", lambda m: str(vals[m.group(1)]) if m.group(1) in vals else m.group(0), text)


def system_text(inst, settings):
    b = settings.get("bridge") or {}
    vals = values(inst, settings)
    text = _read(os.path.join(HERE, "system.md"))
    mods = mod_list(inst)
    if mods and "## Your character" in text:
        head, tail = text.split("## Your character", 1)
        text = head + mods + "\n\n## Your character" + tail
    text += "\n\n" + _read(persona_path(b.get("persona") or "plain"))
    guard = b.get("guard") if b.get("guard") in GUARD_LEVELS else "off"
    text += "\n\n" + _read(os.path.join(HERE, "guards", guard + ".md"))
    return render(text, vals).rstrip() + "\n"


def system_file(inst, settings=None):
    """The system prompt written to one file for --append-system-prompt-file. The same for every conversation,
    so it stays cached between requests; anything about one conversation goes in the message instead."""
    settings = settings or config.load()
    text = system_text(inst, settings)
    path = inst.data("claude", "system_prompt.md")
    with _lock:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if _read(path) != text:
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(text)
            fsutil.replace(tmp, path)
    return path
