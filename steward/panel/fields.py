"""The settings the panel shows, with plain-English labels and the checks each value must pass.

server.properties fields are (key, label, kind, extra, note); kind is bool, int (extra = (min, max)),
choice (extra = options) or text. Steward's own settings use the same shape, keyed by a dotted path into
steward.json ("server.x" is the active server's own setting).
"""
import re

GAMEPLAY = [
    ("motd", "Server name in the server list", "text", None, None),
    ("difficulty", "Difficulty", "choice", ["peaceful", "easy", "normal", "hard"], "Applies at once while online"),
    ("gamemode", "Game mode for new players", "choice", ["survival", "creative", "adventure", "spectator"], None),
    ("force-gamemode", "Put everyone in that game mode when they join", "bool", None, None),
    ("hardcore", "Hardcore", "bool", None, None),
    ("pvp", "Players can hurt each other (PvP)", "bool", None, None),
    ("allow-flight", "Allow flying", "bool", None, "Keep on for modpacks: jetpacks and flying mods get kicked without it"),
    ("allow-nether", "Allow the Nether", "bool", None, None),
    ("spawn-monsters", "Monsters spawn", "bool", None, None),
    ("spawn-animals", "Animals spawn", "bool", None, None),
    ("spawn-npcs", "Villagers spawn", "bool", None, None),
    ("spawn-protection", "Spawn protection radius (blocks)", "int", (0, 1000), "0 lets everyone build at spawn"),
    ("player-idle-timeout", "Kick idle players after (minutes)", "int", (0, 1440), "0 never kicks"),
    ("enable-command-block", "Command blocks work", "bool", None, None),
]
WORLD = [
    ("view-distance", "View distance (chunks)", "int", (3, 32), "Higher looks further and costs more CPU and RAM"),
    ("simulation-distance", "Simulation distance (chunks)", "int", (3, 32),
     "How far machines, farms and mobs keep running around players"),
    ("entity-broadcast-range-percentage", "Entity visibility range (%)", "int", (10, 1000), None),
    ("max-tick-time", "Stop the server if one tick takes longer than (ms)", "int", (-1, 600000),
     "-1 turns this check off"),
    ("sync-chunk-writes", "Write chunks to disk immediately", "bool", None, "Safer, slightly slower"),
    ("level-name", "World folder", "text", None, "A new name makes a brand new world"),
    ("level-seed", "Seed for new worlds", "text", None, "Only used when a new world is created"),
    ("level-type", "World type for new worlds", "choice",
     ["minecraft:normal", "minecraft:flat", "minecraft:large_biomes", "minecraft:amplified"], None),
    ("generate-structures", "Generate structures in new worlds", "bool", None, None),
    ("max-world-size", "World border radius (blocks)", "int", (1, 29999984), None),
]
ACCESS = [
    ("max-players", "Max players", "int", (1, 500), None),
    ("white-list", "Whitelist: only listed players can join", "bool", None, "Applies at once while online"),
    ("enforce-whitelist", "Kick online players who are not on the whitelist", "bool", None, None),
    ("online-mode", "Check accounts with Mojang (online mode)", "bool", None,
     "Turning this off lets anyone join under any name"),
    ("enforce-secure-profile", "Require signed chat", "bool", None, None),
    ("hide-online-players", "Hide the player list in the server browser", "bool", None, None),
    ("server-port", "Game port", "int", (1, 65535), "Changing it means changing the router forward too"),
    ("network-compression-threshold", "Network compression threshold (bytes)", "int", (-1, 65535), None),
    ("rate-limit", "Packet rate limit (0 = off)", "int", (0, 100000), None),
]
PROP_SECTIONS = [("Gameplay", GAMEPLAY), ("World and performance", WORLD), ("Who can join", ACCESS)]
HIDDEN = {"enable-rcon", "rcon.port", "rcon.password"}   # Steward needs these exactly as they are
LIVE = {"difficulty", "white-list"}                         # applied with a command while the server runs
PROPS = {f[0]: f for _, fs in PROP_SECTIONS for f in fs}

