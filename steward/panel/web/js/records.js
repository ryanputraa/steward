"use strict";
// Backups, Changes (what Claude changed in the server's files, with undo), Activity (every server command run,
// with who asked) and Costs (what Claude's answers cost).

Pages.backups = {
  render(el) {
    el.innerHTML = `
      <div class="grid g2 solo">
        <div class="card"><h3>Back up</h3>
          <p class="muted" style="margin-top:0">A backup copies the world and the server's settings. Files that haven't changed since the last backup aren't copied again, so backups are quick and small.</p>
          <div class="row wrap"><button class="btn primary" id="bk-now">Back up now</button></div>
          <div class="mt" id="bk-sched"></div></div>
        <div class="card"><h3>Restore</h3>
          <p class="muted" style="margin-top:0">Restoring puts the world back the way it was in that backup; anything since then is lost. Stop the server first.</p>
          <div id="bk-restore-note"></div></div>
      </div>
      <div id="bk-note"></div>
      <div class="card mt"><div class="row between"><h3 style="margin:0">Saved backups</h3><span class="faint" id="bk-total"></span></div><table class="table mt" id="bk-list"></table></div>`;
    $("#bk-now").onclick = async () => { const r = await act("backups", { action: "make" }); if (r.ok) setTimeout(() => this.poll(), 3000); };
  },
  every: 15000,
  async poll() {
    const d = await load("backups");
    if (current !== "backups") return;
    if (failed(d)) { $("#bk-note").innerHTML = notice(d.error, "err"); $("#bk-list").innerHTML = ""; return; }
    $("#bk-note").innerHTML = "";
    $("#bk-sched").innerHTML = `<div class="kv"><span class="muted">Automatic backups</span><b>${d.every_min ? `every ${d.every_min} minutes while people play` : "off"}</b></div>
      <div class="kv"><span class="muted">Kept for</span><b>${esc(d.keep_days)} days</b></div>`;
    const running = STATE.status && STATE.status !== "offline";
    $("#bk-restore-note").innerHTML = running ? `<div class="faint">The server is running. Stop it on the Status page to restore.</div>` : `<div class="faint">Pick a backup below.</div>`;
    $("#bk-total").textContent = `${d.backups.length} ${d.backups.length === 1 ? "backup" : "backups"} · ${fmtBytes(d.total)}`;
    $("#bk-list").innerHTML = `<tr><th>When</th><th>Kind</th><th>Size</th><th></th></tr>` + (d.backups.map(b => `<tr>
      <td style="white-space:nowrap"><b>${esc(fmtDate(b.time))}</b><div class="faint" style="font-size:12px">${esc(fmtAgo(b.time))}</div></td>
      <td><span class="badge">${esc(b.kind || "")}</span></td>
      <td class="mono" style="white-space:nowrap">${fmtBytes(b.size_bytes)}</td>
      <td><button class="btn small ${running ? "disabled" : ""}" data-restore="${esc(b.id)}" data-when="${esc(fmtDate(b.time))}" ${running ? "disabled" : ""}>Restore</button></td></tr>`).join("")
      || `<tr><td colspan="4" class="faint">No backups yet.</td></tr>`);
    $$("[data-restore]").forEach(b => b.onclick = async () => {
      const ok = await confirmBox("Restore this backup?", `The world goes back to how it was on ${b.dataset.when}. Everything built, mined or changed since then is lost.`, "Restore", true,
        `<label class="check mt"><input type="checkbox" data-require><span>I understand that everything since then is lost.</span></label>`);
      if (!ok) return;
      const r = await act("backups", { action: "restore", id: b.dataset.restore, confirm: true }, null);
      if (r.ok) toast(r.reply || "Restored.");
      this.poll();
    });
  },
};

Pages.changes = {
  render(el) {
    el.innerHTML = `<p class="muted" style="margin-top:0">Every time Claude works, Steward notes which of the server's text files it changed (configs, scripts, server.properties, lists). Undo puts the files back as they were before that run.</p>
      <div id="ch-note"></div><div class="card" id="ch-list"><div class="faint">Loading…</div></div>`;
  },
  every: 15000,
  async poll() {
    const d = await load("changes?n=80");
    if (current !== "changes") return;
    if (failed(d)) { $("#ch-note").innerHTML = notice(d.error, "err"); $("#ch-list").innerHTML = ""; return; }
    $("#ch-list").innerHTML = (d.runs || []).filter(r => (r.files || []).length).map(r => `<div class="rec">
      <div class="top"><b>${esc(fmtDate(r.ts))}</b><span class="faint">${esc(fmtAgo(r.ts))}</span>
        ${r.asker ? `<span class="badge blue">asked by ${esc(r.asker)}</span>` : ""}${r.thread ? `<span class="badge">${esc(r.thread)}</span>` : ""}
        <span class="sp"></span><button class="btn small" data-undo="${esc(r.id)}">Undo</button></div>
      <ul>${r.files.map(f => `<li>${esc(f.change || "changed")}: ${esc(f.path)}</li>`).join("")}</ul></div>`).join("")
      || `<div class="faint">Claude hasn't changed any files yet.</div>`;
    $$("[data-undo]").forEach(b => b.onclick = async () => {
      if (!(await confirmBox("Undo these changes?", "The files go back to how they were before Claude's run. Some changes only take effect after a restart.", "Undo", true))) return;
      const r = await act("changes", { action: "undo", id: b.dataset.undo }, null);
      if (r.ok) toast(r.reply || "Undone.");
      this.poll();
    });
  },
};

