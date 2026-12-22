"""The steward command.

    steward run                 the background process: server supervisor, watchdog, scheduler, bridge, panel
    steward start | stop        start the server, or stop it safely (warn, save, stop)
    steward restart [SECONDS]   restart safely, warning players first (default 30 s; none when nobody is on)
    steward status              what's running, who's online, Claude's state
    steward panel               open the control panel window (starts Steward first if it isn't running)
    steward quit [--restart]    stop Steward's background process, or restart it (the server keeps running)
    steward setup               first-run setup in the terminal (--panel opens the panel's setup wizard)
    steward ask "message"       ask Claude from the terminal, as the owner (same conversation as the panel)

Tools (Claude runs these; they print plain text and answer in about a second): see TOOLS below.
"""
import importlib
import os
import sys

# name -> (module, one line). Every tool module has main(args) -> exit code and a docstring with its usage.
TOOLS = {
    "rcon": ("steward.rcon", "run server commands (logged with who asked)"),
    "chat": ("steward.chat", "post a message in the game chat"),
    "memory": ("steward.memory", "long-term notes for this conversation or the whole server"),
    "lookup": ("steward.knowledge.lookup", "everything about one item: ids, recipes, uses, guides"),
    "modinfo": ("steward.knowledge.modinfo", "the pack's mods, guide books, manuals and quest book, searchable"),
    "recipes": ("steward.knowledge.recipes", "this pack's real recipes and tags"),
    "loot": ("steward.knowledge.loot", "where items come from: loot tables, mob drops, ores"),
    "quests": ("steward.knowledge.quests", "the quest book and each player's progress"),
    "knowledge": ("steward.knowledge.build", "build or rebuild the pack knowledge"),
    "source": ("steward.sources.search", "search the mods' decompiled code and data files"),
    "decompile": ("steward.sources.decompile", "decompile the pack's mods for source search (background)"),
    "world": ("steward.world.world", "the saved world: machines, chests, what they hold, bases"),
    "players": ("steward.world.players", "players, online or not: where, inventory, stats"),
    "mc": ("steward.world.mc", "live player position and inventory"),
    "build": ("steward.builder", "place blocks from a plan, with undo"),
    "restart": ("steward.control.restart", "restart the server safely"),
    "plan": ("steward.control.plan", "the nightly restart, delays, and 'restart needed'"),
    "queue": ("steward.control.queue", "commands to run the next time nobody is online"),
    "backup": ("steward.control.backup", "incremental backups: make, list, restore"),
    "changes": ("steward.journal", "what Claude changed in the server's files, and undo"),
    "chatlog": ("steward.chatlog", "search everything said in the game chat"),
    "actions": ("steward.actions_cli", "the log of server commands run, with who asked"),
    "lag": ("steward.diag.lookback", "what the server was doing during lag (flight recorder)"),
    "patch": ("steward.modpatch", "staged mod patches with automatic rollback"),
    "hosting": ("steward.hosting", "port forward, dynamic DNS, the panel certificate, firewall"),
}

COMMANDS = {
    "run": ("steward.daemon", "main"),
    "quit": ("steward.daemon", "quit_main"),
    "start": ("steward.control.commands", "start"),
    "stop": ("steward.control.commands", "stop"),
    "status": ("steward.control.commands", "status"),
    "panel": ("steward.panel.window", "main"),
    "setup": ("steward.install.setup", "main"),
    "install": ("steward.install.setup", "install_cli"),
    "ask": ("steward.bridge.ask", "main"),
    "settings": ("steward.control.commands", "settings"),
}


def usage():
    lines = [__doc__.split("Tools (")[0].rstrip(), "", "Tools (Claude runs these; run one with no arguments for its usage):"]
    lines += ["    steward %-10s %s" % (k, v[1]) for k, v in TOOLS.items()]
    return "\n".join(lines)


def _owner():
    try:
        from steward import config
        return config.owner_name()
    except Exception:
        return "the owner"


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(usage())
        return 0
    name, args = argv[0], argv[1:]
    # who is asking comes from the run file the bridge wrote, never from what the command line set (runctx)
    from steward import runctx
    ctx = runctx.current()
    runctx.export(ctx)
    if ctx.source == "invalid":
        os.environ.update(STEWARD_ROLE="guest", STEWARD_ASKER="", STEWARD_THREAD="", STEWARD_REPLY_TO="#none")
    why = runctx.refusal(ctx, name, args)
    if why:
        print("Not allowed: " + why.format(owner=_owner()))
        return 3
    if name in ("-V", "--version", "version"):
        from steward import __version__
        print(__version__)
        return 0
    if name in TOOLS:
        mod = importlib.import_module(TOOLS[name][0])
        return mod.main(args) or 0
    if name in COMMANDS:
        mod_name, fn = COMMANDS[name]
        return getattr(importlib.import_module(mod_name), fn)(args) or 0
    print(f"Unknown command: {name}\n")
    print(usage())
    return 2


if __name__ == "__main__":
    sys.exit(main())
