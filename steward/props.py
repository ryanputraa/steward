"""server.properties, read and written the way Java's Properties does, every other line left as it was."""
import re

from steward import fsutil


def _unescape(v):
    out, i = [], 0
    while i < len(v):
        c = v[i]
        if c == "\\" and i + 1 < len(v):
            n = v[i + 1]
            if n == "u" and re.fullmatch(r"[0-9a-fA-F]{4}", v[i + 2:i + 6]):
                out.append(chr(int(v[i + 2:i + 6], 16)))
                i += 6
                continue
            out.append({"t": "\t", "n": "\n", "r": "\r", "f": "\f"}.get(n, n))
            i += 2
            continue
        out.append(c)
        i += 1
    return "".join(out)


def _escape(v):
    out = []
    for i, c in enumerate(v):
        if c == "\\":
            out.append("\\\\")
        elif c in "=:#!":
            out.append("\\" + c)
        elif c == " " and i == 0:
            out.append("\\ ")
        elif c in "\t\n\r\f":
            out.append({"\t": "\\t", "\n": "\\n", "\r": "\\r", "\f": "\\f"}[c])
        elif ord(c) < 0x20 or ord(c) > 0x7E:
            out.append("\\u%04X" % ord(c))
        else:
            out.append(c)
    return "".join(out)


def read(path):
    """Every key, values decoded. {} when the file is missing."""
    props = {}
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.rstrip("\r\n")
                if not line.strip() or line.lstrip().startswith(("#", "!")) or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                props[k.strip()] = _unescape(v.strip())
    except OSError:
        pass
    return props


def write(path, changes):
    """Sets the given keys, leaving every other line exactly as it was. Creates the file if needed."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        lines = []
    todo = {k: v for k, v in changes.items()}
    for i, line in enumerate(lines):
        if line.lstrip().startswith(("#", "!")) or "=" not in line:
            continue
        k = line.split("=", 1)[0].strip()
        if k in todo:
            lines[i] = f"{k}={_escape(_str(todo.pop(k)))}"
    for k, v in todo.items():
        lines.append(f"{k}={_escape(_str(v))}")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines) + "\n")
    fsutil.replace(tmp, path)


def _str(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v)
