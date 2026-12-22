"use strict";
// Status & controls: is the server up, who's on, start / stop / restart.

const statusPage = { warn: Number(localStorage.getItem("warnSeconds") || 30) };

Pages.status = {
  render(el) {
    el.innerHTML = `
      <div id="st-notices"></div>
      <div class="card hero" id="st-hero"></div>
      <div class="grid g4 mt" id="st-stats"></div>
      <div class="grid g2 mt solo">
        <div class="card claude-card" id="st-claude"></div>
        <div class="card" id="st-address"><h3>Address for friends</h3><div class="faint">Loading…</div></div>
      </div>`;
    this.onState();
    this.address();
  },
  every: 0,
  async address() {
    const d = await load("hosting");
    if (current !== "status") return;
    const box = $("#st-address");
    if (failed(d)) { box.innerHTML = `<h3>Address for friends</h3>${notice(d.error, "err")}`; return; }
    const h = d.status || {};
    const port = h.game_port || 25565;
    const suffix = port === 25565 ? "" : ":" + port;
    const pub = h.public_address || d.hosting.public_address;
    const lan = (h.lan_ips || d.lan_ips || [])[0];
    box.innerHTML = `<h3>Address for friends</h3>
      ${pub ? `<div class="row"><span class="address mono">${esc(pub + suffix)}</span><button class="btn small ghost icon-btn" data-copy="${esc(pub + suffix)}" title="Copy">${icon("copy", "ic")}</button></div>
        <div class="sub">From anywhere on the internet</div>` : `<div class="sub">Not open to the internet yet. <a href="#hosting" id="st-host">Open it to friends</a>.</div>`}
      ${lan ? `<div class="row mt"><span class="mono">${esc(lan + suffix)}</span><button class="btn small ghost icon-btn" data-copy="${esc(lan + suffix)}" title="Copy">${icon("copy", "ic")}</button></div>
        <div class="sub">On the same Wi-Fi or network</div>` : ""}`;
    $$("[data-copy]", box).forEach(b => b.onclick = () => { navigator.clipboard?.writeText(b.dataset.copy); toast("Address copied."); });
    const l = $("#st-host"); if (l) l.onclick = e => { e.preventDefault(); go("hosting"); };
  },
  onState() {
    const s = STATE, st = s.status || "offline";
    if (!$("#st-hero")) return;
    const notes = (s.notices || []).map(n => notice(n)).join("");
    $("#st-notices").innerHTML = (s.setup_needed ? `<div class="notice">Steward isn't set up yet. <a href="#setup" id="st-setup">Open the setup</a> to pick a modpack or a plain server and accept the Minecraft EULA.</div>` : "") + notes;
    const sl = $("#st-setup"); if (sl) sl.onclick = e => { e.preventDefault(); go("setup"); };
    const running = st !== "offline";
    const warnSel = `<label class="warn-select">Warn players
      <select id="st-warn">${[[0, "no warning"], [10, "10 seconds"], [30, "30 seconds"], [60, "1 minute"], [120, "2 minutes"], [300, "5 minutes"]].map(([v, t]) => `<option value="${v}" ${v === statusPage.warn ? "selected" : ""}>${t}</option>`).join("")}</select></label>`;
    $("#st-hero").innerHTML = `
      <div class="state"><div class="dot ${st}"></div><div><h1>${STATUS_TEXT[st] || esc(st)}</h1>
        <div class="sub">${st === "online" && s.uptime_s != null ? "Up for " + fmtDur(s.uptime_s) : st === "starting" ? "Loading the world. Big packs take a few minutes." : st === "stopping" ? "Saving the world and stopping." : "The server isn't running."}${s.action ? ` A ${esc(s.action)} is in progress.` : ""}</div></div></div>
      <div class="sp"></div>
      <div class="controls">
        ${running ? `${warnSel}
          <button class="btn" id="st-restart" ${st !== "online" ? "disabled" : ""}>Restart</button>
          <button class="btn danger" id="st-stop" ${st !== "online" ? "disabled" : ""}>Stop</button>
          <button class="btn ghost" id="st-kill" title="Kill Java without saving">Force stop</button>`
        : `<button class="btn primary" id="st-start" ${s.setup_needed && !s.configured ? "disabled" : ""}>Start server</button>`}
      </div>`;
    const on = (id, f) => { const b = $(id); if (b) b.onclick = f; };
    on("#st-start", () => serverAction("start"));
    on("#st-stop", () => serverAction("stop"));
    on("#st-restart", () => serverAction("restart"));
    on("#st-kill", () => serverAction("kill"));
    const w = $("#st-warn"); if (w) w.onchange = () => { statusPage.warn = +w.value; localStorage.setItem("warnSeconds", w.value); };

    const pl = s.players || [];
    $("#st-stats").innerHTML = `
      <div class="card"><h3>Players online</h3><div class="big">${st === "online" ? pl.length : "–"}</div>
        <div class="sub">${pl.length ? esc(pl.join(", ")) : st === "online" ? "Nobody on right now" : "&nbsp;"}</div></div>
      <div class="card"><h3>Minecraft</h3><div class="big" style="font-size:20px">${esc(s.mc_version || "–")}</div>
        <div class="sub">${esc(LOADER_NAME[s.loader] || s.loader || "Loader not detected")}</div></div>
      <div class="card"><h3>Modpack</h3><div class="big" style="font-size:18px;overflow-wrap:anywhere">${esc(s.pack_name || "None")}</div>
        <div class="sub">${esc(s.server_name ? "Server: " + s.server_name : "")}</div></div>
      <div class="card"><h3>Memory</h3><div class="big">${s.memory_gb != null ? esc(s.memory_gb) : "–"}<span class="faint" style="font-size:16px"> GB</span></div>
        <div class="sub">Set aside for the server</div></div>`;

    const c = s.claude || {};
    const word = c.running ? (c.busy ? "Working" : "Ready") : "Not running";
    const le = c.last_error;
    const convs = c.conversations || 0;
    const work = (c.working || []).length;
    const facts = c.running ? [
      convs ? `${convs} ${convs === 1 ? "conversation" : "conversations"}` : "No conversations yet",
      work ? `working on ${work}` : "",
      c.queued ? `${c.queued} waiting` : "",
      c.enabled === false ? "game chat off" : "",
    ].filter(Boolean).join(" · ") : "";
    $("#st-claude").innerHTML = `
      <div class="row between"><h3 style="margin:0">Claude</h3><span>${c.guard && c.guard !== "off" ? `<span class="badge yellow">cheat guard ${esc(c.guard)}</span> ` : ""}${c.persona ? `<span class="badge orange">${esc(c.persona)}</span>` : ""}</span></div>
      <div class="row mt"><div class="claude-dot ${c.running ? "awake" : ""} ${c.busy ? "busy" : ""}"></div><b>${word}</b>
        <span class="sp"></span><span class="sub">${c.running ? (c.listening === false ? "Not listening in chat" : "Listening in chat") : ""}</span></div>
      ${facts ? `<div class="sub mt">${esc(facts)}</div>` : ""}
      ${c.error ? `<p class="faint" style="font-size:12px">${esc(c.error)}</p>` : ""}
      ${le ? `<div class="notice err mt"><b>${esc(le.text)}</b>${le.at ? ` <span class="faint">(${esc(fmtAgo(le.at))})</span>` : ""}<div style="margin-top:6px">${esc(le.fix || "")}</div>
        ${le.kind === "login" || le.kind === "missing" ? `<div class="row mt"><button class="btn small" id="st-fix">Open Setup</button></div>` : ""}</div>` : ""}
      <div class="row mt"><button class="btn small claude" id="st-ask">Ask Claude</button></div>`;
    const fix = $("#st-fix"); if (fix) fix.onclick = () => { if (typeof wiz !== "undefined") { wiz.step = 0; saveWiz(); } go("setup"); };
    $("#st-ask").onclick = () => go("claude");
  },
};

async function serverAction(action) {
  const n = (STATE.players || []).length;
  const who = n ? `${n} ${n === 1 ? "player is" : "players are"} on.` : "Nobody is on.";
  const warn = statusPage.warn;
  const warnText = n && warn ? ` They get ${warn >= 60 ? warn / 60 + " minute" + (warn > 60 ? "s" : "") : warn + " seconds"} of warning in chat first.` : "";
  const msgs = {
    stop: ["Stop the server?", `${who}${warnText} The world is saved before it stops.`, "Stop", true],
    restart: ["Restart the server?", `${who}${warnText} Everyone is disconnected while it restarts.`, "Restart", false],
    kill: ["Force stop?", "This kills Java without saving. Only use it if the server is stuck: anything since the last save is lost.", "Force stop", true],
  };
  if (msgs[action] && !(await confirmBox(...msgs[action]))) return;
  await act("server", { action, warn_s: warn }, null).then(r => { if (r.ok) toast(r.reply || "Done."); });
  setTimeout(pollState, 600);
}
