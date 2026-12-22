"use strict";
// Steward control panel: shared helpers and the page shell. Plain JavaScript, no libraries, nothing from the
// internet, so it works on a LAN with no connection. Each page lives in its own file and adds itself to Pages.

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const ICONS = {
  status: '<path d="M3 11l9-8 9 8v9a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z"/>',
  players: '<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75"/>',
  console: '<path d="M4 17l6-6-6-6M12 19h8"/>',
  claude: '<path d="M12 2.5l2.1 6.4 6.4 2.1-6.4 2.1L12 19.5l-2.1-6.4L3.5 11l6.4-2.1z"/><path d="M19 17l.8 2.2L22 20l-2.2.8L19 23l-.8-2.2L16 20l2.2-.8z"/>',
  files: '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
  settings: '<path d="M4 21v-7M4 10V3M12 21v-9M12 8V3M20 21v-5M20 12V3M1 14h6M9 8h6M17 16h6"/>',
  backups: '<path d="M21 8v13H3V8M1 3h22v5H1zM10 12h4"/>',
  changes: '<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5M12 7v5l3 3"/>',
  activity: '<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>',
  costs: '<path d="M12 1v22M17 5H9.5a3.5 3.5 0 0 0 0 7h5a3.5 3.5 0 0 1 0 7H6"/>',
  hosting: '<circle cx="12" cy="12" r="10"/><path d="M2 12h20M12 2a15 15 0 0 1 4 10 15 15 0 0 1-4 10 15 15 0 0 1-4-10 15 15 0 0 1 4-10z"/>',
  setup: '<path d="M15 4V2M15 16v-2M8 9h2M20 9h2M17.8 11.8L19 13M17.8 6.2L19 5M3 21l9-9M12.2 6.2L11 5"/>',
  more: '<circle cx="5" cy="12" r="1.6"/><circle cx="12" cy="12" r="1.6"/><circle cx="19" cy="12" r="1.6"/>',
  copy: '<rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/>',
  file: '<path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><path d="M14 3v6h6"/>',
  link: '<path d="M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7l-1.7 1.7M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7l1.7-1.7"/>',
  lock: '<rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/>',
  logout: '<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9"/>',
  up: '<path d="M12 19V5M5 12l7-7 7 7"/>',
  download: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M7 10l5 5 5-5M12 15V3"/>',
  upload: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M17 8l-5-5-5 5M12 3v12"/>',
  plus: '<path d="M12 5v14M5 12h14"/>',
  refresh: '<path d="M21 12a9 9 0 1 1-3-6.7L21 8M21 3v5h-5"/>',
};
const icon = (n, cls = "") => `<svg class="${cls}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${ICONS[n] || ""}</svg>`;

const PAGES = [
  { id: "status", title: "Status" },
  { id: "players", title: "Players" },
  { id: "console", title: "Console" },
  { id: "claude", title: "Claude" },
  { id: "files", title: "Files" },
  { id: "backups", title: "Backups" },
  { id: "changes", title: "Changes" },
  { id: "activity", title: "Activity" },
  { id: "costs", title: "Costs" },
  { id: "settings", title: "Settings" },
  { id: "hosting", title: "Hosting" },
  { id: "setup", title: "Setup" },
];
// phones: four pages in the bar, the rest under More
const tabs = () => ["status", "players", "console", "claude", "more"];
const pageTitle = id => id === "more" ? "More" : (PAGES.find(p => p.id === id) || {}).title || "";

let ME = { local: true };
let STATE = {};
let current = null;
let pageTimer = null;

// ---------- api ----------
async function api(path, body) {
  const opt = body === undefined ? {} : { method: "POST", headers: { "Content-Type": "application/json", "X-Panel": "1" }, body: JSON.stringify(body) };
  let r;
  try {
    r = await fetch("/api/" + path, opt);
  } catch (e) {
    throw new Error("The panel isn't reachable. Is Steward running?");
  }
  if (r.status === 401) { showLogin(); throw new Error("Log in first."); }
  const data = await r.json().catch(() => ({ ok: false, error: "The panel sent an answer it couldn't read." }));
  return data;
}
// a GET whose failure is shown on the page instead of thrown
async function load(path) {
  try { return await api(path); } catch (e) { return { ok: false, error: e.message }; }
}
async function act(path, body, okText) {
  try {
    const r = await api(path, body);
    if (r.ok === false) { toast(r.error || (r.errors || []).join("\n") || "That didn't work.", true); return r; }
    if (okText !== null) toast(okText || r.reply || "Done.");
    return r;
  } catch (e) { toast(e.message, true); return { ok: false, error: e.message }; }
}
// a box explaining why something can't be shown
function notice(text, kind = "") { return `<div class="notice ${kind}">${esc(text)}</div>`; }
function failed(d) { return d && d.ok === false; }

