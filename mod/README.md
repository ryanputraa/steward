# Companion mod

An optional server-side mod for Minecraft 1.21.1, on NeoForge and Fabric. Players don't need it.

It compiles for both loaders, but it hasn't been loaded on a real server yet.

## What it adds

- **`/claude <message>`** - ask Claude privately. Only you see the answer.
- **`/claude status`, `stop`, `forget`** - see what Claude is doing, stop it, or clear your conversation.
- **`/claude persona`, `listen`, `guard`** - ops only: change Claude's character, turn chat listening on or off, set the cheat guard.
- **`/steward ping`** - ops only: check that the mod is loaded.
- **Data exports** - after every start and `/reload`, it writes the server's live recipes, tags, items and blocks to `steward/dumps/`. Without it, Steward reads recipes from the mod files, which misses anything the pack's scripts changed.

## Building

Needs Java 21 and Gradle 8.12 or newer.

```bash
cd mod
gradle build
```

The jars end up in `neoforge/build/libs/` and `fabric/build/libs/`. Put the one for your loader in the server's `mods` folder. On Fabric, the server also needs Fabric API.

## How it talks to Steward

The mod never runs commands or contacts the internet. Each `/claude` request becomes a small JSON file in `steward/inbox/` inside the server folder, and Steward picks it up from there. Files are written under a temporary name and then renamed, so Steward never reads half of one.

`common/` holds the shared code, and `neoforge/` and `fabric/` hold the parts each loader needs.