Pages.activity = {
  render(el) {
    el.innerHTML = `<p class="muted" style="margin-top:0">Every server command Claude, Steward or this panel ran, newest first, with who asked.</p>
      <input type="text" id="ac-filter" placeholder="Filter by player, command or result" style="width:100%;max-width:420px">
      <div id="ac-note" class="mt"></div><div class="card mt" id="ac-list"><div class="faint">Loading…</div></div>`;
    $("#ac-filter").oninput = () => this.paint();
  },
  every: 10000,
  async poll() {
    const d = await load("activity?n=500");
    if (current !== "activity") return;
    if (failed(d)) { $("#ac-note").innerHTML = notice(d.error, "err"); $("#ac-list").innerHTML = ""; return; }
    this.rows = d.rows || [];
    this.paint();
  },
  paint() {
    const f = ($("#ac-filter").value || "").toLowerCase();
    const rows = (this.rows || []).filter(r => !f || JSON.stringify(r).toLowerCase().includes(f)).slice(0, 300);
    $("#ac-list").innerHTML = rows.map(r => `<div class="rec">
      <div class="top"><span class="faint" style="font-size:12px">${esc(fmtDate(r.ts))}</span>
        <span class="badge blue">${esc(r.asker || "steward")}</span>${r.thread && r.thread !== r.asker ? `<span class="badge">${esc(r.thread)}</span>` : ""}
        ${r.kind && r.kind !== "rcon" ? `<span class="badge">${esc(r.kind)}</span>` : ""}</div>
      <div class="what">${esc(r.what)}</div>${r.result ? `<div class="result">${esc(r.result)}</div>` : ""}</div>`).join("")
      || `<div class="faint">${f ? "Nothing matches." : "Nothing yet."}</div>`;
  },
};

Pages.costs = {
  render(el) {
    el.innerHTML = `<div class="row wrap" style="gap:6px">${[7, 30, 90].map(n => `<button class="chip" data-days="${n}">${n} days</button>`).join("")}</div>
      <div id="co-note" class="mt"></div>
      <div class="grid g3 keep mt" id="co-tiles"></div>
      <div class="card mt"><h3>Per day</h3><div id="co-chart"></div></div>
      <div class="card mt"><h3>Recent answers</h3><table class="table" id="co-recent"></table></div>
      <p class="faint foot-note">With a Claude account, answers use your plan's limits, not money; the dollars are what the same work would cost through the API. With an API key they're what you pay.</p>`;
    this.days = this.days || 30;
    $$("[data-days]").forEach(b => { b.classList.toggle("on", +b.dataset.days === this.days); b.onclick = () => { this.days = +b.dataset.days; $$("[data-days]").forEach(x => x.classList.toggle("on", x === b)); this.poll(); }; });
  },
  every: 30000,
  async poll() {
    const d = await load("costs?days=" + this.days);
    if (current !== "costs") return;
    if (failed(d)) { $("#co-note").innerHTML = notice(d.error, "err"); return; }
    $("#co-note").innerHTML = "";
    const days = d.by_day || [], recent = d.recent || [];
    const answers = days.reduce((a, x) => a + (x.answers || 0), 0);
    const today = days.length ? days[days.length - 1] : null;
    $("#co-tiles").innerHTML = `
      <div class="card"><h3>Total</h3><div class="big">${fmtMoney(d.total)}</div><div class="sub">last ${this.days} days</div></div>
      <div class="card"><h3>Answers</h3><div class="big">${answers}</div><div class="sub">${answers ? fmtMoney(d.total / answers) + " each on average" : "&nbsp;"}</div></div>
      <div class="card"><h3>Latest day</h3><div class="big">${today ? fmtMoney(today.cost) : "$0.00"}</div><div class="sub">${today ? esc(today.day) : "&nbsp;"}</div></div>`;
    const max = Math.max(0.0001, ...days.map(x => x.cost || 0));
    $("#co-chart").innerHTML = days.length ? `<div class="bars">${days.map(x => `<div class="bar" style="height:${Math.max(1, (x.cost || 0) / max * 100)}%" title="${esc(x.day)}: ${fmtMoney(x.cost)}, ${x.answers || 0} answers"></div>`).join("")}</div>
      <div class="bars-axis"><span>${esc(days[0].day)}</span><span>${esc(days[days.length - 1].day)}</span></div>` : `<div class="faint">No answers yet.</div>`;
    $("#co-recent").innerHTML = recent.length ? `<tr><th>When</th><th>Conversation</th><th>Steps</th><th>Cost</th></tr>` + recent.slice(0, 100).map(r => `<tr>
      <td style="white-space:nowrap">${esc(fmtDate(r.ts))}</td><td style="width:100%">${esc(r.thread || "")}</td>
      <td class="mono">${esc(r.steps ?? "")}</td><td class="mono">${fmtMoney(r.cost)}</td></tr>`).join("") : `<tr><td class="faint">Nothing yet.</td></tr>`;
  },
};
