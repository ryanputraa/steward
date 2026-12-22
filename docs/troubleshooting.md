# Troubleshooting

Start with the **Status** page in the control panel. It shows whether the server is running, who's online, and
Claude's state, with the last thing that went wrong and how to fix it.

You can also ask Claude on the **Claude** page: "why won't the server start?" or "check today's log" often finds
the answer faster than this page.

Where Steward keeps things (on Windows, `C:\Users\<you>\Steward`):

| What | Where |
| --- | --- |
| Settings | `Steward\steward.json` |
| Your server and world | `Steward\servers\<name>` |
| Backups | `Steward\backups` |
| Steward's own logs | `Steward\logs` (`steward.log`, `bridge.log` for Claude, `steward-run.out`) |
| The server's log | `Steward\servers\<name>\logs\latest.log`, also on the **Console** page |
| Crash reports | `Steward\servers\<name>\crash-reports` |

## Installing

### "steward" is not recognized

Python's `Scripts` folder isn't on your PATH. Run `python -m steward panel` instead, or reinstall Python with **Add python.exe to PATH** ticked.

### The panel doesn't open

1. Open a new PowerShell and type `steward panel`.
2. If it says "Steward didn't answer within 20 seconds", the reason is at the end of
   `Steward\logs\steward-run.out`. Ask for help with that file.
3. If a page says **Steward isn't running**, run `steward panel`; that starts it.
4. If no window appears but no error either, open <http://127.0.0.1:8765/> in your browser. (The window is
   Microsoft Edge in app mode; without Edge or Chrome, Steward opens your default browser.)

## Claude

### "Claude Code on Windows needs Git for Windows"

Install Git for Windows from <https://git-scm.com/downloads/win> (the defaults are fine), then click **Check that
Claude works** on the Setup page again.

### "Claude Code isn't logged in (or the API key was refused)"

