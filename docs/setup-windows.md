# Setting up on Windows

From nothing to a modded server you and your friends can play on. Plan on 30 to 60 minutes, most of it waiting for downloads.

This version hasn't been tried on a real server yet, so some steps may need a workaround. [Troubleshooting](troubleshooting.md) covers the likely ones.

## Before you start

- **A Windows 10 or 11 computer** (64-bit) that stays on while people play.
- **Memory:** 8 GB runs a small modpack. A pack with 300 mods or more wants 16 GB, and 32 GB is comfortable.
- **Disk space:** 20 GB free is a good start. Backups grow over time.
- **Python 3.11 or newer** from <https://www.python.org/downloads/>. Tick **Add python.exe to PATH** in its installer.
- **Git for Windows** from <https://git-scm.com/downloads/win>. Claude Code needs it.
- **A way to use Claude:** an API key, or a Claude plan that includes Claude Code. You can skip this and add it later.
- **Minecraft Java Edition** on the computer you play from, with the same modpack in your launcher. Steward sets up the server, not your game.

## 1. Install Steward

Open PowerShell and run:

```powershell
git clone https://github.com/ryanputraa/steward
cd steward
pip install .
steward panel
```

Everything Steward keeps goes in `C:\Users\<you>\Steward`. Run `steward panel` whenever you want the panel back.

## 2. The setup wizard

The first time, the panel opens on **Setup**: six steps along the top (Claude, Server, EULA, Install, First start,
Friends). You can close the window at any point and carry on later with `steward panel`. Setup is in the menu.

## 3. Claude

If it says Claude Code isn't installed,
click **Install Claude Code**. This runs Anthropic's own installer.

Then choose how to pay for it:

**An API key.** You pay only for what Claude does, and you can see every answer's cost on the
**Costs** page.

1. Go to the Claude Console at <https://console.anthropic.com>, sign in, open **API keys** and create a key.
2. Add some credit to that Console account (Billing), or Claude can't answer.
3. In the wizard, click **An API key**, paste the key and click **Save key**. It's kept on this computer only, in
   Steward's secrets folder.

**Your Claude account.** To use a Claude plan, click **My Claude account** and follow the
steps shown: you log in once in a terminal by typing `claude`, picking your Claude account and finishing in the
browser, then typing `/exit`.

Either way, click **Check that Claude works**. You should see "Claude answered". Then click **Next**.

You can skip this step and come back to it. The server runs without Claude; nobody can ask it anything, that's
all.

## 4. Pick what to run

Choose **A modpack** (most people) or **A plain server** (vanilla Minecraft, or a loader you add mods to
yourself).

For a modpack:

1. Pick **Modrinth** or **CurseForge** from the list on the left.
   - Modrinth needs nothing extra.
   - CurseForge needs a free API key of your own. The wizard shows a link to the CurseForge console: sign in, open
     API keys, copy the key and paste it in.
2. Type the pack's name (for example "All the Mods") and click **Search**.
3. Click the pack. Under **Version**, the newest is picked for you. If your friends already play the pack, pick
   the version they have, because the game and the server have to match.
4. Click **Next**.

## 5. The Minecraft EULA

Every Minecraft server has to agree to Mojang's End User License Agreement. Steward doesn't agree for you. Click
**Read the Minecraft EULA**, read it, tick **I accept the Minecraft EULA** and click **Accept and continue**.

## 6. Install

Click **Install**. Steward downloads the pack's mods from Modrinth or CurseForge, the right mod loader, and the
version of Java the server needs. A big pack can take 10 to 30 minutes on a home connection. The bar shows how
far it's got, and **Details** shows each step.

Nothing is bundled with Steward: every mod comes from its official download site, on your computer.

