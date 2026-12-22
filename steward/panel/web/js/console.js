"use strict";
// Console: the server log as it's written, with the chat messages Steward sent (Claude's answers, restart
// warnings), and a box to run server commands.

const LOGBUF = [];
let logCursor = "";
const consoleState = { filter: "all", search: "", follow: true, cmdHist: [], cmdPos: -1,
  claude: localStorage.getItem("consoleClaude") !== "0" };
Pages.console = {
  render(el) {
    el.innerHTML = `
      <div class="console">
        <div class="console-tools">
          <div class="chips">
            <button class="chip" data-f="all">All</button>
            <button class="chip" data-f="chat">Chat</button>
            <button class="chip" data-f="warn">Problems</button>
          </div>
          <input type="text" id="cs-search" placeholder="Search">
          <div class="toggles">
            <label class="tog" title="Claude's messages and server announcements, as players see them in chat"><span class="switch"><input type="checkbox" id="cs-claude"><span></span></span>Claude</label>
            <label class="tog"><span class="switch"><input type="checkbox" id="cs-follow"><span></span></span>Follow</label>
          </div>
        </div>
        <div class="log" id="cs-log"></div>
        <form class="cmdline" id="cs-form"><span>/</span><input type="text" id="cs-cmd" placeholder="Run a server command, like say hello or time set day" autocomplete="off" autocapitalize="off" spellcheck="false"></form>
      </div>`;
    $$("[data-f]").forEach(b => { b.classList.toggle("on", b.dataset.f === consoleState.filter); b.onclick = () => { consoleState.filter = b.dataset.f; $$("[data-f]").forEach(x => x.classList.toggle("on", x === b)); this.paint(); }; });
    $("#cs-search").value = consoleState.search;
    $("#cs-search").oninput = e => { consoleState.search = e.target.value.toLowerCase(); this.paint(); };
    $("#cs-claude").checked = consoleState.claude;
    $("#cs-claude").onchange = e => { consoleState.claude = e.target.checked; localStorage.setItem("consoleClaude", e.target.checked ? "1" : "0"); this.paint(); };
    $("#cs-follow").checked = consoleState.follow;
    $("#cs-follow").onchange = e => { consoleState.follow = e.target.checked; if (e.target.checked) this.scroll(); };
    const log = $("#cs-log");
    log.addEventListener("scroll", () => {
      const atBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 30;
      if (atBottom !== consoleState.follow) { consoleState.follow = atBottom; $("#cs-follow").checked = atBottom; }
    });
    $("#cs-form").onsubmit = async e => {
      e.preventDefault();
      const inp = $("#cs-cmd"), cmd = inp.value.trim().replace(/^\//, "");
      if (!cmd) return;
      consoleState.cmdHist.unshift(cmd); consoleState.cmdPos = -1; inp.value = "";
      this.add([{ t: new Date().toTimeString().slice(0, 8), lvl: "", msg: "/" + cmd, kind: "me" }]);
      try {
        const r = await api("command", { command: cmd });
        this.add([{ t: "", lvl: r.ok === false ? "ERROR" : "", msg: r.ok === false ? r.error : (r.reply || "(no reply)"), kind: r.ok === false ? "" : "reply" }]);
      } catch (err) { this.add([{ t: "", lvl: "ERROR", msg: err.message, kind: "" }]); }
    };
    $("#cs-cmd").onkeydown = e => {
      const h = consoleState.cmdHist;
      if (e.key === "ArrowUp" && consoleState.cmdPos < h.length - 1) { consoleState.cmdPos++; e.target.value = h[consoleState.cmdPos]; e.preventDefault(); }
      if (e.key === "ArrowDown") { consoleState.cmdPos = Math.max(-1, consoleState.cmdPos - 1); e.target.value = consoleState.cmdPos < 0 ? "" : h[consoleState.cmdPos]; e.preventDefault(); }
    };
    this.paint();
  },
  every: 1500,
  async poll() {
    let d;
    try { d = await api("log?cursor=" + encodeURIComponent(logCursor)); } catch (e) { return; }
    if (d.ok === false) return;
    const reset = !logCursor || d.reset || d.cursor.split(":")[0] !== logCursor.split(":")[0];
    logCursor = d.cursor;
    this.missing = !!d.missing;
    if (reset) LOGBUF.length = 0;
    if (current !== "console") { LOGBUF.push(...d.lines); this.trim(); return; }
    if (reset) { LOGBUF.push(...d.lines); this.trim(); this.paint(); } else if (d.lines.length) this.add(d.lines);
  },
  trim() { if (LOGBUF.length > 3000) LOGBUF.splice(0, LOGBUF.length - 3000); },
  keep(l) {
    const f = consoleState.filter;
    if (!consoleState.claude && (l.kind === "claude" || l.kind === "server")) return false;
    if (f === "chat" && !["chat", "join", "game", "claude", "server", "me", "reply"].includes(l.kind)) return false;
    if (f === "warn" && !["WARN", "ERROR", "FATAL", "TRACE"].includes(l.lvl)) return false;
    if (consoleState.search && !l.msg.toLowerCase().includes(consoleState.search)) return false;
    return true;
  },
  line(l, id) {
    const to = l.to ? `<span class="to" title="Only ${esc(l.to)} sees this">to ${esc(l.to)}</span>` : "";
    return `<span class="l ${esc(l.lvl)} ${esc(l.kind)}"${id ? ` id="${id}"` : ""}>${l.t ? `<span class="tm">${esc(l.t)}</span>` : ""}${to}${esc(l.msg)}${id ? '<span class="rep" hidden></span>' : ""}</span>`;
  },
  // Mods repeat the same warning dozens of times in a row. A line that matches one shown within the last 12 lines
  // isn't shown again; the first one counts it instead (x24). Chat and stack traces are never folded.
  fold: { recent: [], shown: 0, seq: 0 },
  build(lines) {
    const f = this.fold, bumps = {};
    let html = "";
    for (const l of lines) {
      if (!this.keep(l)) continue;
      if (l.kind || !l.t) { html += this.line(l); f.shown++; continue; }
      const key = l.lvl + "|" + l.msg;
      const hit = f.recent.find(r => r.key === key && f.shown - r.at <= 12);
      if (hit) { hit.n++; bumps[hit.id] = hit; continue; }
      const id = "cl" + (++f.seq);
      f.recent.push({ key, id, at: f.shown, n: 1 });
      if (f.recent.length > 16) f.recent.shift();
      html += this.line(l, id); f.shown++;
    }
    return { html, bumps };
  },
  applyBumps(bumps) {
    for (const id in bumps) {
      const el = document.getElementById(id);
      const rep = el && $(".rep", el);
      if (rep) { rep.hidden = false; rep.textContent = "×" + bumps[id].n; }
    }
  },
  add(lines) {
    LOGBUF.push(...lines); this.trim();
    const log = $("#cs-log"); if (!log) return;
    if ($(".faint", log) && log.childElementCount === 1) log.innerHTML = "";
    const { html, bumps } = this.build(lines);
    log.insertAdjacentHTML("beforeend", html);
    this.applyBumps(bumps);
    while (log.childElementCount > 3000) log.firstElementChild.remove();
    if (consoleState.follow) this.scroll();
  },
  paint() {
    const log = $("#cs-log"); if (!log) return;
    this.fold = { recent: [], shown: 0, seq: this.fold.seq };
    const { html, bumps } = this.build(LOGBUF);
    log.innerHTML = html || `<span class="faint">${this.missing ? "No server log yet. It appears once the server has started." : "Nothing to show."}</span>`;
    this.applyBumps(bumps);
    if (consoleState.follow) this.scroll();
  },
  scroll() { const log = $("#cs-log"); if (log) log.scrollTop = log.scrollHeight; },
};
