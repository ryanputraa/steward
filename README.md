# Steward

Host a Minecraft server on your spare laptop, with Claude in the game chat.

> Built from the setup that runs my own All the Mods 10 server, with around 430 mods on a Windows laptop. The full story is in [the write-up](https://www.ryanbudianto.com/projects/games/steward).
>
> **Current version: 0.1.0-alpha.** See [Known limitations](#known-limitations).

---

## Why this exists

I run an All the Mods 10 server for my friends off a Windows laptop. It's looked after by a pile of scripts I built up along the way: they bring it back when it crashes, back up the world, work out what's causing lag, and let Claude answer questions in chat, because nobody remembers how to make anything in a pack with hundreds of mods.

Those scripts still run my server, but they only work on my machine, with my paths and settings all over them. Steward is that setup rebuilt for other computers and other modpacks.

---

## What it does

- **Keeps the server running** - safe start, stop and restart, crash recovery, a nightly restart, and restarts that wait until nobody is online
- **Backs up the world** - every hour while people are playing, only copying what changed
- **Control panel** - a web page on your computer (and your phone, with a password) for status, settings, players, files, console and backups
- **Claude in the game chat** - say "Claude, how do I make a jetpack?" and it answers from the pack's real recipes, guide books and quests
- **Knows the world** - it indexes machines and chests, so you and your ops can ask where something is
- **Builds things** - ops can ask for a build and undo it if it's ugly
- **Looks into crashes and lag** - Claude reads the crash report or the lag recording and says which mod or machine is the problem
- **Lets friends in** - port forwarding, dynamic DNS and an HTTPS certificate, all off until you turn them on

Claude is optional. Without it you still get the panel, backups and restarts.

---

## Getting started

You need:

- Python 3.11 or newer
- [Claude Code](https://claude.com/claude-code), logged in, or an API key (only for the Claude parts)
- [Git for Windows](https://git-scm.com/downloads/win) if you're on Windows, because Claude Code uses it
- 8 GB of RAM for a small pack, 16 GB or more for a big one

```bash
git clone https://github.com/ryanputraa/steward
cd steward
pip install .
steward panel
```

The panel opens on a setup page: connect Claude, pick a modpack from Modrinth or CurseForge (or a plain server), read and accept the Minecraft EULA, install, start. The longer version is in [docs/setup-windows.md](docs/setup-windows.md), and [docs/troubleshooting.md](docs/troubleshooting.md) covers what can go wrong.

Everything is kept in one `Steward` folder in your home folder. Set `STEWARD_HOME` to move it.

---

## Who can ask Claude for what

Letting an AI run commands on a server that strangers can type into needs some care, so what Claude can touch depends on who's asking.

| Who | What Claude can do for them |
|---|---|
| You, from the panel | Everything, apart from reading Steward's saved keys and a few destructive commands |
| Ops, in the game | Server commands and server files, but not the files that decide what runs at startup |
| Everyone else | Look things up. No commands, no files, no web |

There are daily spending limits per player and for the whole server. Every command and file change is logged, and file changes can be undone. The details are in [docs/permissions.md](docs/permissions.md).

---

## How it's built

- **Python**, mostly the standard library. One background process runs the panel, the scheduler, the crash watchdog and the chat bridge.
- **Claude Code** in headless mode (`claude -p`), using your own login or API key.
- **RCON** to talk to the server. Connections are closed after every batch, because an open one stops the server from shutting down.
- **Plain search** for pack knowledge (BM25F, stemming and spelling correction). No vector database.
- **A small companion mod** in [mod/](mod/) for NeoForge and Fabric 1.21.1. It adds a private `/claude` command and exports the live recipes. It's optional.

```
steward/   the Python package
mod/       the companion mod
docs/      setup, troubleshooting, permissions
tests/     tests, with a fake Minecraft server and a fake claude
```

---

## Tests

```bash
pip install -e ".[test]"
pytest
```

388 tests, including one that starts Steward and answers a chat question in a fake game. They run on Windows and Linux.

---

## Known limitations

- The companion mod compiles but hasn't been loaded on a server. Steward doesn't install it for you, so you build it and drop it into `mods/` yourself.
- macOS is untested.
- NeoForge packs for Minecraft 1.20.1 can't be installed yet.
- Claude costs money or uses up your plan. The limits are settings, so check them before you invite people.

---

## License

MIT. Not affiliated with Mojang, Microsoft or Anthropic. Steward doesn't include Minecraft or any mods; they're downloaded from their official sites.
