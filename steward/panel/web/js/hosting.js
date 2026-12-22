"use strict";
// Hosting: how friends reach the server (port forward with UPnP, dynamic DNS, a public address), and how other
// devices reach this panel (the password, LAN access, HTTPS).

function describe(v) {
  if (v == null || v === "") return "–";
  if (v === true) return "on";
  if (v === false) return "off";
  if (typeof v === "object") return Object.entries(v).filter(([, x]) => x !== "" && x != null).map(([k, x]) => `${k.replace(/_/g, " ")}: ${typeof x === "object" ? JSON.stringify(x) : x}`).join(" · ") || "–";
  return String(v);
}

const TOKEN_HELP = {
  duckdns: "Your DuckDNS token, from the top of duckdns.org after you log in.",
  cloudflare: "A Cloudflare API token that can edit DNS (Zone Read and DNS Edit) for this domain.",
  namecheap: "The Dynamic DNS password from Namecheap's Advanced DNS page for this domain (not your account password).",
};

Pages.hosting = {
  async render(el) {
    el.innerHTML = `<div class="faint">Loading…</div>`;
    const d = await load("hosting");
    if (current !== "hosting") return;
    if (failed(d)) { el.innerHTML = notice(d.error, "err"); return; }
    const h = d.hosting, p = d.panel, st = d.status, ddns = h.ddns || {};
    const sec = d.secrets || {}, le = d.lets_encrypt || {}, cert = (st && st.certificate) || {}, dd = st && st.ddns;
    const sw = (attr, on, dis) => `<label class="switch"><input type="checkbox" ${attr} ${on ? "checked" : ""} ${dis ? "disabled" : ""}><span></span></label>`;
    const port = (st && st.game_port) || 25565;
    el.innerHTML = `
      <div class="section-title">Your server right now</div>
      <div class="card">${st ? `
        <div class="kv"><span class="muted">Address on this network</span><b class="mono">${esc((st.lan_ips || []).map(ip => ip + ":" + port).join(", ") || "–")}</b></div>
        <div class="kv"><span class="muted">This network's public IP</span><b class="mono">${esc(st.public_ip || "–")}</b></div>
        <div class="kv"><span class="muted">Address for friends</span><b class="mono">${esc(st.public_address || "not set")}</b></div>
        <div class="kv"><span class="muted">Port forward (UPnP)</span><b>${esc(describe(st.upnp))}</b></div>
        <div class="kv"><span class="muted">Dynamic DNS</span><b>${esc(describe(st.ddns))}</b></div>
        ${(st.warnings || []).map(w => `<div class="mt">${notice(w, "err")}</div>`).join("")}
        ${(st.firewall || []).length ? `<details class="mt"><summary class="muted" style="cursor:pointer">Friends still can't connect? This computer's firewall</summary>
          <p class="faint" style="font-size:12px">Run these in a terminal with administrator rights (on Windows: right-click PowerShell, Run as administrator):</p>
          <pre class="help">${esc(st.firewall.join("\n"))}</pre></details>` : ""}` : notice(d.status_error || "Hosting status isn't available.", "err")}
      </div>

      <div class="section-title">Open to friends over the internet</div>
      <div class="card">
        <p class="muted" style="margin-top:0">Friends on the same Wi-Fi can join with the network address above. For friends elsewhere, your router has to pass the game port (${port}) on to this computer, and they need an address that finds your home.</p>
        <div class="field"><div class="lbl"><div>Ask the router to forward the game port (UPnP)</div><small>Works with most home routers. If it doesn't, forward port ${port} (TCP) to this computer in the router's settings</small></div>${sw('data-h="upnp"', h.upnp)}</div>
        <div class="field"><div class="lbl"><div>Address for friends</div><small>A domain name or IP address players type in Minecraft. Leave empty to use the public IP</small></div>
          <input type="text" data-h="public_address" value="${esc(h.public_address || "")}" placeholder="play.example.com"></div>
        <div class="row mt"><span class="sp"></span><button class="btn primary" id="ho-save">Save</button></div>
      </div>

      <div class="section-title">Dynamic DNS</div>
      <div class="card">
        <p class="muted" style="margin-top:0">Keeps a domain pointed at your home when the public IP changes, so friends' saved address keeps working.</p>
        <div class="field"><div class="lbl"><div>Provider</div></div>
          <select data-d="provider">${[["", "none"], ["duckdns", "DuckDNS"], ["cloudflare", "Cloudflare"], ["namecheap", "Namecheap"]].map(([v, t]) => `<option value="${v}" ${v === (ddns.provider || "") ? "selected" : ""}>${t}</option>`).join("")}</select></div>
        <div class="field"><div class="lbl"><div>Domain</div></div><input type="text" data-d="domain" value="${esc(ddns.domain || "")}" placeholder="myserver.duckdns.org"></div>
        <div class="field"><div class="lbl"><div>Update it every (minutes)</div></div><input type="number" data-d="every_min" min="5" max="1440" value="${esc(ddns.every_min || 15)}"></div>
        <div class="field"><div class="lbl"><div>Token or password ${sec.ddns_token === "set" ? '<span class="badge green">set</span>' : '<span class="badge">not set</span>'}</div>
          <small>${esc(ddns.provider ? TOKEN_HELP[ddns.provider] || "" : "Pick a provider and save first.")} It's kept in Steward's secrets folder on this computer and never shown again.</small></div>
          <input type="password" id="ho-token" autocomplete="off" placeholder="${sec.ddns_token === "set" ? "Replace the saved one" : "Paste it here"}" ${ddns.provider ? "" : "disabled"}></div>
        ${dd && dd.error ? notice("Last update: " + dd.error, "err") : dd && dd.updated ? `<div class="faint" style="font-size:12px">Last updated ${esc(dd.updated)}${dd.points_at ? ", pointing at " + esc(dd.points_at) : ""}.</div>` : ""}
        <div class="row mt">${sec.ddns_token === "set" ? `<button class="btn ghost" id="ho-token-clear">Remove the token</button>` : ""}<span class="sp"></span><button class="btn primary" id="ho-dsave">Save</button></div>
      </div>

      <div class="section-title">A real certificate for the panel (Let's Encrypt)</div>
      <div class="card">
        <p class="muted" style="margin-top:0">Lets browsers trust the panel over HTTPS from outside without a warning. Needs the address for friends to be a domain name, and port 80 forwarded to this computer. Steward renews it by itself.</p>
        <p style="margin:0 0 8px">Let's Encrypt asks everyone who gets a certificate to accept its Subscriber Agreement. <a href="${esc(le.terms_url)}" target="_blank" rel="noopener noreferrer">Read the Let's Encrypt Subscriber Agreement</a></p>
        ${le.terms_accepted ? notice(`You accepted the Subscriber Agreement${typeof le.terms_accepted === "string" ? " on " + le.terms_accepted : ""}.`, "ok")
          : `<label class="check mt"><input type="checkbox" id="ho-le-terms"><span>I accept the Let's Encrypt Subscriber Agreement</span></label>`}
        <div class="field mt"><div class="lbl"><div>Get and renew a certificate</div><small>${le.terms_accepted ? "Steward asks for it in the background within a few minutes" : "Accept the agreement above first"}</small></div>${sw('data-le="on"', h.lets_encrypt && le.terms_accepted, false)}</div>
        ${cert.present ? `<div class="kv"><span class="muted">Certificate</span><b>${esc(cert.self_signed ? "made by Steward (browsers warn)" : "Let's Encrypt")}${cert.expires ? ", valid until " + esc(cert.expires) : ""}</b></div>` : ""}
        ${le.error ? notice("Last try: " + le.error, "err") : ""}
        <div class="row mt">${le.terms_accepted ? `<button class="btn ghost" id="ho-le-withdraw">Withdraw acceptance</button>` : ""}<span class="sp"></span><button class="btn primary" id="ho-lesave">Save</button></div>
      </div>

      <div class="section-title">This panel on other devices</div>
      <div class="card">
        ${ME.local ? "" : notice("These can only be changed on the computer Steward runs on.")}
        <div class="field flat"><div class="lbl"><div>Password ${d.password_set ? '<span class="badge green">set</span>' : '<span class="badge">not set</span>'}</div>
          <small>Other devices log in with it. Anyone who has it gets the whole panel, so make it a good one.</small></div></div>
        ${ME.local ? `<div class="row wrap"><input type="password" id="ho-pw" placeholder="${d.password_set ? "New password" : "Password"}" autocomplete="new-password" style="flex:1 1 200px">
          <button class="btn" id="ho-pw-set">${d.password_set ? "Change" : "Set"}</button>
          ${d.password_set ? `<button class="btn ghost" id="ho-pw-clear">Turn off</button>` : ""}</div>
          <p class="faint" style="font-size:12px;margin:8px 0 0">Changing or turning off the password logs everyone out.</p>` : ""}
        <div class="field mt"><div class="lbl"><div>Open the panel to other devices</div><small>Phones and other computers on your network, after logging in</small></div>${sw('data-p="remote"', p.remote, !ME.local)}</div>
        <div class="field"><div class="lbl"><div>Also serve the panel over HTTPS (port ${esc(p.https_port)})</div>
          <small>${esc(d.tls.running ? (d.tls.self_signed ? "Running with a certificate Steward made. Browsers warn about it once; that's expected." : "Running.") : (d.tls.reason || "Off."))}</small></div>${sw('data-p="https"', p.https, !ME.local)}</div>
        ${ME.local ? `<div class="row mt wrap"><span class="faint" style="font-size:12px">Access changes apply when Steward restarts. The Minecraft server keeps running.</span><span class="sp"></span><button class="btn ghost" id="ho-relaunch">Restart Steward</button><button class="btn" id="ho-psave">Save</button></div>` : ""}
        <div class="section-title">Panel addresses</div>
        <div class="urls">${d.panel_urls.map(u => `<div class="row"><span class="mono" style="flex:1;word-break:break-all">${esc(u)}</span><button class="btn small ghost icon-btn" data-copy="${esc(u)}" title="Copy">${icon("copy", "ic")}</button></div>`).join("")}</div>
      </div>`;
    $$("[data-copy]", el).forEach(b => b.onclick = () => { navigator.clipboard?.writeText(b.dataset.copy); toast("Copied."); });
    $("#ho-save").onclick = async () => {
      const hosting = {};
      $$("[data-h]", el).forEach(i => hosting[i.dataset.h] = i.type === "checkbox" ? i.checked : i.value.trim());
      const r = await act("hosting", { hosting }, "Saved.");
      if (r.ok) this.render(el);
    };
    $("#ho-dsave").onclick = async () => {
      const body = { hosting: { ddns: {} } };
      $$("[data-d]", el).forEach(i => body.hosting.ddns[i.dataset.d] = i.value.trim());
      const t = $("#ho-token").value.trim();
      if (t) body.ddns_token = t;
      const r = await act("hosting", body, t ? "Saved, with the token." : "Saved.");
      if (r.ok) this.render(el);
    };
    const tc = $("#ho-token-clear");
    if (tc) tc.onclick = async () => {
      if (!(await confirmBox("Remove the dynamic DNS token?", "Steward can't update the domain until you save one again.", "Remove", true))) return;
      const r = await act("hosting", { clear_ddns_token: true }, "Token removed.");
      if (r.ok) this.render(el);
    };
    $("#ho-lesave").onclick = async () => {
      const tick = $("#ho-le-terms"), on = $("[data-le]", el).checked;
      const body = { hosting: { lets_encrypt: on } };
      if (tick && tick.checked) body.accept_le_terms = true;
      if (on && !le.terms_accepted && !(tick && tick.checked)) { toast("Tick \"I accept\" first: Let's Encrypt needs its Subscriber Agreement accepted.", true); return; }
      const r = await act("hosting", body, "Saved.");
      if (r.ok) this.render(el);
    };
    const lw = $("#ho-le-withdraw");
    if (lw) lw.onclick = async () => {
      if (!(await confirmBox("Withdraw your acceptance?", "Steward stops asking Let's Encrypt for certificates. The one you have keeps working until it runs out.", "Withdraw", true))) return;
      const r = await act("hosting", { accept_le_terms: false }, "Done. No more certificates are requested.");
      if (r.ok) this.render(el);
    };
    const psave = $("#ho-psave");
    if (psave) psave.onclick = async () => {
      const panel = {};
      $$("[data-p]", el).forEach(i => panel[i.dataset.p] = i.checked);
      if (panel.remote && !p.remote && !(await confirmBox("Open the panel to other devices?", "Anyone on your network who knows the password can then use the whole panel, including the files and Claude.", "Open it"))) return;
      const r = await act("hosting", { panel }, null);
      if (r.ok) { toast(r.note || "Saved."); this.render(el); }
    };
    const rl = $("#ho-relaunch");
    if (rl) rl.onclick = async () => {
      if (!(await confirmBox("Restart Steward?", "The panel and Claude go away for a few seconds and come back. The Minecraft server keeps running and players stay on.", "Restart"))) return;
      const r = await act("hosting", { restart_steward: true }, null);
      if (r.ok) { toast(r.note || "Restarting Steward."); setTimeout(() => location.reload(), 8000); }
    };
    const set = $("#ho-pw-set");
    if (set) set.onclick = async () => {
      const pw = $("#ho-pw").value;
      if (pw.length < 8) { toast("Use at least 8 characters.", true); return; }
      const r = await act("password", { password: pw }, "Password set.");
      if (r.ok) this.render(el);
    };
    const clr = $("#ho-pw-clear");
    if (clr) clr.onclick = async () => {
      if (!(await confirmBox("Turn off the password?", "Everyone is logged out, and other devices can't use the panel until you set one again.", "Turn off", true))) return;
      const r = await act("password", { clear: true }, "Password is off.");
      if (r.ok) this.render(el);
    };
  },
};
