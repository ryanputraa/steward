"""First-run setup in a terminal, and the install commands.

    steward setup                                   the setup wizard in the terminal (the panel has the same one)
    steward setup --panel                           open the panel's setup wizard instead
    steward install pack modrinth SLUG [VERSION]    a modpack (VERSION: a version id or number; newest if left out)
    steward install pack curseforge ID [FILE_ID]
    steward install loader LOADER MC [VERSION]      vanilla, fabric, quilt, neoforge, forge or paper
    steward install java MAJOR                      Temurin Java into Steward's runtime folder
    steward install claude                          Claude Code, with Anthropic's official installer
    steward install curseforge-key                  save your own CurseForge API key (asked for, not on the command line)
    steward install eula                            read and accept the Minecraft EULA for the active server
"""
import getpass
import importlib
import time

from steward import config, detect
from steward.install.net import UserError


def _say(msg=""):
    print(msg, flush=True)


def _ask(prompt, default=""):
    try:
        ans = input(f"{prompt}{f' [{default}]' if default else ''}: ").strip()
    except EOFError:
        ans = ""
    return ans or default


def _yes(prompt, default=False):
    ans = _ask(prompt + (" (Y/n)" if default else " (y/N)")).lower()
    return default if not ans else ans in ("y", "yes")


def _choose(prompt, options, default=1):
    """options: list of labels. Returns the 0-based index picked."""
    for i, label in enumerate(options, 1):
        _say(f"  {i:>2}. {label}")
    while True:
        ans = _ask(prompt, str(default))
        if ans.isdigit() and 1 <= int(ans) <= len(options):
            return int(ans) - 1
        _say(f"  Type a number from 1 to {len(options)}.")


def follow(job_id):
    """Prints a job's progress until it ends. Returns its final status."""
    from steward.install import jobs
    shown, last_pct = 0, -1
    while True:
        st = jobs.status(job_id)
        log = st.get("log") or []
        for line in log[shown:]:
            _say("  " + line)
        shown = len(log)
        pct = int((st.get("progress") or 0) * 100)
        if st["state"] == "running" and pct >= last_pct + 10:
            _say(f"  ... {pct}%")
            last_pct = pct
        if st["state"] != "running":
            _say()
            _say(("Done: " if st["state"] == "done" else "It didn't work: ") + (st.get("step") or ""))
            return st
        time.sleep(0.5)


def run_job(kind, spec):
    from steward.install import jobs
    st = follow(jobs.start(kind, spec))
    return st["state"] == "done"


# ---------- steward install ----------
def install_cli(args):
    if not args or args[0] in ("-h", "--help", "help"):
        _say(__doc__)
        return 0 if args else 2
    what, rest = args[0], args[1:]
    try:
        if what == "pack" and len(rest) >= 2:
            source, pid = rest[0], rest[1]
            version = _pick_version(source, pid, rest[2] if len(rest) > 2 else "")
            return 0 if run_job("pack", {"source": source, "id": pid, "version": version}) else 1
        if what == "loader" and len(rest) >= 2:
            return 0 if run_job("loader", {"loader": rest[0], "mc_version": rest[1],
                                           "loader_version": rest[2] if len(rest) > 2 else ""}) else 1
        if what == "java" and rest:
            return 0 if run_job("java", {"major": rest[0]}) else 1
        if what == "claude":
            return 0 if run_job("claude", {}) else 1
        if what == "curseforge-key":
            from steward.install import packs
            packs.set_curseforge_key(getpass.getpass("CurseForge API key (from console.curseforge.com): "))
            _say("Saved in Steward's secrets folder.")
            return 0
        if what == "eula":
            return 0 if eula_step(config.instance()) else 1
    except UserError as e:
        _say(str(e))
        return 1
    _say(__doc__)
    return 2


def _pick_version(source, pid, want):
    """A version id from a version id, number or name; the newest when want is empty."""
    if not want:
        return ""
    from steward.install import packs
    for v in packs.versions(source, pid):
        if want in (v["id"], v.get("version_number"), v["name"]):
            return v["id"]
    raise UserError(f"{pid} has no version {want}.")


# ---------- steward setup ----------
def main(args):
    args = list(args or [])
    if "--panel" in args:
        return importlib.import_module("steward.panel.window").main(["--setup"])
    if args and args[0] in ("-h", "--help"):
        _say(__doc__)
        return 0
    _say("Steward setup. Press Ctrl+C to stop at any time; what's done stays done.\n")
    try:
        claude_step()
        spec = server_step()
        if spec is None:
            _say("\nNo server picked. Run  steward setup  again when you're ready.")
            return 0
        from steward.install import jobs
        name, folder = jobs.target(spec.get("_slug") or "server")
        inst = config.Instance(name=name)
        inst.server_dir = folder
        if not eula_step(inst):
            _say("\nThe server can't run until the EULA is accepted. Nothing was installed.")
            return 1
        kind = spec.pop("_kind")
        spec.pop("_slug", None)
        _say(f"\nInstalling into {folder}. This downloads a lot for a big modpack; it can take a while.\n")
        if not run_job(kind, spec):
            return 1
        start_step()
    except KeyboardInterrupt:
        _say("\nStopped.")
        return 130
    except UserError as e:
        _say(f"\n{e}")
        return 1
    _say("\nAll set. Open the control panel with  steward panel  to talk to Claude and manage the server.")
    _say("The server only lets in players on its whitelist, you included: add names on the panel's Players page.")
    return 0


