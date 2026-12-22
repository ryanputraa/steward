"use strict";
// Players: who's on, everyone who has played, ops, the whitelist and bans. Every change is a server command
// (logged in Activity), so it needs the server running.

Pages.players = {
  render(el) {
    el.innerHTML = `
      <div id="pl-note"></div>
      <div class="card"><h3>Online now</h3><div class="stack" id="pl-online"><div class="faint">Loading…</div></div></div>
      <div class="grid g2 mt solo">
        <div class="card">
          <div class="row between"><h3 style="margin:0">Whitelist</h3><span class="faint" id="pl-wl-state"></span></div>
          <form class="row mt wrap" id="pl-wl-form">
            <input type="text" id="pl-wl-name" placeholder="Player name" style="flex:1 1 160px" autocomplete="off">
            <button class="btn primary" type="submit">Add</button>
          </form>
          <table class="table mt" id="pl-wl"></table>
        </div>
        <div class="stack">
          <div class="card"><h3>Operators</h3>
            <form class="row wrap" id="pl-op-form"><input type="text" id="pl-op-name" placeholder="Player name" style="flex:1 1 160px" autocomplete="off"><button class="btn" type="submit">Make op</button></form>
            <p class="faint" style="font-size:12px;margin:8px 0 0">Ops can use server commands, and ask Claude to change things on the server.</p>
            <div id="pl-ops" class="mt"></div></div>
          <div class="card"><h3>Banned</h3><div id="pl-banned"></div></div>
        </div>
      </div>
      <div class="card mt"><h3>Everyone who has played</h3><table class="table" id="pl-known"></table></div>`;
    $("#pl-wl-form").onsubmit = async e => {
      e.preventDefault();
      const name = $("#pl-wl-name").value.trim(); if (!name) return;
      const r = await act("player", { name, action: "whitelist_add" }, `${name} can join.`);
      if (r.ok) { $("#pl-wl-name").value = ""; this.poll(); }
    };
    $("#pl-op-form").onsubmit = async e => {
      e.preventDefault();
      const name = $("#pl-op-name").value.trim(); if (!name) return;
      if (!(await confirmBox(`Make ${name} an op?`, "Ops can run server commands, change the world and ask Claude to change the server.", "Make op"))) return;
      const r = await act("player", { name, action: "op" }, `${name} is an op.`);
      if (r.ok) { $("#pl-op-name").value = ""; this.poll(); }
    };
  },
  every: 5000,
  async poll() {
    const d = await load("players");
    if (current !== "players") return;
    if (failed(d)) { $("#pl-note").innerHTML = notice(d.error, "err"); return; }
    $("#pl-note").innerHTML = d.running ? "" : notice("The server isn't running, so the lists below are as they were saved. Start it to make changes.");
    $("#pl-online").innerHTML = d.online.length ? d.online.map(p => `
      <div class="player">${avatar(p.name)}
        <div style="flex:1;min-width:0">
          <div class="row wrap" style="gap:6px"><span class="name">${esc(p.name)}</span>${p.op ? '<span class="badge orange">op</span>' : ""}</div>
          <div class="sub">${p.playtime ? esc(fmtTicks(p.playtime) + " played") : ""}</div>
        </div>
        <button class="btn small" data-menu="${esc(p.name)}" data-op="${p.op ? 1 : 0}">Actions</button>
      </div>`).join("") : `<div class="faint">${d.running ? "Nobody online." : "The server is offline."}</div>`;
    $$("[data-menu]").forEach(b => b.onclick = () => playerMenu(b.dataset.menu, b.dataset.op === "1"));

    $("#pl-wl-state").innerHTML = d.whitelist_on ? '<span class="badge green">on</span>' : '<span class="badge">off: anyone can join</span>';
    $("#pl-wl").innerHTML = d.whitelist.map(n => `<tr><td>${avatar(n, "small")}</td><td style="width:100%"><b>${esc(n)}</b></td>
      <td><button class="btn small ghost" data-unwl="${esc(n)}">Remove</button></td></tr>`).join("") || `<tr><td class="faint">Nobody on the whitelist.</td></tr>`;
    $$("[data-unwl]").forEach(b => b.onclick = async () => {
      if (!(await confirmBox("Remove from the whitelist?", `${b.dataset.unwl} won't be able to join while the whitelist is on.`, "Remove", true))) return;
      await act("player", { name: b.dataset.unwl, action: "whitelist_remove" }, "Removed.");
      this.poll();
    });

    $("#pl-ops").innerHTML = d.ops.length ? d.ops.map(n => `<div class="row" style="padding:4px 0">${avatar(n, "small")}<b class="sp">${esc(n)}</b><button class="btn small ghost" data-deop="${esc(n)}">Remove op</button></div>`).join("")
      : `<div class="faint">No ops.</div>`;
    $$("[data-deop]").forEach(b => b.onclick = async () => { await act("player", { name: b.dataset.deop, action: "deop" }, `${b.dataset.deop} isn't an op any more.`); this.poll(); });

    $("#pl-banned").innerHTML = d.banned.length ? d.banned.map(n => `<div class="row" style="padding:4px 0">${avatar(n, "small")}<b class="sp">${esc(n)}</b><button class="btn small" data-pardon="${esc(n)}">Unban</button></div>`).join("")
      : `<div class="faint">Nobody.</div>`;
    $$("[data-pardon]").forEach(b => b.onclick = async () => { await act("player", { name: b.dataset.pardon, action: "pardon" }, `${b.dataset.pardon} can come back.`); this.poll(); });

    $("#pl-known").innerHTML = d.known.length ? `<tr><th></th><th>Name</th><th>Played</th><th></th></tr>` + d.known.map(k => `<tr><td>${avatar(k.name, "small")}</td>
      <td style="width:100%"><b>${esc(k.name)}</b> ${k.online ? '<span class="badge green">online</span>' : ""}${k.op ? ' <span class="badge orange">op</span>' : ""}</td>
      <td class="mono" style="white-space:nowrap">${fmtTicks(k.playtime)}</td>
      <td><button class="btn small ghost" data-menu2="${esc(k.name)}" data-op="${k.op ? 1 : 0}">Actions</button></td></tr>`).join("")
      : `<tr><td class="faint">Nobody has played yet.</td></tr>`;
    $$("[data-menu2]").forEach(b => b.onclick = () => playerMenu(b.dataset.menu2, b.dataset.op === "1"));
  },
};

