"""File system helpers that behave the same on Windows, macOS and Linux.

    replace(src, dst)        os.replace, retried for a moment on Windows, where it fails while another process
                             (the panel, a steward command, an antivirus or indexer) has dst open
    long_path(p)             p with the \\\\?\\ prefix on Windows, so paths past 260 characters work (backups copy the
                             world into a folder deeper than the server's own); p unchanged elsewhere
    within(root, path)       path is root or inside it, compared the way the OS compares (case-insensitive on
                             Windows), after following links and junctions
    decode_line(b)           one line of a log: UTF-8, or the Windows ANSI code page (cp1252) when it isn't UTF-8
                             (Java before 18 on Windows writes logs in cp1252 unless told otherwise)
"""
import os
import sys
import time

WIN = sys.platform.startswith("win")


def replace(src, dst, tries=None, wait=0.05):
    """os.replace(src, dst). On Windows a PermissionError (another process has dst, or src, open without
    delete sharing) is retried for about two seconds before it is raised."""
    tries = tries if tries is not None else (40 if WIN else 1)
    for i in range(max(1, tries)):
        try:
            return os.replace(src, dst)
        except PermissionError:
            if i + 1 >= tries:
                raise
            time.sleep(wait)


def long_path(p, win=None):
    """The path in the form Windows accepts past MAX_PATH (\\\\?\\C:\\... or \\\\?\\UNC\\server\\share\\...).
    Relative paths are made absolute first (the prefix only works on absolute paths)."""
    if not (WIN if win is None else win):
        return p
    import ntpath
    p = str(p)
    if p.startswith("\\\\?\\"):
        return p
    p = os.path.abspath(p) if WIN else ntpath.normpath(p)
    if p.startswith("\\\\"):
        return "\\\\?\\UNC\\" + p[2:]
    return "\\\\?\\" + p


def strip_long(p):
    """The path without a \\\\?\\ prefix (for showing it to people)."""
    p = str(p)
    if p.startswith("\\\\?\\UNC\\"):
        return "\\\\" + p[8:]
    if p.startswith("\\\\?\\"):
        return p[4:]
    return p


def within(root, path, real=True, win=None):
    """path is root itself or inside it. With real (the default) both are resolved first (links, junctions,
    8.3 names), so a link leading out counts as outside. Case is ignored on Windows, where the file system
    ignores it."""
    import ntpath
    import posixpath
    win = WIN if win is None else win
    if real:
        root, path = os.path.realpath(root), os.path.realpath(path)
    mod = ntpath if win else posixpath
    r, p = mod.normcase(strip_long(root)), mod.normcase(strip_long(path))
    sep = "\\" if win else "/"
    return p == r or p.startswith(r.rstrip(sep) + sep)


def decode_line(b):
    try:
        return b.decode("utf-8")
    except UnicodeDecodeError:
        return b.decode("cp1252", errors="replace")


def decode_log(data):
    """A chunk of a log, line by line with decode_line (one bad line doesn't garble the rest)."""
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return "\n".join(decode_line(line) for line in data.split(b"\n"))