def claude_step():
    from steward.install import claude_setup
    _say("1. Claude")
    st = claude_setup.status()
    if not st["installed"]:
        _say("Claude Code (Anthropic's command-line Claude) isn't installed. Steward uses it as its brain.")
        if _yes("Install it now with Anthropic's official installer?"):
            run_job("claude", {})
            st = claude_setup.status()
        else:
            _say("Skipped. The server runs without Claude; install it later with  steward install claude.\n")
            return
    _say(f"Claude Code {st['version']} at {st['path']}.")
    if st.get("git_help"):
        _say(st["git_help"])
    if st["api_key_set"]:
        _say("An API key is saved and is used.")
    elif st["logged_in"]:
        _say("You're logged in with your Claude account.")
    else:
        i = _choose("Use your Claude account or an API key?", ["My Claude account (log in once in a terminal)",
                                                                 "An API key from the Claude Console", "Later"])
        if i == 0:
            _say("\n" + claude_setup.login_help() + "\n")
            _ask("Press Enter once you've logged in")
        elif i == 1:
            key = getpass.getpass("Paste the API key (it isn't shown): ").strip()
            if key:
                claude_setup.set_api_key(key)
                _say("Saved in Steward's secrets folder.")
        else:
            return
    if _yes("Check that Claude answers?", True):
        r = claude_setup.check()
        _say(r["detail"])
    _say()


def server_step():
    from steward.install import loaders, packs
    _say("2. What to run")
    i = _choose("Pick", ["A modpack from Modrinth or CurseForge", "A plain server (vanilla or a loader)", "Skip"])
    if i == 2:
        return None
    if i == 0:
        source = ["modrinth", "curseforge"][_choose("Where from?", ["Modrinth", "CurseForge (needs your own API key)"])]
        if source == "curseforge" and not packs.curseforge_key():
            _say("CurseForge needs an API key of your own: get one at https://console.curseforge.com")
            packs.set_curseforge_key(getpass.getpass("CurseForge API key: "))
        while True:
            q = _ask("Search for a modpack")
            results = packs.search(source, q, limit=10)
            if results:
                break
            _say("Nothing found. Try other words.")
        p = results[_choose("Which one?", [f"{r['title']}  ({', '.join(r['loaders'])}"
                                           f"{' ' + r['mc_versions'][-1] if r['mc_versions'] else ''})" for r in results])]
        vs = packs.versions(source, p["id"])[:15]
        if not vs:
            raise UserError("That modpack has no versions.")
        v = vs[_choose("Which version? (newest first)", [f"{x['name']}  Minecraft {', '.join(x['mc_versions'])}"
                                                         for x in vs])]
        return {"_kind": "pack", "_slug": p.get("slug") or p["id"], "source": source, "id": p["id"], "version": v["id"]}
    lo = loaders.LOADERS[_choose("Which loader?", ["Vanilla", "Fabric", "Quilt", "NeoForge", "Forge", "Paper"])]
    mcs = loaders.mc_versions(lo)
    if not mcs:
        raise UserError(f"No Minecraft versions found for {lo}.")
    mc = _ask(f"Minecraft version (newest is {mcs[0]})", mcs[0])
    lv = ""
    if lo != "vanilla":
        lvs = loaders.loader_versions(lo, mc)
        if not lvs:
            raise UserError(f"There's no {lo} for Minecraft {mc}.")
        lv = _ask(f"{lo} version", lvs[0])
    _say(f"Java {detect.java_major_for(mc)} will be installed for it.")
    return {"_kind": "loader", "_slug": f"{lo}-{mc}", "loader": lo, "mc_version": mc, "loader_version": lv}


def eula_step(inst):
    from steward.install import eula
    _say("\n3. The Minecraft EULA")
    if eula.accepted(inst):
        _say("Already accepted for this server.")
        return True
    _say("Every Minecraft server has to agree to Mojang's End User License Agreement. Steward doesn't agree to it")
    _say(f"for you. Read it here: {eula.EULA_URL}")
    for _ in range(3):
        ans = _ask('Type "I accept" to accept it, or press Enter to stop').strip().lower().strip('".')
        if ans == "i accept":
            eula.accept(inst)
            _say("Accepted.")
            return True
        if not ans:
            return False
        _say('Type the two words  I accept  to accept the EULA, or press Enter to stop here.')
    return False


def start_step():
    if not _yes("\nStart the server now? The first start makes the world and takes a few minutes", True):
        _say("Start it later with  steward start  (or Start in the control panel).")
        return
    try:
        commands = importlib.import_module("steward.control.commands")
        _say(commands.start_server())
    except Exception as e:      # noqa: BLE001 - server control is another part of Steward
        _say(f"Couldn't start it from here ({e}). Use  steward start.")
