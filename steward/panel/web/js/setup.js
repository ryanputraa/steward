"use strict";
// Setup wizard: Claude, the server (a modpack or a plain loader), the Minecraft EULA, installing with live
// progress, the first start, and opening it to friends. Where you are is kept, so closing the window midway is fine.

const STEPS = ["Claude", "Server", "EULA", "Install", "First start", "Friends"];
const LOADERS = [["vanilla", "Vanilla", "Minecraft as Mojang ships it"], ["fabric", "Fabric", "Light and quick; most newer mods"],
  ["neoforge", "NeoForge", "Most big modpacks on 1.20.2 and later"], ["forge", "Forge", "Older modpacks"],
  ["quilt", "Quilt", "Fabric-compatible"], ["paper", "Paper", "Plugins, not mods; fast vanilla"]];
const wiz = Object.assign({ step: 0, mode: "pack", source: "modrinth", query: "", pack: null, version: null, loader: "fabric", mc: "", loaderVersion: "",
  job: null, jobKind: null, claudeJob: null }, JSON.parse(localStorage.getItem("setup") || "{}"));
const saveWiz = () => localStorage.setItem("setup", JSON.stringify(wiz));
const wizData = { setup: null, results: null, versions: null, mcVersions: null, loaderVersions: null, job: null, claudeJob: null, check: null };