STEWARD_SECTIONS = [
    ("Claude", [
        ("claude.model", "Claude model", "choice", ["sonnet", "opus", "haiku"],
         "Sonnet is quick and capable; Opus thinks harder and costs more; Haiku is the fastest and cheapest"),
        ("claude.effort", "How hard Claude thinks", "choice", ["low", "medium", "high"],
         "Medium is right for most things"),
        ("claude.max_parallel", "Conversations answered at the same time", "int", (1, 10), None),
    ]),
    ("Claude in the game", [
        ("bridge.enabled", "Claude answers in the game", "bool", None, None),
        ("bridge.listening", "Listening in public chat", "bool", None,
         "Off: players' chat is ignored. /claude, the panel and the watchdog still work"),
        ("bridge.wake_words", "Wake words", "list", None,
         "A chat message that starts or ends with one of these wakes Claude. Separate them with commas"),
        ("bridge.display_name", "Claude's name in chat", "text", None, None),
        ("bridge.persona", "Character", "choice", [], "How Claude chats. Same Claude underneath"),
        ("bridge.guard", "Cheat guard", "choice", ["off", "soft", "hard"],
         "Soft asks \"that'd be cheating, you sure?\" first. Hard refuses and helps the legit way"),
        ("bridge.ops_full_access", "Ops get your full access", "bool", None,
         "Off (safer): ops get Steward's tools and the server's files only. On: ops can have Claude do anything "
         "you can on this computer. Only for friends you trust completely"),
        ("bridge.ops_web", "Ops' Claude can use the web", "bool", None,
         "Off (safer): text from the internet can't steer an op's run, and server files can't be sent out. "
         "Your own runs always have the web"),
        ("bridge.watchdog_access", "Claude looks into crashes with", "choice", ["op", "owner"],
         "Op (safer): crash logs can hold players' words, so the watchdog gets an op's access. "
         "Owner: your full access"),
        ("bridge.guest_usd_per_day", "Most a player can spend a day (USD)", "money", None,
         "Counted over the last 24 hours at API prices. 0 means no limit. Never limits you"),
        ("bridge.op_usd_per_day", "Most an op can spend a day (USD)", "money", None, "0 means no limit"),
        ("bridge.game_usd_per_day", "Most the whole game can spend a day (USD)", "money", None,
         "All players and ops together. 0 means no limit"),
        ("bridge.guest_usd_per_run", "Most one player request can spend (USD)", "money", None, "0 means no limit"),
        ("bridge.op_usd_per_run", "Most one op request can spend (USD)", "money", None, "0 means no limit"),
        ("bridge.guest_max_turns", "Steps Claude may take for a player", "int", (0, 200), "0 means no limit"),
        ("bridge.op_max_turns", "Steps Claude may take for an op", "int", (0, 500), "0 means no limit"),
    ]),
    ("Schedule", [
        ("schedule.auto_restart_on_crash", "Restart the server if it crashes", "bool", None,
         "At most 3 times in 30 minutes, then Claude looks into why"),
        ("schedule.nightly_restart", "Nightly restart at", "time", None,
         "Local time, like 04:00. Leave empty for none. Skipped when nobody needs it"),
        ("schedule.warn_minutes", "Warn players before a planned restart (minutes)", "intlist", (1, 60),
         "Like 10, 5, 1"),
        ("schedule.start_at_login", "Start Steward when you log in to this computer", "bool", None, None),
        ("schedule.start_server_with_steward", "Start the server when Steward starts", "bool", None, None),
    ]),
    ("Backups", [
        ("schedule.backup_every_min", "Back up every (minutes)", "int", (0, 1440), "0 turns automatic backups off"),
        ("schedule.backup_keep_days", "Keep backups for (days)", "int", (1, 3650), None),
        ("schedule.backup_when_empty", "Also back up while nobody is on", "bool", None,
         "Nothing changes then, so this is off by default"),
    ]),
    ("Memory and Java", [
        ("server.memory_gb", "RAM for the server (GB)", "int", (0, 512), "0 picks an amount from the computer's RAM and the pack"),
        ("server.priority", "Server priority", "choice", ["normal", "above_normal", "high"],
         "Higher gives Minecraft the CPU first when the computer is busy"),
        ("server.jvm_args", "Extra Java arguments", "lines", None, "One per line, added after the pack's own. Advanced"),
        ("server.allow_jvm_hooks", "Allow Java hook arguments", "bool", None,
         "Off (safer): the server won't start if its Java arguments run other programs or load agents "
         "(like -XX:OnOutOfMemoryError or -javaagent). Turn on only if you added them yourself"),
    ]),
]
STEWARD = {f[0]: f for _, fs in STEWARD_SECTIONS for f in fs}
NEEDS_SERVER_RESTART = {"server.memory_gb", "server.jvm_args"}


