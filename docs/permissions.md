# Who can ask Claude for what

Anyone on the server can type in chat, so anything a player writes could be an attempt to talk Claude into something. The main protection is that each person's requests run with only the access they should have, whatever Claude decides.

## Access

| Who | What Claude can touch |
|---|---|
| You (panel or terminal) | Everything you can, except Steward's saved keys, `~/.ssh` and commands like `rm -rf` |
| Ops (in the game) | Steward's tools, server commands, and the server folder except files that decide what runs at startup (Java arguments, scripts, jars). No web unless you turn it on |
| Everyone else | Read-only lookups. No server commands, files or web |
| The crash watchdog | The same as an op, because crash reports can contain text players wrote |

- Ops are checked by account ID, not by name.
- Each run gets a one-time token that says what it may do. It can't be changed from chat or from environment variables.
- Commands like `op`, `stop` and `whitelist off` are refused for ops, also when they're hidden inside `execute ... run` or a build.
- Player text is passed to Claude as quoted information, tagged with who said it.
- Keys and passwords are removed from logs and chat messages.

## Spending limits

These are on the Settings page. Set one to 0 to turn it off.

| Setting | Default |
|---|---|
| One player, per day | $1 |
| One op, per day | $5 |
| Everything asked from the game, per day | $10 |
| One answer, player / op | $0.25 / $1 |

With a Claude plan instead of an API key, the amounts are estimates at API prices.

## Good to know

- Any program on the computer running Steward can use the panel without a password. Other devices need one.
- Ops can still run commands indirectly by editing scripts, datapacks or quest rewards. Only make people ops if you trust them.
- Claude can post links in chat, so treat them like any link from a stranger.
- Player limits go by name. With online mode off, someone could change their name to get around their own limit, but not the total.
- Keep the RCON port (25575) closed on your router. Steward never forwards it.
- The server won't start if its Java arguments load outside code (`-javaagent` and similar). If your pack needs that, turn on `allow_jvm_hooks` for that server.