If it stops with "It didn't work", the message under it says why. See
[Troubleshooting](troubleshooting.md#installing-a-modpack-fails).

## 7. First start

Click **Start the server**. The first start builds the world, which takes a few minutes for a big modpack; you
can watch the log underneath. When it says the server is up, click **Next**.

If Windows asks whether to let **Java** through the firewall, tick **Private networks** and click **Allow**.
Without this, other computers in your home can't join.

## 8. Let yourself and your friends in

New servers only let in players who are on the **whitelist**, and that includes you. This keeps strangers out.

1. Click **Open Players** (or **Players** in the menu).
2. Under **Whitelist**, type your own Minecraft name and click **Add**. Do the same for each friend.
3. Under **Operators**, type your own name and click **Make op**. Ops can use server commands, and Claude will
   change things on the server when an op asks from the game. Only make people ops if you trust them with the
   server.

Now join:

- **On this computer:** in Minecraft, Multiplayer, Add Server, address `localhost`.
- **From another computer in your home:** use the address shown on the **Hosting** page under "Address on this
  network" (something like `192.168.1.20:25565`).

## 9. Friends who don't live with you

Open **Hosting**. The top card shows your server's addresses.

1. Turn on **Ask the router to forward the game port (UPnP)** and click **Save**. Most home routers allow this.
   Within a few minutes the card shows the port as forwarded.
2. Send your friends the **Address for friends** (your public IP). They add it in Minecraft like any server.
3. Your public IP can change from time to time. To get an address that keeps working, set up **Dynamic DNS**: a
   free name from DuckDNS is the easiest (sign in at duckdns.org, create a name, copy the token at the top of the
   page, then pick DuckDNS on the Hosting page, enter the name and the token, and click **Save**).

Steward won't open the server to the internet while both the whitelist and online mode are off, because then
anyone could join as anyone.

If friends still can't connect, see [Troubleshooting](troubleshooting.md#friends-outside-your-home-cant-join).
Some internet providers share one address between many homes (called CGNAT); Hosting warns you when that's the
case, and then port forwarding can't work.

## 10. Talk to Claude

**In the game.** Start or end a chat message with "Claude":

```
Claude, how do I make a jetpack?
where do I find tin, claude
hey claude, why is my reactor not running?
```

Everyone sees the answer, and for a little while afterwards you can keep talking without saying "Claude" again.
Item names in answers are highlighted; hover over them to see the item. "Claude stop" stops an answer.

What Claude does depends on who's asking:

- **Ops** can ask Claude to change things: give items, fix a broken machine's config, run commands, build
  something ("build me a stone bridge across this river"). For anything that interrupts everyone or can't be
  undone, like a restart, Claude says what it will do and waits for a yes. Builds can be undone.
- **Everyone else** gets answers and help with the pack, but Claude won't change anything or hand out items for
  them.

A private chat (`/claude <message>`, answers only you see) needs the companion mod in the server's `mods` folder.
Steward doesn't install it for you; see [mod/](../mod/README.md).

**In the panel.** The **Claude** page is your own chat with Claude, as the owner. Nothing you say there shows in
the game. Try the buttons under the chat: **What's lagging?**, **Check today's log**, **Today on the server**,
**Make a backup**. You can ask about anything on the server in plain words, for example "why did it crash
last night?" or "restart the server tonight when nobody is on".

## What Steward does on its own

You don't have to do anything for these:

- **Crashes:** it restarts the server, up to 3 times in 30 minutes. After that it stops trying and asks Claude to
  find out why; the answer shows on the **Claude** page.
- **Nightly restart** at 4:00, skipped if the server restarted recently, with warnings in chat.
- **Backups** every hour while people are playing, kept for 14 days. They're on the **Backups** page, where you can restore one.
- **Starting up:** Steward starts when you log in to Windows and starts the server with it. (Settings, under
  Schedule, turns either off.)
- **Undo:** the **Changes** page lists every file Claude changed, and can undo each change.
- **A record:** the **Activity** page lists every server command run and who asked for it, and **Costs** shows
  what each answer cost.

## Using the panel from your phone

1. On the computer running Steward, open **Hosting**.
2. Under **This panel on other devices**, set a **Password** (at least 8 characters).
3. Turn on **Open the panel to other devices**, click **Save**, then **Restart Steward**. The Minecraft server
   keeps running and players stay on.
4. On your phone, connected to the same Wi-Fi, open one of the addresses under **Panel addresses** and log in.

## Changing your mind later

- Settings for Claude (its character, the cheat guard, wake words), the schedule and backups are on **Settings**.
- Every `server.properties` setting is on **Settings** too, with plain labels.
- To install a different modpack, open **Setup** again.

Stuck? [Troubleshooting](troubleshooting.md) covers the common problems.

---

Steward is not affiliated with Mojang or Microsoft. Minecraft is a trademark of Mojang Synergies AB.