// ---------- formatting ----------
function fmtDur(sec) {
  if (sec == null) return "–";
  sec = Math.max(0, Math.floor(sec));
  const d = Math.floor(sec / 86400), h = Math.floor(sec % 86400 / 3600), m = Math.floor(sec % 3600 / 60);
  if (d) return `${d}d ${h}h`;
  if (h) return `${h}h ${m}m`;
  return `${m}m`;
}
const fmtTicks = t => fmtDur((t || 0) / 20);
function fmtBytes(n) {
  if (n == null) return "–";
  if (n >= 2 ** 30) return (n / 2 ** 30).toFixed(2) + " GB";
  if (n >= 2 ** 20) return (n / 2 ** 20).toFixed(1) + " MB";
  if (n >= 1024) return Math.round(n / 1024) + " KB";
  return n + " B";
}
// times come as epoch seconds, or as text the browser can read
function toEpoch(t) {
  if (t == null || t === "") return null;
  if (typeof t === "number") return t > 1e12 ? t / 1000 : t;
  const n = Number(t);
  if (!isNaN(n)) return n > 1e12 ? n / 1000 : n;
  const d = Date.parse(String(t).replace(" ", "T"));
  return isNaN(d) ? null : d / 1000;
}
function fmtAgo(t) {
  t = toEpoch(t); if (t == null) return "";
  const s = Date.now() / 1000 - t;
  if (s < 60) return "just now";
  if (s < 3600) return Math.floor(s / 60) + " min ago";
  if (s < 86400) return Math.floor(s / 3600) + " h ago";
  return Math.floor(s / 86400) + " d ago";
}
function fmtClock(t) { t = toEpoch(t); return t == null ? "" : new Date(t * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }); }
function fmtDate(t) { t = toEpoch(t); return t == null ? "" : new Date(t * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }); }
const fmtMoney = v => "$" + (Number(v) || 0).toFixed(Math.abs(v) < 1 && v ? 3 : 2);
// a coloured letter instead of a skin from the internet: the panel works offline
function avatar(name, cls = "") {
  let h = 0; for (const c of String(name)) h = (h * 31 + c.charCodeAt(0)) >>> 0;
  return `<span class="avatar ${cls}" style="background:hsl(${h % 360} 45% 42%)">${esc(String(name).replace(/^[.*]/, "").slice(0, 1))}</span>`;
}
const STATUS_TEXT = { online: "Online", offline: "Offline", starting: "Starting", stopping: "Stopping" };
const LOADER_NAME = { vanilla: "Vanilla", fabric: "Fabric", quilt: "Quilt", neoforge: "NeoForge", forge: "Forge", paper: "Paper" };
function linkify(text) {
  return esc(text).replace(/https?:\/\/[^\s<]+[^\s<.,;:!?)\]'"]/g, u => `<a href="${u}" target="_blank" rel="noopener noreferrer">${u}</a>`);
}

// ---------- toasts & modals ----------
function toast(text, err) {
  const el = document.createElement("div");
  el.className = "toast" + (err ? " err" : "");
  el.textContent = text;
  $("#toasts").appendChild(el);
  setTimeout(() => el.remove(), err ? 7000 : 3500);
}
function modal(html, setup) {
  $("#modal-card").innerHTML = html;
  $("#modal").classList.remove("hidden");
  const close = () => $("#modal").classList.add("hidden");
  $$("[data-close]", $("#modal-card")).forEach(b => b.onclick = close);
  if (setup) setup($("#modal-card"), close);
  const first = $("input, textarea", $("#modal-card"));
  if (first) first.focus();
}
$("#modal").addEventListener("click", e => { if (e.target.id === "modal") $("#modal").classList.add("hidden"); });
function confirmBox(title, text, okLabel, danger, extraHtml = "") {
  return new Promise(res => {
    modal(`<h3>${esc(title)}</h3><p class="muted">${esc(text)}</p>${extraHtml}
      <div class="actions"><button class="btn" data-close>Cancel</button><button class="btn ${danger ? "danger" : "primary"}" id="m-ok">${esc(okLabel)}</button></div>`,
      (card, close) => {
        $$("[data-close]", card).forEach(b => b.addEventListener("click", () => res(false)));
        const need = $("[data-require]", card), ok = $("#m-ok", card);
        if (need) { ok.disabled = true; need.onchange = () => { ok.disabled = !need.checked; }; }
        ok.onclick = () => { close(); res(true); };
      });
  });
}
function promptBox(title, text, placeholder, okLabel, value = "") {
  return new Promise(res => {
    modal(`<h3>${esc(title)}</h3>${text ? `<p class="muted">${esc(text)}</p>` : ""}
      <input type="text" id="m-in" style="width:100%" placeholder="${esc(placeholder)}" value="${esc(value)}">
      <div class="actions"><button class="btn" data-close>Cancel</button><button class="btn primary" id="m-ok">${esc(okLabel)}</button></div>`,
      (card, close) => {
        $$("[data-close]", card).forEach(b => b.addEventListener("click", () => res(null)));
        const go = () => { close(); res($("#m-in", card).value); };
        $("#m-ok", card).onclick = go;
        $("#m-in", card).onkeydown = e => { if (e.key === "Enter") go(); };
      });
  });
}

