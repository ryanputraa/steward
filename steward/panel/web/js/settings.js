"use strict";
// Settings: every server.properties setting with a plain label, and Steward's own settings (Claude, the
// schedule, backups, memory). Changes are collected and saved together.

function fieldInput(attr, kind, extra, v) {
  if (kind === "bool") return `<label class="switch"><input type="checkbox" ${attr} ${v === true || v === "true" ? "checked" : ""}><span></span></label>`;
  if (kind === "int") return `<input type="number" ${attr} value="${esc(v ?? "")}" ${extra ? `min="${extra[0]}" max="${extra[1]}"` : ""}>`;
  if (kind === "choice") {
    const opts = (extra || []).slice();
    if (v != null && v !== "" && !opts.includes(String(v))) opts.push(String(v));
    return `<select ${attr}>${opts.map(o => `<option ${o === String(v) ? "selected" : ""}>${esc(o)}</option>`).join("")}</select>`;
  }
  if (kind === "money") return `<input type="number" ${attr} value="${esc(v ?? "")}" min="0" step="0.05" style="width:110px">`;
  if (kind === "time") return `<input type="text" ${attr} value="${esc(v ?? "")}" placeholder="04:00" inputmode="numeric" style="width:110px">`;
  if (kind === "list") return `<input type="text" ${attr} value="${esc((v || []).join(", "))}">`;
  if (kind === "intlist") return `<input type="text" ${attr} value="${esc((v || []).join(", "))}" style="width:140px">`;
  if (kind === "lines") return `<textarea ${attr} rows="3" spellcheck="false">${esc((v || []).join("\n"))}</textarea>`;
  return `<input type="text" ${attr} value="${esc(v ?? "")}">`;
}
function fieldRow(label, note, input) {
  return `<div class="field"><div class="lbl"><div>${esc(label)}</div>${note ? `<small>${esc(note)}</small>` : ""}</div>${input}</div>`;
}

Pages.settings = {
  async render(el) {
    el.innerHTML = `<div class="faint">Loading…</div>`;
    const d = await load("settings");
    if (current !== "settings") return;
    if (failed(d)) { el.innerHTML = notice(d.error, "err"); return; }
    this.d = d; this.dirty = { props: {}, steward: {} };
    const propField = f => {
      const [key, label, kind, extra, note] = f;
      return fieldRow(label, note, fieldInput(`data-prop="${esc(key)}" data-kind="${kind}"`, kind, extra, d.props[key] ?? ""));
    };
    const stewField = f => {
      const [key, label, kind, extra, note] = f;
      let n = note;
      if (key === "server.memory_gb" && d.total_ram) n = `${note}. This computer has ${d.total_ram} GB; leave a few for everything else`;
      return fieldRow(label, n, fieldInput(`data-st="${esc(key)}" data-kind="${kind}"`, kind, extra, d.steward[key]));
    };
    const props = d.props_file
      ? d.sections.map(s => `<div class="section-title">${esc(s.title)}</div><div class="card">${s.fields.map(propField).join("")}</div>`).join("")
        + (d.other.length ? `<div class="section-title">Other server.properties</div>
          <div class="card"><details><summary class="muted" style="cursor:pointer">${d.other.length} more settings</summary>
          ${d.other.map(k => fieldRow(k, "", `<input type="text" data-prop="${esc(k)}" data-kind="text" value="${esc(d.props[k] ?? "")}">`)).join("")}
          </details></div>` : "")
      : `<div class="section-title">Server</div>${notice("There's no server.properties yet. It's made the first time the server starts; its settings show here after that.")}`;
    el.innerHTML = props
      + d.steward_sections.map(s => `<div class="section-title">${esc(s.title)}</div><div class="card">${s.fields.map(stewField).join("")}</div>`).join("")
      + `<div class="savebar hidden" id="st-bar"><span class="msg" id="st-msg">Unsaved changes</span><button class="btn ghost" id="st-undo">Undo</button><button class="btn primary" id="st-save">Save</button></div>`;
    const val = i => i.type === "checkbox" ? i.checked : i.value;
    $$("[data-prop]", el).forEach(i => i.addEventListener(i.type === "checkbox" || i.tagName === "SELECT" ? "change" : "input", () => {
      const v = val(i); this.dirty.props[i.dataset.prop] = i.type === "checkbox" ? String(v) : v; this.show();
    }));
    $$("[data-st]", el).forEach(i => i.addEventListener(i.type === "checkbox" || i.tagName === "SELECT" ? "change" : "input", () => {
      this.dirty.steward[i.dataset.st] = val(i); this.show();
    }));
    $("#st-undo").onclick = () => this.render(el);
    $("#st-save").onclick = () => this.save(el);
  },
  show() { $("#st-bar").classList.remove("hidden"); $("#st-msg").textContent = "Unsaved changes"; },
  async save(el) {
    const r = await act("settings", this.dirty, null);
    if (!r.ok) { $("#st-msg").textContent = (r.errors || [r.error]).join(" · "); return; }
    if (r.needs_restart && r.needs_restart.length) {
      const yes = await confirmBox("Saved", `These apply after the server restarts: ${r.needs_restart.join(", ")}. Restart now?`, "Restart now");
      if (yes) { go("status"); serverAction("restart"); return; }
    } else toast("Saved.");
    this.render(el);
  },
};
