"use strict";
// Login and start-up.

function showLogin(note) {
  clearInterval(pageTimer);
  $("#app").classList.add("hidden");
  $("#login").classList.remove("hidden");
  if (note) $("#login-note").textContent = note;
  $("#login-pw").focus();
}
$("#login-form").onsubmit = async e => {
  e.preventDefault();
  $("#login-error").textContent = "";
  try {
    const r = await fetch("/api/login", { method: "POST", headers: { "Content-Type": "application/json", "X-Panel": "1" }, body: JSON.stringify({ password: $("#login-pw").value }) });
    const d = await r.json();
    if (!d.ok) { $("#login-error").textContent = d.error || "That didn't work."; return; }
    location.reload();
  } catch (err) { $("#login-error").textContent = "The panel isn't reachable."; }
};

function hashPage() { return location.hash.slice(1).split("/")[0]; }

async function boot() {
  try {
    ME = await (await fetch("/api/me")).json();
  } catch (e) {
    document.body.innerHTML = `<div class="login"><div class="login-card"><h1>Steward isn't running</h1><p class="muted">Start it on the computer it's installed on, then reload this page.</p></div></div>`;
    return;
  }
  if (ME.ok === false && ME.error) {
    document.body.innerHTML = `<div class="login"><div class="login-card"><h1>Wrong address</h1><p class="muted">${esc(ME.error)}</p></div></div>`;
    return;
  }
  if (!ME.authed) { showLogin(ME.password_set ? "Enter the panel password." : "Logging in from other devices is off. Set a password under Hosting on the computer Steward runs on."); return; }
  $("#app").classList.remove("hidden");
  buildNav();
  await pollState();
  let first = hashPage();
  if (!first && ME.setup_needed && !localStorage.getItem("setupDone")) first = "setup";
  go(first || "status");
  setInterval(() => { if (!document.hidden) pollState(); }, 3000);
  setInterval(() => { if (current !== "console" && !document.hidden) Pages.console.poll(); }, 15000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) pollState(); });
  // the address follows the page (and the folder, on Files), so back and forward and pasted links work
  const route = () => {
    const id = hashPage() || "status";
    if (id !== current) return go(id);
    if (id === "files" && hashPath() !== filesState.path) Pages.files.open(hashPath(), true);
  };
  window.addEventListener("hashchange", route);
  window.addEventListener("popstate", route);
}
boot();
