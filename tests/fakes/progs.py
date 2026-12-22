"""Fake programs for the tests: Python source that runs as a command called `name`, the way the real program
would be started.

On Linux and macOS that is a #! script. On Windows a #! script can't be run at all (CreateProcess says "not a
valid Win32 application"), and the real claude and java are .exe files, so the fake is one too: pip's own
console-script launcher (t64.exe, the one every `pip install` puts in Scripts/) with the source zipped on as
__main__.py, exactly what pip makes for a console script. The launcher runs this Python as its child and passes
standard input, output, the exit code and a kill (its job object) through.
"""
import io
import os
import platform
import stat
import sys
import zipfile


def make_program(folder, name, source, python=None):
    """Writes the fake and returns its path (`name` on Linux and macOS, `name.exe` on Windows)."""
    python = python or sys.executable
    os.makedirs(folder, exist_ok=True)
    if os.name != "nt":
        path = os.path.join(folder, name)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(f"#!{python}\n" + source)
        os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        return path
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("__main__.py", source)
    shebang = f'#!"{python}"\n' if " " in python else f"#!{python}\n"
    path = os.path.join(folder, name + ".exe")
    with open(path, "wb") as f:
        f.write(_launcher() + shebang.encode("utf-8") + buf.getvalue())
    return path


def _launcher():
    from pip._vendor import distlib
    arm = platform.machine().lower() in ("arm64", "aarch64")
    with open(os.path.join(os.path.dirname(distlib.__file__), "t64-arm.exe" if arm else "t64.exe"), "rb") as f:
        return f.read()