- **With an API key:** check that you copied the whole key, and that the Claude Console account has credit
  (<https://console.anthropic.com>, Billing). Paste the key again under **Setup**, **Claude**, **An API key**.
- **With your Claude account:** log in again: open PowerShell, type `claude`, follow the steps, then type
  `/exit`. Then click **Check that Claude works**.

If you have both an API key saved and an account login, the API key is used. Remove the key under **Setup**,
**Claude** to use your account.

### "Hit the Claude usage limit"

Your plan's limit was reached, or the API key's account ran out of credit. A plan limit resets after a while;
an API key needs more credit in the Claude Console. The **Costs** page shows what each answer cost.

### Claude doesn't answer in the game

- Start or end the message with the wake word: "Claude, ..." or "..., claude". A message with "claude" in the
  middle doesn't wake it.
- On **Settings**, check that **Claude answers in the game** and **Listening in public chat** are on, and what the
  **Wake words** are.
- Look at the **Status** page for Claude's state and the last error.
- Players who aren't ops can ask about 20 questions an hour and 120 a day. Ops get 60 an hour.
- `/claude` (the private chat) only works with the Steward companion mod in the server's `mods` folder.

### Claude answers, but won't do what a player asks

That's on purpose. Players who aren't ops get answers only: Claude won't change the server or hand out items for
them. Make a trusted player an op on the **Players** page. With the **Cheat guard** (on **Settings**) set to soft
or hard, Claude also asks first or refuses when something looks like cheating.

### "Claude's worker stopped"

Open **Hosting** and click **Restart Steward** (or run `steward quit --restart`). The Minecraft server keeps
running. If it happens again, `Steward\logs\bridge.log` says why.

## Installing a modpack fails

- **"CurseForge needs an API key of your own"** or **"CurseForge refused the API key"**: get a free key from the
  CurseForge console (<https://console.curseforge.com>, API keys) and paste it in the **Server** step.
- **"CurseForge doesn't allow this file to be downloaded by other apps"**: some mod authors only allow downloads
  from their own page. Pick a pack version that has a server pack, or try the same pack on Modrinth.
- **"Couldn't reach ..."**: the internet connection or the site is down. Try again in a few minutes.
- **"This pack uses NeoForge for Minecraft 1.20.1, which Steward can't install yet"**: pick a newer version of the
  pack, or another pack.
- **"... has no checksum in the pack, so Steward won't download it"**: Steward refuses files it can't check. Try
  another version of the pack.

Click **Try again** on the **Install** step after fixing the cause. If a server is already in the folder, Steward
installs the new one into a new folder rather than overwriting your world.

## The server

### It won't start

- **"No Minecraft server is installed ... yet"**: finish the **Install** step under **Setup**.
- **The EULA**: if the Install step says the EULA has to be accepted for the new server folder too, click
  **Accept the EULA for it**.
- **The log on the Console page** ends with the reason. Ask Claude "why won't the server start?" and it reads the
  log and crash report for you.
- **"Address already in use" or "Failed to bind to port"**: another server is already running on port 25565,
  maybe a copy started outside Steward. Close it, or change **Game port** on **Settings**.

### It keeps crashing

Steward restarts it after a crash, up to 3 times in 30 minutes. After that it stops trying and asks Claude to find
out why; the answer is on the **Claude** page. Common causes:

- **Out of memory** ("OutOfMemoryError" in the crash report): close other programs, or raise **RAM for the server (GB)**
  on **Settings**. Leave a few GB for Windows.
- **A mod that doesn't fit**: Claude names it from the crash report. Mods you added yourself are the usual cause.

### It's laggy

On the **Claude** page, click **What's lagging?**. Steward records what the server was doing during lag, so Claude
can usually name the machine, base or mod responsible and suggest a fix. It doesn't change anything until you
say so.

### A change went wrong

- **Files Claude changed:** the **Changes** page lists each change, with undo.
- **The world:** the **Backups** page restores a backup. Stop the server first (on **Status**).
- **A build:** ask Claude to undo it.

## Joining

### "You are not white-listed on this server!"

New servers only let in players on the whitelist. Add the name on the **Players** page, under **Whitelist**. Use
the exact Minecraft name.

### "Failed to log in: Invalid session" or "Failed to verify username"

The server checks accounts with Mojang (online mode), so players need a real Minecraft Java account and a launcher
that's logged in to it. Restarting the launcher and logging in again usually fixes it.

### "Mod rejections", "Incompatible mod set" or the game disconnects while joining

The game and the server don't have the same mods. Each player needs the same modpack, at the same version, in
their launcher. The **Status** page shows which modpack and Minecraft version the server runs.

### Players in your home can't join

- Use the address from the **Hosting** page, "Address on this network", not `localhost` (that only works on the
  computer running the server).
- Windows' firewall may be blocking Java. If Windows never asked to allow Java, open **Hosting**, expand
  "Friends still can't connect? This computer's firewall", and run the commands it shows in PowerShell opened as
  administrator (right-click PowerShell, **Run as administrator**).
- Make sure Windows calls your home network **Private**, not Public (Settings, Network & internet, your network).

### Friends outside your home can't join

1. On **Hosting**, check that **Port forward (UPnP)** shows the port as forwarded. If it shows an error, your
   router has UPnP turned off. Turn it on in the router's settings, or forward port 25565 (TCP) to this computer
   there yourself.
2. If **Hosting** warns about a shared or private address (CGNAT), port forwarding can't work on your connection.
   Ask your internet provider for a public IP address, or use a tunnelling service.
3. Check the address your friends use. Your public IP can change; **Dynamic DNS** on the **Hosting** page gives you
   a name that follows it.
4. The firewall, as in "Players in your home can't join".

## The panel on your phone

- Set a password and turn on **Open the panel to other devices** on **Hosting**, on the computer running Steward,
  then click **Restart Steward**. These settings can only be changed on that computer.
- Use an address from **Panel addresses** on the **Hosting** page, with the phone on the same Wi-Fi.
- If the phone can't reach it, Windows may have blocked Python when the panel opened to the network. Open
  Windows Security, **Firewall & network protection**, **Allow an app through firewall**, and allow Python on
  private networks.
- From outside your home, turn on **Also serve the panel over HTTPS** and forward that port too. Browsers warn
  about the certificate Steward makes; a free Let's Encrypt certificate on the **Hosting** page removes the warning
  once you have a domain name.

## Starting and stopping Steward

- Steward starts when you log in to Windows (**Settings**, Schedule, **Start Steward when you log in to this
  computer**). It starts the server with it unless you turn off **Start the server when Steward starts**.
- `steward quit` stops Steward; `steward quit --restart` restarts it. Either way the Minecraft server keeps
  running. To stop the server too, click **Stop** on the **Status** page first (or run `steward stop`), which warns
  players and saves the world.

## Removing Steward

1. Stop the server on the **Status** page.
2. On **Settings**, turn off **Start Steward when you log in to this computer**.
3. Run `steward quit`.
4. Run `pip uninstall steward-mc`.
5. Copy anything you want to keep out of `C:\Users\<you>\Steward` (your world is in `servers`, backups in
   `backups`), then delete that folder. This deletes your worlds and backups for good.

Claude Code and Git for Windows are separate programs; remove them from Windows' **Installed apps** if you no
longer want them.

## Still stuck

Collect `Steward\logs\steward.log`, `Steward\logs\bridge.log` and the server's `logs\latest.log`, and open an issue on GitHub. They can
hold player names and chat, so look through them before you post anything.
