"""Windows and macOS behaviour that can be checked on any OS: command lines, shims, path comparisons, the
Windows lock (with a stand-in msvcrt), and the Startup script's encoding."""
import os
import subprocess
import sys
import textwrap

import pytest

from steward import fsutil, server
from steward.bridge import runner
from steward.control import autostart
from steward.daemon import InstanceLock, LogFollower


# ---------- paths ----------
def test_within_ignores_case_on_windows_only():
    root = r"C:\Users\Alex\Steward\servers\main"
    assert fsutil.within(root, r"c:\users\alex\STEWARD\servers\main\config\a.toml", real=False, win=True)
    assert fsutil.within(root, "C:/Users/Alex/Steward/servers/main", real=False, win=True)
    assert not fsutil.within(root, r"C:\Users\Alex\Steward\servers\main2\x", real=False, win=True)
    assert not fsutil.within(root, r"C:\Users\Alex\Steward\servers", real=False, win=True)
    assert fsutil.within(root, "\\\\?\\" + root + r"\world", real=False, win=True)       # long-path form
    assert not fsutil.within("/home/a/Steward", "/home/a/steward/x", real=False, win=False)
    assert fsutil.within("/home/a/Steward", "/home/a/Steward/x", real=False, win=False)


def test_within_follows_links_out(tmp_path):
    root, out = tmp_path / "root", tmp_path / "out"
    root.mkdir()
    out.mkdir()
    try:
        os.symlink(out, root / "link", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("no symlinks here")
    assert not fsutil.within(root, root / "link" / "x")
    assert fsutil.within(root, root / "real" / "x")


def test_long_path_prefix():
    assert fsutil.long_path(r"C:\a\b\..\c", win=True) == "\\\\?\\C:\\a\\c"
    assert fsutil.long_path(r"\\nas\share\x", win=True) == "\\\\?\\UNC\\nas\\share\\x"
    assert fsutil.long_path("\\\\?\\C:\\a", win=True) == "\\\\?\\C:\\a"
    assert fsutil.long_path("/home/a", win=False) == "/home/a"
    assert fsutil.strip_long("\\\\?\\UNC\\nas\\share") == "\\\\nas\\share"


def test_replace_retries_while_the_file_is_held(tmp_path, monkeypatch):
    calls = []
    real = os.replace

    def flaky(a, b):
        calls.append(1)
        if len(calls) < 3:
            raise PermissionError(13, "in use")
        return real(a, b)
    monkeypatch.setattr(os, "replace", flaky)
    (tmp_path / "a").write_text("x")
    fsutil.replace(str(tmp_path / "a"), str(tmp_path / "b"), tries=5, wait=0)
    assert len(calls) == 3 and (tmp_path / "b").read_text() == "x"
    calls.clear()
    (tmp_path / "a").write_text("y")
    with pytest.raises(PermissionError):
        fsutil.replace(str(tmp_path / "a"), str(tmp_path / "b"), tries=2, wait=0)


def test_log_lines_in_cp1252_are_read(tmp_path):
    assert fsutil.decode_log("caf\u00e9 ok\n".encode("utf-8")) == "caf\u00e9 ok\n"
    mixed = "<Zo\u00eb> h\u00e9llo\n".encode("cp1252") + "<Ana> \u00f1\n".encode("utf-8")
    assert fsutil.decode_log(mixed).splitlines() == ["<Zo\u00eb> h\u00e9llo", "<Ana> \u00f1"]
    log = tmp_path / "latest.log"
    log.write_bytes(b"")
    f = LogFollower(str(log))
    f.poll()
    with open(log, "ab") as fh:
        fh.write("[Server thread/INFO]: <J\u00fcrgen> gr\u00fc\u00df dich\n".encode("cp1252"))
    assert f.poll() == ["[Server thread/INFO]: <J\u00fcrgen> gr\u00fc\u00df dich"]


# ---------- the Windows lock, with msvcrt played by byte-range POSIX locks ----------
FAKE_MSVCRT = textwrap.dedent('''
    import fcntl, os
    LK_UNLCK, LK_NBLCK = 0, 2
    calls = []
    def locking(fd, mode, n):
        pos = os.lseek(fd, 0, os.SEEK_CUR)
        calls.append((pos, mode))
        op = fcntl.LOCK_UN if mode == LK_UNLCK else fcntl.LOCK_EX | fcntl.LOCK_NB
        try:
            fcntl.lockf(fd, op, n, pos, os.SEEK_SET)
        except BlockingIOError as e:
            raise PermissionError(13, "locked") from e
''')


@pytest.mark.skipif(sys.platform.startswith("win"), reason="stands in for msvcrt with fcntl")
def test_windows_lock_leaves_the_pid_readable(tmp_path, monkeypatch):
    fake = tmp_path / "fake_msvcrt.py"
    fake.write_text(FAKE_MSVCRT)
    # loaded under the name msvcrt only after subprocess is imported (subprocess takes msvcrt to mean Windows)
    load = ("import importlib.util, sys; import steward.daemon; "
            f"spec = importlib.util.spec_from_file_location('msvcrt', {str(fake)!r}); "
            "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); sys.modules['msvcrt'] = m; ")
    exec(load, {})
    path = str(tmp_path / "steward.pid")
    try:
        a = InstanceLock(path, win=True)
        assert a.acquire()
        # Windows locks are mandatory: the locked byte is far past the pid, so other processes can read it
        assert sys.modules["msvcrt"].calls == [(InstanceLock.WIN_LOCK_AT, 2)]
        # checked from other processes: a POSIX lock (the stand-in) goes when this process closes any handle
        pkg = os.path.dirname(os.path.dirname(server.__file__))
        env = dict(os.environ, PYTHONPATH=pkg)
        take = load + f"sys.exit(0 if steward.daemon.InstanceLock({path!r}, win=True).acquire() else 3)"
        read = load + f"sys.exit(0 if steward.daemon.InstanceLock({path!r}, win=True).holder() == {os.getpid()} else 4)"
        assert subprocess.run([sys.executable, "-c", take], env=env).returncode == 3
        assert subprocess.run([sys.executable, "-c", read], env=env).returncode == 0   # the pid stays readable
        a.release()
        assert subprocess.run([sys.executable, "-c", take], env=env).returncode == 0
    finally:
        sys.modules.pop("msvcrt", None)


# ---------- starting processes ----------
def test_detached_start_falls_back_without_breakaway():
    calls = []

    def popen(args, **kw):
        calls.append(kw)
        if kw.get("creationflags", 0) & server.BREAKAWAY:
            raise PermissionError(5, "Access is denied")      # a job that doesn't allow breakaway
        return "proc"
    assert server.popen_detached(["java"], win=True, popen=popen, cwd="x") == "proc"
    assert calls[0]["creationflags"] & server.BREAKAWAY
    assert calls[1]["creationflags"] == server.NO_WINDOW | server.NEW_GROUP and calls[1]["cwd"] == "x"
    calls.clear()
    server.popen_detached(["java"], win=False, popen=popen)
    assert calls == [{"start_new_session": True}]


NPM_SHIM = (
    "@ECHO off\r\nGOTO start\r\n:find_dp0\r\nSET dp0=%~dp0\r\nEXIT /b\r\n:start\r\nSETLOCAL\r\nCALL :find_dp0\r\n\r\n"
    'IF EXIST "%dp0%\\node.exe" (\r\n  SET "_prog=%dp0%\\node.exe"\r\n) ELSE (\r\n  SET "_prog=node"\r\n'
    "  SET PATHEXT=%PATHEXT:;.JS;=;%\r\n)\r\n\r\n"
    'endLocal & goto #_undefined_# 2>NUL || title %COMSPEC% & "%_prog%"  '
    '"%dp0%\\node_modules\\@anthropic-ai\\claude-code\\cli.js" %*\r\n')


def test_npm_claude_cmd_runs_its_script_directly(tmp_path, monkeypatch):
    npm = tmp_path / "npm"
    pkg = npm / "node_modules" / "@anthropic-ai" / "claude-code"
    pkg.mkdir(parents=True)
    (pkg / "cli.js").write_text("// cli")
    (npm / "claude.cmd").write_text(NPM_SHIM)
    monkeypatch.setattr(runner.shutil, "which", lambda name: "/opt/node/node" if name == "node" else None)
    cli = os.path.join(str(npm), "node_modules", "@anthropic-ai", "claude-code", "cli.js")
    assert runner.launch_argv(str(npm / "claude.cmd"), win=True) == ["/opt/node/node", cli]
    (npm / "node.exe").write_text("")
    assert runner.launch_argv(str(npm / "claude.cmd"), win=True) == [str(npm / "node.exe"), cli]
    assert runner.launch_argv(str(npm / "claude.cmd"), win=False) == [str(npm / "claude.cmd")]
    assert runner.launch_argv(r"C:\Users\a\.local\bin\claude.exe", win=True) == [r"C:\Users\a\.local\bin\claude.exe"]
    (npm / "odd.cmd").write_text("@echo hi\r\n")
    assert runner.launch_argv(str(npm / "odd.cmd"), win=True) == [str(npm / "odd.cmd")]


def test_windows_launchers_for_git_bash_and_cmd(tmp_path):
    pydir = tmp_path / "py"
    pydir.mkdir()
    (pydir / "python.exe").write_text("")
    (pydir / "pythonw.exe").write_text("")
    assert runner.console_python(str(pydir / "pythonw.exe")) == str(pydir / "python.exe")
    assert runner.console_python(str(pydir / "python.exe")) == str(pydir / "python.exe")
    win_py = r"C:\Users\Alex\Steward\runtime\python\pythonw.exe"
    bin_dir = tmp_path / "bin"
    runner.write_launchers(str(bin_dir), py=win_py, win=True)
    cmd = (bin_dir / "steward.cmd").read_bytes()
    sh = (bin_dir / "steward").read_bytes()
    assert cmd == b'@"C:\\Users\\Alex\\Steward\\runtime\\python\\pythonw.exe" -P -m steward %*\r\n'
    assert sh == b'#!/bin/sh\nexec "C:/Users/Alex/Steward/runtime/python/pythonw.exe" -P -m steward "$@"\n'


def test_cmd_paths_outside_ascii_go_through_a_variable():
    env = {"USERPROFILE": "C:\\Users\\Jos\u00e9"}
    assert runner.cmd_quote_path("C:\\Users\\Jos\u00e9\\Steward\\python.exe", env) == \
        "%USERPROFILE%\\Steward\\python.exe"
    assert runner.cmd_quote_path("C:\\100%\\python.exe", env) == "C:\\100%%\\python.exe"


# ---------- start at login ----------
def test_startup_script_stays_ascii_for_any_user_name(home, monkeypatch, tmp_path):
    monkeypatch.setenv("STEWARD_AUTOSTART_DIR", str(tmp_path / "auto"))
    monkeypatch.setenv("STEWARD_AUTOSTART_OS", "windows")
    assert autostart.vbs_string('a"b') == '"a""b"'
    assert autostart.vbs_string("Jos\u00e9") == '"Jos" & ChrW(233)'
    assert autostart.vbs_string("\U0001F600") == "ChrW(55357) & ChrW(56832)"
    assert autostart.vbs_string("") == '""'
    monkeypatch.setenv("STEWARD_HOME", str(tmp_path / "J\u00f6rg"))
    text = autostart.content("windows")
    assert text.isascii() and "ChrW(246)" in text and "-P -m steward run" in text


def test_login_path_has_the_usual_install_places():
    p = autostart.login_path("/Users/a/Steward/runtime/python/bin/python3", current="/usr/bin:/custom/bin")
    parts = p.split(":")
    assert parts[0] == "/Users/a/Steward/runtime/python/bin"
    assert "/opt/homebrew/bin" in parts and "/custom/bin" in parts and parts.count("/usr/bin") == 1