def _bool(v):
    if isinstance(v, bool):
        return v
    s = str(v).strip().lower()
    if s in ("true", "1", "yes", "on"):
        return True
    if s in ("false", "0", "no", "off", ""):
        return False
    raise ValueError("must be on or off")


def check(field, value):
    """The value as it should be stored, or ValueError with a plain-English reason."""
    _, label, kind, extra, _ = field
    try:
        if kind == "bool":
            return _bool(value)
        if kind == "int":
            s = str(value).strip()
            if not re.fullmatch(r"-?\d+", s):
                raise ValueError
            n = int(s)
            if extra and not extra[0] <= n <= extra[1]:
                raise ValueError
            return n
        if kind == "money":
            s = str(value).strip().lstrip("$")
            if not re.fullmatch(r"\d+(\.\d{1,2})?", s) or float(s) > 10000:
                raise ValueError("must be an amount like 2 or 0.50, up to 10000")
            return float(s)
        if kind == "choice":
            v = str(value).strip()
            if extra and v not in extra:
                raise ValueError(f"must be one of {', '.join(extra)}")
            return v
        if kind == "time":
            v = str(value).strip()
            if v == "":
                return ""
            m = re.fullmatch(r"(\d{1,2}):(\d\d)", v)
            if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
                raise ValueError("must be a time like 04:00, or empty")
            return f"{int(m.group(1)):02d}:{m.group(2)}"
        if kind == "list":
            items = value if isinstance(value, list) else str(value).split(",")
            return [str(x).strip() for x in items if str(x).strip()]
        if kind == "intlist":
            items = value if isinstance(value, list) else re.split(r"[,\s]+", str(value))
            out = []
            for x in items:
                x = str(x).strip()
                if not x:
                    continue
                if not re.fullmatch(r"\d+", x) or (extra and not extra[0] <= int(x) <= extra[1]):
                    raise ValueError(f"must be whole numbers from {extra[0]} to {extra[1]}")
                out.append(int(x))
            return sorted(set(out), reverse=True)
        if kind == "lines":
            items = value if isinstance(value, list) else str(value).splitlines()
            return [str(x).strip() for x in items if str(x).strip()]
        v = str(value)
        if "\n" in v or "\r" in v:
            raise ValueError("must be one line")
        return v
    except ValueError as e:
        if kind == "int" and extra:
            raise ValueError(f"{label}: must be a whole number from {extra[0]} to {extra[1]}")
        raise ValueError(f"{label}: {e}" if str(e) else f"{label}: not a usable value")


def check_prop(key, value):
    """A server.properties value as the file stores it (a string), or ValueError."""
    if key in HIDDEN:
        raise ValueError(f"{key} is managed by Steward")
    if not re.fullmatch(r"[A-Za-z0-9_.\-]+", key or ""):
        raise ValueError(f"{key!r} is not a setting name")
    f = PROPS.get(key)
    if not f:
        v = str(value)
        if "\n" in v or "\r" in v:
            raise ValueError(f"{key}: must be one line")
        return v
    v = check(f, value)
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v)


def as_json(sections):
    return [{"title": t, "fields": [list(f[:2]) + [f[2], list(f[3]) if f[3] else None, f[4]] for f in fs]}
            for t, fs in sections]
