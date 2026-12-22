"use strict";
// Files: everything in the server folder and nothing else on the computer. Deleting moves things to
// .steward_trash, where Put back returns them.

const filesState = { path: localStorage.getItem("filesPath") || "", filter: "", sort: "name", desc: false, data: null };
const joinPath = (a, b) => a ? a + "/" + b : b;
const parentPath = p => p.includes("/") ? p.slice(0, p.lastIndexOf("/")) : "";
const fileUrl = (p, inline) => "/api/files/download?path=" + encodeURIComponent(p) + (inline ? "&inline=1" : "");
function hashPath() {
  const h = location.hash.slice(1);
  return h.startsWith("files/") ? decodeURIComponent(h.slice(6)) : h === "files" ? "" : null;
}
Pages.files = {
  render(el) {
    const fromHash = hashPath();
    if (fromHash !== null && location.hash.length > 6) filesState.path = fromHash;
    el.innerHTML = `
      <div class="card files" id="fl-card">
        <div class="files-head">
          <div class="crumbs" id="fl-crumbs"></div>
          <button class="btn small ghost icon-btn" id="fl-refresh" title="Refresh">${icon("refresh", "ic")}</button>
          <input type="text" id="fl-filter" placeholder="Filter this folder">
        </div>
        <div class="files-tools">
          <button class="btn small" id="fl-up" title="Up a folder">${icon("up", "ic")}<span>Up</span></button>
          <button class="btn small" id="fl-newdir">${icon("plus", "ic")}<span>Folder</span></button>
          <button class="btn small" id="fl-newfile">${icon("plus", "ic")}<span>File</span></button>
          <label class="btn small" id="fl-upload-l">${icon("upload", "ic")}<span>Upload</span><input type="file" id="fl-upload" multiple hidden></label>
          <button class="btn small ghost" id="fl-zip" title="Download this folder as a zip">${icon("download", "ic")}<span>Folder as zip</span></button>
        </div>
        <div id="fl-note"></div>
        <div class="flist-head"><button data-sort="name">Name</button><button data-sort="size">Size</button><button data-sort="mtime">Modified</button><span></span></div>
        <div class="flist" id="fl-list"><div class="faint pad">Loading…</div></div>
      </div>
      <p class="faint foot-note">Everything in the server folder, and nothing else on the computer. Deleting moves things to .steward_trash, where Put back returns them.</p>`;
    $("#fl-up").onclick = () => this.open(parentPath(filesState.path));
    $("#fl-refresh").onclick = () => this.open(filesState.path, true);
    $("#fl-newdir").onclick = () => this.create("mkdir");
    $("#fl-newfile").onclick = () => this.create("newfile");
    $("#fl-upload").onchange = e => { this.upload([...e.target.files]); e.target.value = ""; };
    $("#fl-zip").onclick = async () => {
      const p = filesState.path;
      const big = !p || /^(world|backups|mods)(\/|$)/i.test(p);
      if (big && !(await confirmBox("Download as a zip?", `${p || "The whole server folder"} is big, so this takes a while. It's packed as it downloads.${/^world/i.test(p) || !p ? " While the server runs the world can change mid download; a backup is a cleaner copy." : ""}`, "Download"))) return;
      location.href = fileUrl(p);
    };
    $("#fl-filter").value = filesState.filter;
    $("#fl-filter").oninput = e => { filesState.filter = e.target.value.toLowerCase(); this.paint(); };
    $$("[data-sort]").forEach(b => b.onclick = () => {
      if (filesState.sort === b.dataset.sort) filesState.desc = !filesState.desc; else { filesState.sort = b.dataset.sort; filesState.desc = b.dataset.sort !== "name"; }
      this.paint();
    });
    const card = $("#fl-card");
    card.addEventListener("dragover", e => { if (e.dataTransfer.types.includes("Files")) { e.preventDefault(); card.classList.add("drop"); } });
    card.addEventListener("dragleave", e => { if (!card.contains(e.relatedTarget)) card.classList.remove("drop"); });
    card.addEventListener("drop", e => { e.preventDefault(); card.classList.remove("drop"); this.upload([...e.dataTransfer.files]); });
    this.open(filesState.path, true);
  },
  async open(path, replace) {
    let d;
    try { d = await api("files?path=" + encodeURIComponent(path)); } catch (e) { toast(e.message, true); return; }
    if (current !== "files") return;
    if (d.ok === false) {
      toast(d.error, true);
      if (path) this.open(parentPath(path), true);
      return;
    }
    if (d.path !== filesState.path) filesState.filter = "";
    filesState.path = d.path; filesState.data = d;
    localStorage.setItem("filesPath", d.path);
    const h = "#files" + (d.path ? "/" + d.path.split("/").map(encodeURIComponent).join("/") : "");
    if (location.hash !== h) (replace ? history.replaceState : history.pushState).call(history, null, "", h);
    $("#fl-filter").value = filesState.filter;
    this.paint();
  },
  paint() {
    const d = filesState.data; if (!d) return;
    const parts = d.path ? d.path.split("/") : [];
    $("#fl-crumbs").innerHTML = `<button data-crumb="">${esc(d.root_name || "server")}</button>` + parts.map((p, i) =>
      `<span class="sep">/</span><button data-crumb="${esc(parts.slice(0, i + 1).join("/"))}">${esc(p)}</button>`).join("");
    $$("[data-crumb]").forEach(b => b.onclick = () => this.open(b.dataset.crumb));
    $("#fl-up").disabled = !d.path;
    let note = "";
    if (d.trash) note = `<div class="fnote">Deleted things wait here, in folders named by when they were deleted. Put back returns them where they were; deleting here removes them for good.
      ${d.path.toLowerCase() === ".steward_trash" && d.entries.length ? '<button class="btn small danger" id="fl-empty">Empty the trash</button>' : ""}</div>`;
    else if (d.mods) {
      const on = d.entries.filter(e => /\.jar$/i.test(e.name)).length, off = d.entries.filter(e => /\.jar\.disabled$/i.test(e.name)).length;
      note = `<div class="fnote">${on} mods on${off ? `, ${off} switched off` : ""}. Switching one off or on takes effect at the next restart, and players need the same change.</div>`;
    }
    $("#fl-note").innerHTML = note;
    const empty = $("#fl-empty");
    if (empty) empty.onclick = async () => {
      if (await confirmBox("Empty the trash?", "Everything in it is deleted for good.", "Empty", true)) {
        const r = await act("files", { action: "delete", path: ".steward_trash" }, "Trash emptied.");
        if (r.ok) this.open("");
      }
    };
    $$("[data-sort]").forEach(b => { b.classList.toggle("on", b.dataset.sort === filesState.sort); b.dataset.dir = filesState.desc ? "▼" : "▲"; });
    const f = filesState.filter, k = filesState.sort, dir = filesState.desc ? -1 : 1;
    let items = d.entries.filter(e => !f || e.name.toLowerCase().includes(f));
    items = items.slice().sort((a, b) => (b.dir - a.dir) || dir * (k === "name" ? a.name.localeCompare(b.name, undefined, { numeric: true, sensitivity: "base" }) : ((a[k] || 0) - (b[k] || 0))));
    $("#fl-list").innerHTML = items.map(e => {
      const p = joinPath(d.path, e.name);
      const jar = /\.jar$/i.test(e.name), off = /\.jar\.disabled$/i.test(e.name);
      const badge = d.mods && (jar || off) ? `<span class="badge ${jar ? "green" : ""}">${jar ? "on" : "off"}</span>` : "";
      return `<div class="frow ${e.dir ? "dir" : ""} ${off ? "off" : ""}" data-p="${esc(p)}" data-dir="${e.dir ? 1 : 0}">
        <span class="fic">${icon(e.dir ? "files" : "file")}</span>
        <span class="fname"><span class="n">${esc(e.name)}</span>${badge}${e.link ? `<span class="badge ${e.outside ? "red" : ""}" title="${e.outside ? "Leads outside the server folder: it can't be opened here" : "A link"}">${icon("link", "ic")}${e.outside ? " outside" : ""}</span>` : ""}
          <span class="fmeta">${e.dir || e.size == null ? "" : fmtBytes(e.size) + " · "}${fmtDate(e.mtime)}</span></span>
        <span class="fsize mono">${e.dir || e.size == null ? "" : fmtBytes(e.size)}</span>
        <span class="fdate">${fmtDate(e.mtime)}</span>
        <button class="btn small ghost fmore" data-m="${esc(p)}" title="Actions">${icon("more")}</button>
      </div>`;
    }).join("") || `<div class="faint pad">${f ? "Nothing matches." : "Empty folder."}</div>`;
    $$(".frow").forEach(r => r.onclick = e => {
      if (e.target.closest(".fmore")) return;
      r.dataset.dir === "1" ? this.open(r.dataset.p) : this.view(r.dataset.p);
    });
    $$(".fmore").forEach(b => b.onclick = () => this.menu(b.dataset.m));
  },
  entry(p) { return (filesState.data?.entries || []).find(e => joinPath(filesState.data.path, e.name) === p); },
  menu(p) {
    const d = filesState.data, e = this.entry(p); if (!e) return;
    const parts = p.split("/");
    const inTrash = d.trash, canRestore = inTrash && parts.length >= 3;
    const jar = /\.jar$/i.test(e.name), off = /\.jar\.disabled$/i.test(e.name);
    const b = (a, label, cls = "") => `<button class="btn ${cls}" data-fa="${a}">${label}</button>`;
    modal(`<div class="row">${icon(e.dir ? "files" : "file", "ic big")}<div style="min-width:0"><h3 style="margin:0;word-break:break-all">${esc(e.name)}</h3>
        <div class="sub">${e.dir ? "Folder" : fmtBytes(e.size)}${e.mtime ? " · changed " + fmtDate(e.mtime) : ""}</div></div></div>
      <div class="sheet">
        ${e.dir ? b("open", "Open") : b("view", "Open")}
        ${b("download", e.dir ? "Download as zip" : "Download")}
        ${d.mods && (jar || off) ? b("toggle", jar ? "Switch this mod off" : "Switch this mod on") : ""}
        ${canRestore ? b("restore", "Put back") : ""}
        ${b("rename", "Rename")}
        ${b("delete", inTrash ? "Delete for good" : "Delete", "danger")}
      </div>
      <div class="actions"><button class="btn ghost" data-close>Close</button></div>`, (card, close) => {
      $$("[data-fa]", card).forEach(x => x.onclick = async () => {
        close();
        const a = x.dataset.fa;
        if (a === "open") return this.open(p);
        if (a === "view") return this.view(p);
        if (a === "download") {
          if (e.dir && !(await confirmBox("Download as a zip?", `${e.name} is packed as it downloads.`, "Download"))) return;
          location.href = fileUrl(p); return;
        }
        if (a === "toggle") {
          const r = await act("files", { action: "toggle_mod", path: p }, jar ? `${e.name} is off from the next restart.` : `${e.name.replace(/\.disabled$/i, "")} is on from the next restart.`);
          if (r.ok) this.open(d.path, true); return;
        }
        if (a === "restore") {
          const r = await act("files", { action: "restore", path: p }, null);
          if (r.ok) { toast(`Put back as ${r.path}.`); this.open(d.path, true); } return;
        }
        if (a === "rename") {
          const name = await promptBox("Rename", "", "New name", "Rename", e.name);
          if (name === null || !name.trim() || name === e.name) return;
          const r = await act("files", { action: "rename", path: p, name: name.trim() }, "Renamed.");
          if (r.ok) this.open(d.path, true); return;
        }
        if (a === "delete") {
          const msg = inTrash ? `${e.name} is deleted for good.` : `${e.name} goes to the trash (.steward_trash), where you can put it back.`;
          if (!(await confirmBox(inTrash ? "Delete for good?" : "Delete?", msg, "Delete", true))) return;
          const r = await act("files", { action: "delete", path: p }, inTrash ? "Deleted for good." : "Moved to the trash.");
          if (r.ok) this.open(d.path, true);
        }
      });
    });
  },
  async create(kind) {
    const name = await promptBox(kind === "mkdir" ? "New folder" : "New file", "", "Name", "Create");
    if (name === null || !name.trim()) return;
    const r = await act("files", { action: kind, path: filesState.path, name: name.trim() }, null);
    if (!r.ok) return;
    if (kind === "mkdir") this.open(r.path); else { await this.open(filesState.path, true); this.view(r.path); }
  },
  async upload(list) {
    if (!list.length) return;
    const dir = filesState.path;
    for (const file of list) {
      let r = await this.send(dir, file, false);
      if (r && r.exists) {
        if (!(await confirmBox("Replace it?", `${file.name} is already in ${dir || "the server folder"}.`, "Replace", true))) continue;
        r = await this.send(dir, file, true);
      }
      if (r && r.ok) toast(`Uploaded ${file.name}.`);
      else if (r) toast(r.error || `${file.name} didn't upload.`, true);
    }
    if (current === "files" && filesState.path === dir) this.open(dir, true);
  },
  send(dir, file, overwrite) {
    return new Promise(res => {
      const bar = document.createElement("div");
      bar.className = "upbar";
      bar.innerHTML = `<span class="upname">${esc(file.name)}</span><span class="uptrack"><i></i></span><span class="uppct">0%</span>`;
      ($("#fl-note") || document.body).appendChild(bar);
      const x = new XMLHttpRequest();
      x.open("POST", `/api/files/upload?path=${encodeURIComponent(dir)}&name=${encodeURIComponent(file.name)}${overwrite ? "&overwrite=1" : ""}`);
      x.setRequestHeader("X-Panel", "1");
      x.setRequestHeader("Content-Type", "application/octet-stream");
      x.upload.onprogress = e => { if (e.lengthComputable) { const p = Math.round(e.loaded / e.total * 100); $("i", bar).style.width = p + "%"; $(".uppct", bar).textContent = p + "%"; } };
      x.onload = () => { bar.remove(); if (x.status === 401) { showLogin(); return res(null); } try { res(JSON.parse(x.responseText)); } catch (e) { res({ ok: false, error: "The upload failed." }); } };
      x.onerror = () => { bar.remove(); res({ ok: false, error: `${file.name}: the connection dropped.` }); };
      x.send(file);
    });
  },
  async view(p) {
    let d;
    try { d = await api("files/read?path=" + encodeURIComponent(p)); } catch (e) { toast(e.message, true); return; }
    if (d.ok === false) { toast(d.error, true); return; }
    const wrap = document.createElement("div");
    wrap.className = "editor";
    const top = `<div class="ed-head"><div class="ed-title"><b>${esc(d.name)}</b><span class="faint">${esc(p)}</span></div>
      <span class="sp"></span><a class="btn small ghost" href="${fileUrl(p)}">${icon("download", "ic")}<span>Download</span></a>
      ${d.kind === "text" && !d.readonly ? `<button class="btn small primary" id="ed-save" disabled>Save</button>` : ""}
      <button class="btn small" id="ed-close">Close</button></div>`;
    let body;
    if (d.kind === "image") body = `<div class="ed-img"><img src="${fileUrl(p, true)}" alt=""></div>`;
    else if (d.kind === "binary") body = `<div class="ed-empty"><p class="muted">This file isn't text, so it can't be shown here (${fmtBytes(d.size)}).</p><a class="btn primary" href="${fileUrl(p)}">Download it</a></div>`;
    else body = `${d.note ? `<div class="ed-note ${d.readonly ? "" : "faint"}">${d.readonly ? icon("lock", "ic") : ""}${esc(d.note)}</div>` : ""}
      <textarea id="ed-text" spellcheck="false" ${d.readonly ? "readonly" : ""}></textarea>`;
    wrap.innerHTML = top + body;
    document.body.appendChild(wrap);
    document.body.classList.add("editing");
    const ta = $("#ed-text", wrap);
    let saved = d.text, mtime = d.mtime;
    if (ta) {
      ta.value = d.text;
      if (d.truncated) ta.scrollTop = ta.scrollHeight;
      ta.addEventListener("keydown", e => {
        if (e.key === "Tab" && !ta.readOnly) { e.preventDefault(); const s = ta.selectionStart; ta.setRangeText("  ", s, ta.selectionEnd, "end"); ta.dispatchEvent(new Event("input")); }
      });
    }
    const save = $("#ed-save", wrap);
    const dirty = () => ta && !ta.readOnly && ta.value !== saved;
    if (ta && save) ta.addEventListener("input", () => { save.disabled = !dirty(); });
    const doSave = async (force) => {
      if (!dirty() && !force) return;
      const r = await api("files", { action: "save", path: p, text: ta.value, mtime, force: !!force }).catch(e => ({ ok: false, error: e.message }));
      if (r.conflict) {
        if (await confirmBox("Changed since you opened it", r.error, "Overwrite", true)) return doSave(true);
        return;
      }
      if (!r.ok) { toast(r.error || "That didn't save.", true); return; }
      saved = ta.value; mtime = r.mtime; save.disabled = true;
      toast(`Saved ${d.name}.`);
      if (filesState.path === parentPath(p) && current === "files") this.open(filesState.path, true);
    };
    if (save) save.onclick = () => doSave();
    const keys = e => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s" && save) { e.preventDefault(); doSave(); } if (e.key === "Escape" && !$("#modal:not(.hidden)")) closeEd(); };
    const closeEd = async () => {
      if (dirty() && !(await confirmBox("Close without saving?", "Your changes to this file are lost.", "Close", true))) return;
      wrap.remove(); document.body.classList.remove("editing"); document.removeEventListener("keydown", keys);
    };
    document.addEventListener("keydown", keys);
    $("#ed-close", wrap).onclick = closeEd;
    if (ta && !ta.readOnly) ta.focus();
  },
};
