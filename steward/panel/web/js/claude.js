"use strict";
// Claude: the panel's own conversation with Claude. Answers show here only, never in the game.

const QUICK = [
  ["What's lagging?", "Is the server lagging right now? Check TPS and what's loaded, work out what or whose base is responsible if anything is, and tell me what you'd do about it. Don't change anything yet."],
  ["Check today's log", "Look through today's server log and tell me about anything that went wrong or looks off."],
  ["Today on the server", "Summarise what's been happening on the server today: who played, for how long, and anything notable in chat."],
  ["Make a backup", "Make a backup now and tell me when it's done."],
];
const claudeState = { pending: null, count: 0 };   // pending: {text, time} until it shows in the history

Pages.claude = {
  render(el) {
    el.innerHTML = `
      <div class="talk">
        <div id="cl-note"></div>
        <div class="row wrap" style="gap:8px;margin-bottom:8px">
          <div class="claude-dot" id="cl-dot"></div><b id="cl-word">…</b><span class="faint" id="cl-sub"></span>
          <span class="sp"></span>
          <button class="btn small" id="cl-stop" disabled>Stop</button>
          <button class="btn small ghost" id="cl-forget">Start fresh</button>
          <button class="btn small ghost" id="cl-opts">Options</button>
        </div>
        <div class="convo" id="cl-convo"><div class="faint">Loading…</div></div>
        <div class="chips-row" id="cl-quick">${QUICK.map(([t, q], i) => `<button class="btn small ghost" data-q="${i}">${esc(t)}</button>`).join("")}</div>
        <form class="chat-bar mt" id="cl-form">
          <textarea id="cl-text" rows="2" placeholder="Ask Claude anything about the server: why did it lag at 9pm? Give Alex a diamond pickaxe. Add a /spawn command…"></textarea>
          <button class="btn claude" type="submit" id="cl-send">Send</button>
        </form>
      </div>`;
    const send = async text => {
      text = (text || "").trim(); if (!text) return;
      const r = await act("claude", { action: "ask", text }, null);
      if (r.ok) { claudeState.pending = { text, time: Date.now() }; $("#cl-text").value = ""; this.paint(); setTimeout(() => this.poll(), 800); }
    };
    $("#cl-form").onsubmit = e => { e.preventDefault(); send($("#cl-text").value); };
    $("#cl-text").onkeydown = e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send($("#cl-text").value); } };
    $$("[data-q]").forEach(b => b.onclick = () => send(QUICK[+b.dataset.q][1]));
    $("#cl-stop").onclick = () => act("claude", { action: "stop" }, "Told Claude to stop.");
    $("#cl-forget").onclick = async () => {
      if (await confirmBox("Start a fresh conversation?", "Claude forgets this conversation (its notes stay). Chat in the game isn't affected.", "Start fresh")) {
        const r = await act("claude", { action: "forget" }, "Claude starts fresh.");
        if (r.ok) this.poll();
      }
    };
    $("#cl-opts").onclick = () => claudeOptions();
  },
  every: 2500,
  async poll() {
    const d = await load("claude?n=120");
    if (current !== "claude") return;
    this.data = d;
    if (failed(d)) { $("#cl-note").innerHTML = notice(d.error, "err"); $("#cl-convo").innerHTML = ""; return; }
    $("#cl-note").innerHTML = d.running ? "" : notice(d.message || "Claude isn't running.");
    $("#cl-send").disabled = !d.running;
    const s = d.status || {};
    $("#cl-dot").className = `claude-dot ${s.running ? "awake" : ""} ${s.busy ? "busy" : ""}`;
    $("#cl-word").textContent = s.running ? (s.busy ? "Working" : "Ready") : "Not running";
    $("#cl-sub").textContent = s.running ? [s.model ? `${s.model}` : "", s.persona ? `as ${s.persona}` : ""].filter(Boolean).join(" · ") : "";
    $("#cl-stop").disabled = !s.busy;
    this.paint();
  },
  paint() {
    const d = this.data; if (!d || failed(d)) return;
    const box = $("#cl-convo"); if (!box) return;
    const hist = d.history || [];
    const p = claudeState.pending;
    if (p && (hist.some(h => h.role === "user" && h.text.trim() === p.text) || Date.now() - p.time > 60 * 60000)) claudeState.pending = null;
    let html = hist.map(h => {
      const cls = h.role === "user" ? "in" : h.role === "error" ? "err" : "out";
      const who = h.role === "user" ? "You" : h.role === "error" ? "Problem" : "Claude";
      return `<div class="meta ${cls === "in" ? "in" : ""}">${who} · ${esc(fmtDate(h.ts))}</div>
        <div class="bubble ${cls}">${h.role === "user" ? esc(h.text) : linkify(h.text)}</div>`;
    }).join("");
    if (claudeState.pending) html += `<div class="meta in">You · just now</div><div class="bubble in">${esc(claudeState.pending.text)}</div>`;
    const last = hist[hist.length - 1];
    if (claudeState.pending || ((d.status || {}).busy && last && last.role === "user"))
      html += `<div class="typing"><i></i><i></i><i></i> Claude is working on it</div>`;
    if (!html) html = `<div class="faint">No conversation yet. Ask Claude about the server, the pack or the players, or to change something. It asks before anything that would interrupt everyone.</div>`;
    const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 60;
    const n = hist.length + (claudeState.pending ? 1 : 0);
    if (box.dataset.html !== html) { box.innerHTML = html; box.dataset.html = html; }
    if (atBottom || n !== claudeState.count) box.scrollTop = box.scrollHeight;
    claudeState.count = n;
  },
};

async function claudeOptions() {
  const d = await load("settings");
  if (failed(d)) { toast(d.error, true); return; }
  const v = d.steward, sec = d.steward_sections.find(s => s.title === "Claude in the game");
  const personas = (sec.fields.find(f => f[0] === "bridge.persona") || [])[3] || [v["bridge.persona"]];
  modal(`<h3>Claude options</h3>
    <div class="field"><div class="lbl"><div>Listening in public chat</div><small>Off: players' chat is ignored. /claude, this panel and the watchdog still work</small></div>
      <label class="switch"><input type="checkbox" id="co-listen" ${v["bridge.listening"] ? "checked" : ""}><span></span></label></div>
    <div class="field"><div class="lbl"><div>Character</div><small>How Claude chats in the game</small></div>
      <select id="co-persona">${personas.map(p => `<option ${p === v["bridge.persona"] ? "selected" : ""}>${esc(p)}</option>`).join("")}</select></div>
    <div class="field"><div class="lbl"><div>Cheat guard</div><small>Soft asks first; hard refuses and helps the legit way. Not applied to this panel</small></div>
      <select id="co-guard">${["off", "soft", "hard"].map(g => `<option ${g === v["bridge.guard"] ? "selected" : ""}>${g}</option>`).join("")}</select></div>
    <p class="faint" style="font-size:12px">More in Settings: the model, wake words and what ops may do.</p>
    <div class="actions"><button class="btn" data-close>Cancel</button><button class="btn primary" id="co-save">Save</button></div>`, (card, close) => {
    $("#co-save", card).onclick = async () => {
      const r = await act("settings", { steward: { "bridge.listening": $("#co-listen", card).checked, "bridge.persona": $("#co-persona", card).value, "bridge.guard": $("#co-guard", card).value } }, "Saved. It applies from Claude's next message.");
      if (r.ok) close();
    };
  });
}