// ---------- shell ----------
const Pages = {};
function buildNav() {
  $("#nav").innerHTML = PAGES.map(p => `<button class="nav-item ${p.id === "claude" ? "claude" : ""}" data-page="${p.id}">${icon(p.id)}<span>${p.title}</span></button>`).join("");
  $("#tabbar").innerHTML = tabs().map(id => `<button class="tab ${id === "claude" ? "claude" : ""}" data-page="${id}">${icon(id)}<span>${pageTitle(id)}</span></button>`).join("");
  $$("[data-page]").forEach(b => b.onclick = () => go(b.dataset.page));
}
async function logout() {
  await api("logout", {}).catch(() => {});
  location.reload();
}
function go(id) {
  if (!Pages[id]) id = "status";
  if (location.hash.split("/")[0] !== "#" + id) history.replaceState(null, "", "#" + id);
  if (current && Pages[current] && Pages[current].leave) Pages[current].leave();
  current = id;
  clearInterval(pageTimer);
  const inMore = !tabs().includes(id);
  $$("[data-page]").forEach(b => {
    const on = b.dataset.page === id || (b.classList.contains("tab") && b.dataset.page === "more" && inMore);
    b.classList.toggle("active", on);
  });
  $("#page-title").textContent = pageTitle(id);
  $("#page").innerHTML = "";
  $("#page").scrollTop = 0;
  const p = Pages[id];
  p.render($("#page"));
  if (p.poll) { p.poll(); pageTimer = setInterval(() => { if (!document.hidden) p.poll(); }, p.every || 3000); }
}
function updatePill() {
  const s = STATE.status || "offline";
  const pill = $("#status-pill");
  pill.className = "pill " + s;
  let text = STATUS_TEXT[s] || s;
  if (s === "online") text += ` · ${(STATE.players || []).length} on`;
  $("span", pill).textContent = text;
  $("#brand-sub").textContent = STATE.pack_name || (STATE.loader ? `${LOADER_NAME[STATE.loader] || STATE.loader} ${STATE.mc_version || ""}` : "Minecraft server");
  const who = ME.local ? "" : `<div class="who"><button class="btn small ghost" id="sb-logout">${icon("logout", "ic")}Log out</button></div>`;
  const ver = [STATE.loader ? (LOADER_NAME[STATE.loader] || STATE.loader) : "", STATE.mc_version ? "Minecraft " + STATE.mc_version : ""].filter(Boolean).join(" · ");
  const key = ver + STATE.memory_gb + who;
  if ($("#sidebar-foot").dataset.key === key) return;
  $("#sidebar-foot").dataset.key = key;
  $("#sidebar-foot").innerHTML = who + esc(ver) + (STATE.memory_gb ? `<br>${esc(STATE.memory_gb)} GB for the server` : "");
  const lo = $("#sb-logout"); if (lo) lo.onclick = logout;
}
async function pollState() {
  try {
    const s = await api("state");
    if (s.ok === false) return;
    STATE = s;
    updatePill();
    if (Pages[current] && Pages[current].onState) Pages[current].onState();
  } catch (e) { /* api() handles login */ }
}

// More (phones)
Pages.more = {
  render(el) {
    const rest = PAGES.filter(p => !tabs().includes(p.id));
    el.innerHTML = `<div class="stack">${rest.map(p => `
      <button class="card row more-item" data-go="${p.id}"><span class="more-ic">${icon(p.id)}</span>${p.title}</button>`).join("")}
      ${ME.local ? "" : `<button class="card row more-item" id="mo-logout"><span class="more-ic">${icon("logout")}</span>Log out</button>`}</div>`;
    $$("[data-go]").forEach(b => b.onclick = () => go(b.dataset.go));
    const lo = $("#mo-logout"); if (lo) lo.onclick = logout;
  },
};
