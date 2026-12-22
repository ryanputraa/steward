"""Opens the control panel as its own window: `steward panel`.

Edge (Windows) or Chrome/Chromium (any system) in app mode, with a profile of its own under
Steward/runtime/panel-window so it doesn't mix with the user's browsing; the default browser otherwise. If the panel
isn't answering, Steward's background process (steward run) is started first.
"""
import glob
import os
import shutil
import subprocess
import sys
import time
import webbrowser

from steward import config

DETACHED = 0x00000008 | 0x00000200 | 0x08000000      # detached, new process group, no window


def url():
    return f"http://127.0.0.1:{config.get('panel.port')}/"


def answering(timeout=1.0):
    from steward.panel.server import answering as up
    return up(timeout=timeout)


def start_background():
    """Starts `steward run` detached from this process, so closing the window doesn't stop it."""
    os.makedirs(config.logs_dir(), exist_ok=True)
    os.makedirs(config.home(), exist_ok=True)
    exe = sys.executable
    if config.is_windows() and os.path.basename(exe).lower() == "python.exe":
        w = os.path.join(os.path.dirname(exe), "pythonw.exe")
        exe = w if os.path.exists(w) else exe
    from steward import server
    with open(os.path.join(config.logs_dir(), "steward-run.out"), "ab") as out:
        # -P: the working folder never stands in for the steward package
        return server.popen_detached([exe, "-P", "-m", "steward", "run"], win=config.is_windows(),
                                     stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT, close_fds=True,
                                     cwd=config.home())


def wait_for_panel(seconds=20.0):
    end = time.time() + seconds
    while time.time() < end:
        if answering(0.5):
            return True
        time.sleep(0.25)
    return False


def find_browser():
    """An app-mode capable browser: Edge first on Windows, then Chrome or Chromium."""
    cands = []
    if config.is_windows():
        roots = [os.environ.get(k) for k in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
        for r in filter(None, roots):
            cands += [os.path.join(r, "Microsoft", "Edge", "Application", "msedge.exe"),
                      os.path.join(r, "Google", "Chrome", "Application", "chrome.exe"),
                      os.path.join(r, "Chromium", "Application", "chrome.exe")]
    elif config.is_mac():
        for app in ("Google Chrome", "Microsoft Edge", "Chromium", "Brave Browser"):
            cands += [f"/Applications/{app}.app/Contents/MacOS/{app}",
                      os.path.expanduser(f"~/Applications/{app}.app/Contents/MacOS/{app}")]
    else:
        for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge",
                     "microsoft-edge-stable", "brave-browser"):
            p = shutil.which(name)
            if p:
                cands.append(p)
        cands += glob.glob("/snap/bin/chromium")
    for c in cands:
        if c and os.path.exists(c):
            return c
    return None


def open_window(target=None):
    target = target or url()
    browser = find_browser()
    if browser:
        profile = os.path.join(config.runtime_dir(), "panel-window")
        os.makedirs(profile, exist_ok=True)
        args = [browser, f"--app={target}", f"--user-data-dir={profile}", "--window-size=1280,860",
                "--no-first-run", "--no-default-browser-check"]
        kw = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
        if config.is_windows():
            kw["creationflags"] = DETACHED
        else:
            kw["start_new_session"] = True
        try:
            subprocess.Popen(args, **kw)
            return "window"
        except OSError:
            pass
    webbrowser.open(target)
    return "browser"


def main(args=None):
    args = list(args or [])
    if not answering():
        print("Starting Steward in the background...")
        start_background()
        if not wait_for_panel(20):
            print("Steward didn't answer within 20 seconds. Its output is in "
                  f"{os.path.join(config.logs_dir(), 'steward-run.out')}")
            return 1
    target = url() + ("#setup" if "--setup" in args else "")
    how = open_window(target)
    if how == "browser":
        print(f"Opened the panel in your browser: {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