function playerMenu(name, isOp) {
  modal(`<div class="row">${avatar(name)}<div><h3 style="margin:0">${esc(name)}</h3><div class="sub">${isOp ? "Operator" : "Player"}</div></div></div>
    <div class="section-title">Message</div>
    <div class="row"><input type="text" id="pm-msg" placeholder="Only ${esc(name)} sees it" style="flex:1"><button class="btn" data-a="message">Send</button></div>
    <div class="section-title">Game mode</div>
    <div class="row wrap"><button class="btn small" data-a="survival">Survival</button><button class="btn small" data-a="creative">Creative</button>
      <button class="btn small" data-a="adventure">Adventure</button><button class="btn small" data-a="spectator">Spectator</button></div>
    <div class="section-title">Access</div>
    <div class="row wrap"><button class="btn small" data-a="${isOp ? "deop" : "op"}">${isOp ? "Remove op" : "Make op"}</button>
      <button class="btn small" data-a="whitelist_add">Add to whitelist</button></div>
    <div class="section-title">Remove</div>
    <div class="row wrap"><button class="btn small" data-a="kick">Kick</button><button class="btn small danger" data-a="ban">Ban</button></div>
    <div class="actions"><button class="btn" data-close>Close</button></div>`,
    (card, close) => {
      $$("[data-a]", card).forEach(b => b.onclick = async () => {
        const a = b.dataset.a;
        let arg = "";
        if (a === "message") { arg = $("#pm-msg", card).value.trim(); if (!arg) return; }
        if (a === "kick" || a === "ban") {
          close();
          const reason = await promptBox(a === "kick" ? `Kick ${name}?` : `Ban ${name}?`, a === "ban" ? "They can't come back until you unban them." : "They can join again straight away.", "Reason (optional)", a === "kick" ? "Kick" : "Ban");
          if (reason === null) return;
          arg = reason;
        }
        if (a === "op" && !(await confirmBox(`Make ${name} an op?`, "Ops can run server commands, change the world and ask Claude to change the server.", "Make op"))) return;
        const r = await act("player", { name, action: a, arg });
        if (r.ok && a === "message") $("#pm-msg", card).value = "";
        if (["op", "deop"].includes(a)) close();
        if (current === "players") Pages.players.poll();
      });
    });
}