Pages.setup = {
  async render(el) {
    el.innerHTML = `<div class="wizard"><div class="steps" id="wz-steps"></div><div class="card" id="wz-body"><div class="faint">Loading…</div></div>
      <div class="wizard-nav"><button class="btn" id="wz-back">Back</button><button class="btn primary" id="wz-next">Next</button></div></div>`;
    $("#wz-back").onclick = () => this.goStep(wiz.step - 1);
    $("#wz-next").onclick = () => this.goStep(wiz.step + 1);
    await this.refresh();
    this.paint();
  },
  every: 1500,
  async poll() {
    if (wiz.step === 0 && wiz.claudeJob) await this.pollJob("claudeJob");
    if (wiz.step === 3 && wiz.job) await this.pollJob("job");
    if (wiz.step === 4) this.paintStart();
  },
  async refresh() {
    const d = await load("setup");
    wizData.setup = failed(d) ? { error: d.error } : d;
  },
  goStep(n) {
    if (n < 0) return;
    if (n >= STEPS.length) { localStorage.setItem("setupDone", "1"); go("status"); return; }
    wiz.step = n; saveWiz(); this.paint();
  },
  steps() {
    const s = wizData.setup || {};
    const done = [s.claude && s.claude.installed && (s.claude.api_key_set || s.claude.logged_in), !!(wiz.pack && wiz.version) || (wiz.mode === "loader" && wiz.mc) || s.installed,
      !!s.eula, !!s.installed, !!s.rcon_ok, false];
    $("#wz-steps").innerHTML = STEPS.map((t, i) => `<button class="step-chip ${i === wiz.step ? "on" : ""} ${done[i] ? "done" : ""}" data-step="${i}"><span class="n">${done[i] ? "✓" : i + 1}</span>${t}</button>`).join("");
    $$("[data-step]").forEach(b => b.onclick = () => this.goStep(+b.dataset.step));
    $("#wz-back").disabled = wiz.step === 0;
    $("#wz-next").textContent = wiz.step === STEPS.length - 1 ? "Finish" : "Next";
  },
  paint() {
    if (current !== "setup" || !$("#wz-body")) return;
    this.steps();
    const s = wizData.setup;
    const body = $("#wz-body");
    if (s && s.error) { body.innerHTML = notice(s.error, "err"); return; }
    [this.stepClaude, this.stepServer, this.stepEula, this.stepInstall, this.stepStart, this.stepFriends][wiz.step].call(this, body, s || {});
  },

  // 1. Claude
  stepClaude(body, s) {
    const c = s.claude;
    $("#wz-next").disabled = false;
    if (!c) { body.innerHTML = `<h2>Claude</h2>${notice(s.errors && s.errors.claude || "Claude setup isn't available.", "err")}`; return; }
    const job = wizData.claudeJob;
    const signedIn = c.auth === "api_key" ? c.api_key_set : c.logged_in;
    body.innerHTML = `<h2>Claude</h2>
      <p class="muted">Steward uses Claude Code, Anthropic's command-line Claude, as its brain. You can use your Claude account (Pro or Max) or an API key from the Claude Console.</p>
      ${c.installed ? notice(`Claude Code ${c.version || ""} is installed${c.path ? " at " + c.path : ""}.`, "ok")
        : `${notice("Claude Code isn't installed yet.")}<div class="row mt"><button class="btn primary" id="wz-cinstall" ${wiz.claudeJob ? "disabled" : ""}>Install Claude Code</button></div>${jobBox(job)}`}
      ${c.git_help ? notice(c.git_help, "err") : ""}
      ${c.installed ? `
      <div class="choice-row mt">
        <button class="choice ${c.auth !== "api_key" ? "on" : ""}" id="wz-acc"><b>My Claude account</b><span class="muted">Uses your plan's limits. Log in once in a terminal.</span></button>
        <button class="choice ${c.auth === "api_key" ? "on" : ""}" id="wz-key"><b>An API key</b><span class="muted">Pay as you go, from the Claude Console.</span></button>
      </div>
      <div id="wz-auth" class="mt"></div>
      ${signedIn ? notice(c.auth === "api_key" ? "An API key is saved." : "You're logged in.", "ok") : c.logged_in === false && c.auth !== "api_key" ? notice("Not logged in yet.") : ""}
      ${wizData.check ? notice(wizData.check.detail || (wizData.check.ok ? "Claude answered." : "Claude didn't answer."), wizData.check.ok ? "ok" : "err") : ""}
      <div class="row mt"><button class="btn" id="wz-check">Check that Claude works</button></div>` : ""}
      <p class="faint" style="font-size:12px">You can skip this and set it up later; the server runs without Claude, but nobody can ask it anything.</p>`;
    const inst = $("#wz-cinstall");
    if (inst) inst.onclick = async () => {
      const r = await act("setup", { action: "install", kind: "claude", spec: {} }, null);
      if (r.ok) { wiz.claudeJob = r.job; saveWiz(); this.paint(); }
    };
    if (!c.installed) return;
    const showAuth = mode => {
      $("#wz-acc").classList.toggle("on", mode === "account"); $("#wz-key").classList.toggle("on", mode === "api_key");
      $("#wz-auth").innerHTML = mode === "account" ? `<p class="muted" style="margin:0">To log in with your account:</p><pre class="help">${esc(s.login_help || "")}</pre>
          ${c.api_key_set ? `<div class="row wrap">${notice("An API key is saved, and it's used instead of your account while it's there.")}<button class="btn small" id="wz-unkey">Remove the key</button></div>` : ""}`
        : `<div class="row wrap"><input type="password" id="wz-apikey" placeholder="${c.api_key_set ? "Replace the saved key" : "Paste your API key"}" autocomplete="off" style="flex:1 1 240px">
          <button class="btn primary" id="wz-savekey">Save key</button>${c.api_key_set ? `<button class="btn ghost" id="wz-unkey">Remove</button>` : ""}</div>
          <p class="faint" style="font-size:12px;margin:8px 0 0">The key is kept on this computer only, in Steward's secrets folder.</p>`;
      const sk = $("#wz-savekey");
      if (sk) sk.onclick = async () => {
        const key = $("#wz-apikey").value.trim(); if (!key) return;
        const r = await act("setup", { action: "set_key", key }, "Key saved.");
        if (r.ok) { await this.refresh(); this.paint(); }
      };
      const uk = $("#wz-unkey");
      if (uk) uk.onclick = async () => { const r = await act("setup", { action: "clear_key" }, "Key removed."); if (r.ok) { await this.refresh(); this.paint(); } };
    };
    showAuth(c.auth === "api_key" ? "api_key" : "account");
    $("#wz-acc").onclick = () => showAuth("account");
    $("#wz-key").onclick = () => showAuth("api_key");
    $("#wz-check").onclick = async () => {
      $("#wz-check").disabled = true; $("#wz-check").textContent = "Checking…";
      const r = await act("setup", { action: "check" }, null);
      wizData.check = r.ok ? r.check : { ok: false, detail: r.error };
      await this.refresh(); this.paint();
    };
  },

  // 2. Server
  stepServer(body, s) {
    $("#wz-next").disabled = !((wiz.mode === "pack" && wiz.pack && wiz.version) || (wiz.mode === "loader" && wiz.mc && (wiz.loader === "vanilla" || wiz.loaderVersion)) || s.installed);
    body.innerHTML = `<h2>What to run</h2>
      ${s.installed ? notice("A server is already installed in " + s.server_dir + ". You can skip ahead, or pick something new to install over it.", "ok") : ""}
      <div class="choice-row mt">
        <button class="choice ${wiz.mode === "pack" ? "on" : ""}" data-mode="pack"><b>A modpack</b><span class="muted">From Modrinth or CurseForge: the mods, configs and the right loader, ready to go.</span></button>
        <button class="choice ${wiz.mode === "loader" ? "on" : ""}" data-mode="loader"><b>A plain server</b><span class="muted">Vanilla, or a loader you add mods to yourself.</span></button>
      </div><div id="wz-pick" class="mt"></div>`;
    $$("[data-mode]").forEach(b => b.onclick = () => { wiz.mode = b.dataset.mode; saveWiz(); this.paint(); });
    if (wiz.mode === "pack") this.pickPack($("#wz-pick")); else this.pickLoader($("#wz-pick"));
  },
  pickPack(el) {
    el.innerHTML = `<form class="row wrap" id="wz-search">
        <select id="wz-source"><option value="modrinth" ${wiz.source === "modrinth" ? "selected" : ""}>Modrinth</option><option value="curseforge" ${wiz.source === "curseforge" ? "selected" : ""}>CurseForge</option></select>
        <input type="text" id="wz-q" placeholder="Search modpacks, like All the Mods or Cobblemon" value="${esc(wiz.query)}" style="flex:1 1 220px">
        <button class="btn" type="submit">Search</button></form>
      <div id="wz-cfkey"></div>
      ${wiz.pack ? `<div class="notice ok mt">Picked: <b>${esc(wiz.pack.title)}</b>${wiz.version ? ", version " + esc(wiz.version.name) : ""}</div>` : ""}
      <div id="wz-versions" class="mt"></div>
      <div class="packs mt" id="wz-results">${wizData.results ? "" : `<div class="faint">Search to see modpacks.</div>`}</div>`;
    $("#wz-source").onchange = () => { wiz.source = $("#wz-source").value; saveWiz(); this.paintCfKey(); };
    $("#wz-search").onsubmit = async e => {
      e.preventDefault();
      wiz.source = $("#wz-source").value; wiz.query = $("#wz-q").value.trim(); saveWiz();
      if (wiz.source === "curseforge" && (wizData.setup || {}).curseforge_key !== "set") { this.paintCfKey(true); return; }
      $("#wz-results").innerHTML = `<div class="faint">Searching…</div>`;
      const d = await load(`setup/packs?source=${encodeURIComponent(wiz.source)}&q=${encodeURIComponent(wiz.query)}`);
      wizData.results = failed(d) ? { error: d.error, need_key: d.need_key } : d.results;
      this.paintResults();
    };
    this.paintCfKey();
    this.paintResults();
    this.paintVersions();
  },
  // CurseForge needs the user's own API key; ask for it when CurseForge is picked and none is saved
  paintCfKey(nudge) {
    const box = $("#wz-cfkey"); if (!box) return;
    const s = wizData.setup || {};
    if (wiz.source !== "curseforge") { box.innerHTML = ""; return; }
    const url = s.curseforge_key_url || "https://console.curseforge.com/";
    if (s.curseforge_key === "set") {
      box.innerHTML = `<div class="row wrap mt" style="gap:8px"><span class="badge green">CurseForge API key set</span><span class="sp"></span>
        <button class="btn small ghost" id="wz-cf-change">Replace</button><button class="btn small ghost" id="wz-cf-clear">Remove</button></div>`;
      $("#wz-cf-change").onclick = () => { wizData.cfReplace = true; this.cfKeyForm(box, url, true); };
      $("#wz-cf-clear").onclick = async () => {
        const r = await act("setup", { action: "clear_curseforge_key" }, "Key removed.");
        if (r.ok) { await this.refresh(); this.paintCfKey(); }
      };
      if (wizData.cfReplace) this.cfKeyForm(box, url, true);
      return;
    }
    this.cfKeyForm(box, url, false, nudge);
  },
  cfKeyForm(box, url, replacing, nudge) {
    box.innerHTML = `<div class="notice mt ${nudge ? "err" : ""}">
        <b>CurseForge needs an API key of your own.</b> Steward doesn't come with one. It's free:
        <a href="${esc(url)}" target="_blank" rel="noopener noreferrer">get one at the CurseForge console</a> (sign in, open API keys, copy the key), then paste it here. Modrinth needs no key.
        <div class="row wrap mt"><input type="password" id="wz-cfkey-in" autocomplete="off" placeholder="${replacing ? "Paste the new key" : "Paste your CurseForge API key"}" style="flex:1 1 240px">
          <button class="btn primary" id="wz-cf-save">Save key</button>${replacing ? `<button class="btn ghost" id="wz-cf-cancel">Cancel</button>` : ""}</div>
        <div class="faint" style="font-size:12px;margin-top:6px">It's kept on this computer only, in Steward's secrets folder, and never shown again.</div></div>`;
    $("#wz-cf-save").onclick = async () => {
      const key = $("#wz-cfkey-in").value.trim(); if (!key) return;
      const r = await act("setup", { action: "set_curseforge_key", key }, "CurseForge key saved.");
      if (r.ok) { wizData.cfReplace = false; await this.refresh(); this.paintCfKey(); }
    };
    const c = $("#wz-cf-cancel"); if (c) c.onclick = () => { wizData.cfReplace = false; this.paintCfKey(); };
  },
  paintResults() {
    const box = $("#wz-results"); if (!box || !wizData.results) return;
    if (wizData.results.need_key) { box.innerHTML = ""; this.paintCfKey(true); return; }
    if (wizData.results.error) { box.innerHTML = notice(wizData.results.error, "err"); return; }
    box.innerHTML = wizData.results.map((p, i) => `<button class="pack ${wiz.pack && wiz.pack.id === p.id && wiz.pack.source === p.source ? "on" : ""}" data-pack="${i}">
        ${p.icon_url ? `<img src="${esc(p.icon_url)}" alt="" loading="lazy" referrerpolicy="no-referrer">` : `<span class="noimg"></span>`}
        <span style="min-width:0"><div class="t">${esc(p.title)}</div><div class="d">${esc(p.description || "")}</div>
        <div class="m">${p.downloads != null ? esc(Number(p.downloads).toLocaleString()) + " downloads · " : ""}${esc((p.loaders || []).map(l => LOADER_NAME[l] || l).join(", "))}${(p.mc_versions || []).length ? " · " + esc(p.mc_versions.slice(-1)[0]) : ""}</div></span></button>`).join("")
      || `<div class="faint">Nothing found. Try other words.</div>`;
    $$("img", box).forEach(img => img.onerror = () => { img.replaceWith(Object.assign(document.createElement("span"), { className: "noimg" })); });
    $$("[data-pack]", box).forEach(b => b.onclick = async () => {
      const p = wizData.results[+b.dataset.pack];
      wiz.pack = { source: p.source || wiz.source, id: p.id, title: p.title, icon_url: p.icon_url }; wiz.version = null; saveWiz();
      wizData.versions = null; this.paint();
      const d = await load(`setup/versions?source=${encodeURIComponent(wiz.pack.source)}&id=${encodeURIComponent(p.id)}`);
      wizData.versions = failed(d) ? { error: d.error, need_key: d.need_key } : d.versions;
      if (wizData.versions.need_key) { await this.refresh(); }
      if (Array.isArray(wizData.versions) && wizData.versions.length) { const v = wizData.versions[0]; wiz.version = { id: v.id, name: v.name }; saveWiz(); }
      this.paint();
    });
  },
  paintVersions() {
    const box = $("#wz-versions"); if (!box || !wiz.pack) return;
    const v = wizData.versions;
    if (!v) { box.innerHTML = wiz.version ? "" : `<div class="faint">Loading versions…</div>`; return; }
    if (v.error) { box.innerHTML = notice(v.error, "err"); return; }
    box.innerHTML = `<div class="field flat"><div class="lbl"><div>Version</div><small>The newest is first. Pick the one your friends have, if they already play it</small></div>
      <select id="wz-ver">${v.map((x, i) => `<option value="${i}" ${wiz.version && wiz.version.id === x.id ? "selected" : ""}>${esc(x.name)}${(x.mc_versions || []).length ? " · Minecraft " + esc(x.mc_versions.join(", ")) : ""}${x.server_pack === false ? " · no server pack" : ""}</option>`).join("")}</select></div>`;
    $("#wz-ver").onchange = e => { const x = v[+e.target.value]; wiz.version = { id: x.id, name: x.name }; saveWiz(); this.paint(); };
  },
  async pickLoader(el) {
    el.innerHTML = `<div class="field"><div class="lbl"><div>Loader</div></div><select id="wz-loader">${LOADERS.map(([v, t, n]) => `<option value="${v}" ${v === wiz.loader ? "selected" : ""}>${t}: ${n}</option>`).join("")}</select></div>
      <div class="field"><div class="lbl"><div>Minecraft version</div></div><select id="wz-mc"><option>Loading…</option></select></div>
      ${wiz.loader !== "vanilla" ? `<div class="field"><div class="lbl"><div>${esc((LOADERS.find(l => l[0] === wiz.loader) || [])[1] || "")} version</div><small>The newest is first</small></div><select id="wz-lv"><option>…</option></select></div>` : ""}
      <div id="wz-lnote"></div>`;
    $("#wz-loader").onchange = e => { wiz.loader = e.target.value; wiz.mc = ""; wiz.loaderVersion = ""; wizData.mcVersions = null; wizData.loaderVersions = null; saveWiz(); this.paint(); };
    if (!wizData.mcVersions || wizData.mcVersions.loader !== wiz.loader) {
      const d = await load("setup/mc_versions?loader=" + encodeURIComponent(wiz.loader));
      wizData.mcVersions = failed(d) ? { loader: wiz.loader, error: d.error } : { loader: wiz.loader, list: d.versions || [] };
    }
    const m = wizData.mcVersions;
    if (!$("#wz-mc")) return;
    if (m.error) { $("#wz-lnote").innerHTML = notice(m.error, "err"); $("#wz-mc").innerHTML = ""; return; }
    if (!wiz.mc && m.list.length) { wiz.mc = m.list[0]; saveWiz(); }
    $("#wz-mc").innerHTML = m.list.map(v => `<option ${v === wiz.mc ? "selected" : ""}>${esc(v)}</option>`).join("");
    $("#wz-mc").onchange = e => { wiz.mc = e.target.value; wiz.loaderVersion = ""; wizData.loaderVersions = null; saveWiz(); this.paint(); };
    if (wiz.loader === "vanilla") { $("#wz-next").disabled = !wiz.mc; return; }
    const key = wiz.loader + "|" + wiz.mc;
    if (!wizData.loaderVersions || wizData.loaderVersions.key !== key) {
      const d = await load(`setup/loader_versions?loader=${encodeURIComponent(wiz.loader)}&mc=${encodeURIComponent(wiz.mc)}`);
      wizData.loaderVersions = failed(d) ? { key, error: d.error } : { key, list: d.versions || [] };
    }
    const lv = wizData.loaderVersions;
    if (!$("#wz-lv")) return;
    if (lv.error) { $("#wz-lnote").innerHTML = notice(lv.error, "err"); return; }
    if (!lv.list.length) { $("#wz-lnote").innerHTML = notice(`There's no ${wiz.loader} for Minecraft ${wiz.mc}. Pick another version.`); }
    if ((!wiz.loaderVersion || !lv.list.includes(wiz.loaderVersion)) && lv.list.length) { wiz.loaderVersion = lv.list[0]; saveWiz(); }
    $("#wz-lv").innerHTML = lv.list.map(v => `<option ${v === wiz.loaderVersion ? "selected" : ""}>${esc(v)}</option>`).join("");
    $("#wz-lv").onchange = e => { wiz.loaderVersion = e.target.value; saveWiz(); };
    $("#wz-next").disabled = !(wiz.mc && wiz.loaderVersion);
  },

  // 3. EULA
  stepEula(body, s) {
    $("#wz-next").disabled = !s.eula;
    body.innerHTML = `<h2>The Minecraft EULA</h2>
      <p class="muted">Every Minecraft server has to agree to Mojang's End User License Agreement. Steward doesn't agree to it for you.</p>
      <p><a href="${esc(s.eula_url)}" target="_blank" rel="noopener noreferrer">Read the Minecraft EULA</a></p>
      ${s.eula ? notice("You've accepted the Minecraft EULA for this server.", "ok") : `
      <label class="check mt"><input type="checkbox" id="wz-eula"><span>I accept the Minecraft EULA</span></label>
      <div class="row mt"><button class="btn primary" id="wz-accept" disabled>Accept and continue</button></div>`}`;
    const box = $("#wz-eula");
    if (!box) return;
    box.onchange = () => { $("#wz-accept").disabled = !box.checked; };
    $("#wz-accept").onclick = async () => {
      if (!box.checked) return;
      const r = await act("setup", { action: "accept_eula", accept: true }, "EULA accepted.");
      if (r.ok) { await this.refresh(); this.goStep(3); }
    };
  },

  // 4. Install
  stepInstall(body, s) {
    const what = wiz.mode === "pack" ? (wiz.pack ? `${wiz.pack.title}${wiz.version ? " " + wiz.version.name : ""}` : "")
      : wiz.mc ? `${(LOADERS.find(l => l[0] === wiz.loader) || [])[1]} for Minecraft ${wiz.mc}${wiz.loaderVersion ? " (" + wiz.loaderVersion + ")" : ""}` : "";
    const job = wizData.job;
    const running = wiz.job && (!job || job.state === "running");
    $("#wz-next").disabled = !((s.installed && s.eula) || (job && job.state === "done" && s.eula));
    body.innerHTML = `<h2>Install</h2>
      ${what ? `<p>Ready to install <b>${esc(what)}</b> into <span class="mono">${esc(s.server_dir || "")}</span>, with the Java it needs.</p>`
        : notice("Pick a modpack or a plain server first (step 2).")}
      ${!s.eula ? notice("Accept the Minecraft EULA first (step 3).") : ""}
      <div class="row mt"><button class="btn primary" id="wz-install" ${!what || !s.eula || running ? "disabled" : ""}>${job && job.state === "failed" ? "Try again" : s.installed ? "Install again" : "Install"}</button></div>
      ${jobBox(job)}
      ${s.installed && !wiz.job ? notice("A server is installed. You can go on to the first start.", "ok") : ""}
      ${s.installed && !s.eula ? `<div class="notice err mt">The server went into its own folder (<span class="mono">${esc(s.server_dir || "")}</span>), and the Minecraft EULA has to be accepted for it too before it can start.
        <div class="row mt"><button class="btn small" id="wz-eula-again">Accept the EULA for it</button></div></div>` : ""}`;
    const ea = $("#wz-eula-again"); if (ea) ea.onclick = () => this.goStep(2);
    $("#wz-install").onclick = async () => {
      const spec = wiz.mode === "pack" ? { source: wiz.pack.source, id: wiz.pack.id, version: wiz.version && wiz.version.id }
        : { loader: wiz.loader, mc_version: wiz.mc, loader_version: wiz.loader === "vanilla" ? "" : wiz.loaderVersion };
      const r = await act("setup", { action: "install", kind: wiz.mode === "pack" ? "pack" : "loader", spec }, null);
      if (r.ok) { wiz.job = r.job; wizData.job = null; saveWiz(); this.paint(); }
    };
  },
  async pollJob(which) {
    const id = wiz[which]; if (!id) return;
    const d = await load("jobs?id=" + encodeURIComponent(id));
    if (failed(d)) { wizData[which] = { state: "failed", step: d.error, progress: 0, log: [] }; wiz[which] = null; saveWiz(); this.paint(); return; }
    const before = wizData[which] && wizData[which].state;
    wizData[which] = d;
    if (d.state !== "running") {
      wiz[which] = null; saveWiz();
      await this.refresh();
      if (d.state === "done") toast(which === "job" ? "Installed." : "Claude Code installed.");
    }
    if (current !== "setup") return;
    if (before !== d.state || d.state !== "running") this.paint();
    else { const box = $("#wz-job"); if (box) box.outerHTML = jobBox(d); }
  },

  // 5. First start
  stepStart(body, s) {
    body.innerHTML = `<h2>First start</h2>
      <p class="muted">The first start makes the world, which takes a few minutes for a big modpack. You can watch it in the console.</p>
      <div id="wz-start"></div>
      <div class="log mt" id="wz-log" style="height:220px;border:1px solid var(--line);border-radius:10px"></div>`;
    this.paintStart();
  },
  async paintStart() {
    const box = $("#wz-start"); if (!box) return;
    const st = STATE.status || "offline";
    $("#wz-next").disabled = false;
    box.innerHTML = st === "online" ? notice(`The server is up${STATE.mc_version ? ", running Minecraft " + STATE.mc_version : ""}. Join it in Minecraft at localhost, or from another computer at this one's address, once your Minecraft name is on the whitelist (Players).`, "ok")
      : st === "starting" ? notice("Starting… this is the slow one; later starts are quicker.")
      : `<div class="row"><button class="btn primary" id="wz-go" ${wizData.setup && !wizData.setup.installed ? "disabled" : ""}>Start the server</button></div>
         ${wizData.setup && !wizData.setup.installed ? notice("Nothing is installed yet (step 4).") : ""}`;
    const b = $("#wz-go");
    if (b) b.onclick = async () => { b.disabled = true; const r = await act("server", { action: "start" }, "Starting the server."); if (!r.ok) b.disabled = false; setTimeout(pollState, 800); };
    const d = await load("log?cursor=" + encodeURIComponent(wizData.logCursor || ""));
    const log = $("#wz-log");
    if (failed(d)) return;
    if (d.reset || !wizData.logCursor) wizData.log = [];
    wizData.logCursor = d.cursor;
    wizData.log = (wizData.log || []).concat(d.lines).slice(-80);
    if (log) { log.innerHTML = wizData.log.map(l => `<span class="l ${esc(l.lvl)} ${esc(l.kind)}">${l.t ? `<span class="tm">${esc(l.t)}</span>` : ""}${esc(l.msg)}</span>`).join("") || `<span class="faint">No server log yet.</span>`; log.scrollTop = log.scrollHeight; }
  },

  // 6. Friends
  stepFriends(body) {
    body.innerHTML = `<h2>Play with friends</h2>
      <p class="muted">Friends on the same Wi-Fi can join straight away with this computer's address. For friends elsewhere, Hosting can ask your router to let them in and give your server an address that keeps working.</p>
      <p>New servers only let in players on the whitelist, you included. Add your own Minecraft name and your friends' names on the <b>Players</b> page. Make yourself an op there too, so Claude will change things on the server when you ask from the game.</p>
      <div class="row wrap mt"><button class="btn primary" id="wz-players">Open Players</button><button class="btn" id="wz-host">Open Hosting</button><button class="btn claude" id="wz-claude">Say hello to Claude</button></div>
      <p class="faint mt" style="font-size:12px">Everything here can be changed later. Setup stays in the menu.</p>`;
    $("#wz-players").onclick = () => { localStorage.setItem("setupDone", "1"); go("players"); };
    $("#wz-host").onclick = () => { localStorage.setItem("setupDone", "1"); go("hosting"); };
    $("#wz-claude").onclick = () => { localStorage.setItem("setupDone", "1"); go("claude"); };
  },
};

function jobBox(job) {
  if (!job) return `<div id="wz-job"></div>`;
  const pct = Math.round((job.progress || 0) * 100);
  const log = (job.log || []).slice(-200).join("\n");
  const tone = job.state === "failed" ? "err" : job.state === "done" ? "ok" : "";
  return `<div id="wz-job" class="mt">
    <div class="row between"><b>${esc(job.state === "done" ? "Done" : job.state === "failed" ? "It didn't work" : job.step || "Working…")}</b><span class="faint">${job.state === "running" ? pct + "%" : ""}</span></div>
    <div class="progress mt"><i style="width:${job.state === "done" ? 100 : pct}%"></i></div>
    ${job.state !== "running" && job.step ? `<div class="mt">${notice(job.step, tone)}</div>` : ""}
    ${log ? `<details class="mt" ${job.state === "failed" ? "open" : ""}><summary class="muted" style="cursor:pointer">Details</summary><div class="joblog mt">${esc(log)}</div></details>` : ""}
  </div>`;
}
