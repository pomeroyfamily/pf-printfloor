"use strict";
/* Control panel: start a print (from the printer or a mapped folder), light, speed, temperatures, fans, AMS slots.
   Uses app.js globals ($, esc, api, state, morph) and files.js's Browse (openBrowse). Shown only when the
   printer allows it (Bambu: Developer Mode reported on). */

const panel = { id: null, info: null, files: null, pick: null, busy: false, notes: {}, drafts: {}, saved: {} };
const PANEL_SVG = '<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12M20 18h0"/><circle cx="16" cy="6" r="2"/><circle cx="10" cy="12" r="2"/><circle cx="18" cy="18" r="2"/></svg>';
window.panelBtn = (p) => p.control?.panel
  ? `<button type="button" class="icon-btn panel-btn" data-panel aria-label="Controls: ${esc(p.name)}" title="Controls: start a print, light, temps, fans, AMS">${PANEL_SVG}</button>` : "";

function pnlPrinter() { return state.printers.find((x) => x.id === panel.id); }
function pnlNote(sec, text, err = false) { panel.notes[sec] = { text, err }; pnlRender(); }
const pnlBusyStates = new Set(["printing", "preparing", "paused"]);

async function openPanel(id) {
  panel.id = id; panel.info = null; panel.files = null; panel.pick = null; panel.notes = {}; panel.drafts = {}; panel.saved = {};
  const p = pnlPrinter();
  $("#panelTitle").textContent = p ? `${p.name}: controls` : "Controls";
  $("#panelSub").textContent = p ? `${p.maker} ${p.model}` : "";
  $("#panelBody").innerHTML = `<p class="muted">Loading…</p>`;
  pnlCtl(id);
  // its own popup, like the U1 Remote Screen: Details (where "More controls…" lives) steps aside
  if ($("#detailsDlg").open) $("#detailsDlg").close();
  if (!$("#panelDlg").open) $("#panelDlg").showModal();
  await pnlLoad();
}
window.openPanel = openPanel;

// Pause / Resume / Stop at the top of the popup, kept live by app.js's renderCtl
function pnlCtl(id) {
  if (id !== panel.id) return;
  const p = pnlPrinter();
  const html = p && typeof ctlHTML === "function" ? ctlHTML(p, "panel") : "";
  const el = $("#panelCtl");
  el.hidden = !html;
  if (html) morph(el, `<h3>Print</h3>${html}`);
}
window.panelCtl = pnlCtl;

async function pnlLoad() {
  try { panel.info = await api("GET", `/api/printers/${panel.id}/panel`); }
  catch (err) { $("#panelBody").innerHTML = `<p class="form-error">${esc(err.message)}</p>`; return; }
  pnlRender();
}

function pnlMsg(sec) {
  const n = panel.notes[sec];
  return n ? `<p class="ctl-msg${n.err ? " err" : ""}" role="status">${esc(n.text)}</p>` : "";
}

// A number typed but not sent yet (speed, temperatures, fans): it stays through updates from the printer, its Set button
// lights up, and closing asks first
function pnlNum(key, live, name, unit, attrs) {
  const d = panel.drafts[key], on = d !== undefined;
  return { on, input: `<input type="number" ${attrs} data-draft="${esc(key)}" data-live="${live}" data-name="${esc(name)}" data-unit="${unit}" value="${esc(on ? d.value : live)}"${name ? ` aria-label="${esc(name)}"` : ""}>`,
    btn: (more) => `<button type="button" class="btn${on ? " primary" : ""}" ${more}>Set</button>`,
    tag: `<span class="pnl-unsent"${on ? "" : " hidden"}>Not set yet</span>` };
}
const pnlUnsent = () => Object.values(panel.drafts).map((d) => `${d.name} ${d.value}${d.unit}`);

function pnlSlotOptions(sel) {
  const slots = (panel.info.slots || []).filter((s) => s.present);
  return `<option value="-1">Don't use</option>` + slots.map((s) =>
    `<option value="${s.tray}" ${String(sel) === String(s.tray) ? "selected" : ""}>${esc(s.label)} · ${esc(s.material || "")} ${esc(s.color || "")}</option>`).join("");
}

function pnlStartHTML() {
  const i = panel.info, busy = pnlBusyStates.has(i.state);
  const files = panel.files;
  const pick = panel.pick;
  let chosen = "";
  if (pick) {
    const pl = pick.plates.find((x) => String(x.plate) === String(pick.plate)) || pick.plates[0];
    const map = pick.map[String(pl?.plate)] || {};
    chosen = `<div class="pnl-chosen">
      <div class="pnl-file"><b>${esc(pick.path.split("/").pop())}</b>${pick.sent ? ` <span class="muted">(copied to the printer)</span>` : ""}</div>
      ${pick.plates.length > 1 ? `<label class="field"><span>Plate</span><select id="pnlPlate">${pick.plates.map((x) =>
        `<option value="${x.plate}" ${String(x.plate) === String(pl.plate) ? "selected" : ""}>Plate ${x.plate}</option>`).join("")}</select></label>` : ""}
      ${i.family === "bambu" && pl?.filaments.length ? `<div class="pnl-map"><span class="pnl-lbl">Filament → slot</span>
        ${pl.filaments.map((f) => `<label class="pnl-maprow"><i class="pnl-sw" style="background:${esc(f.color || "#888")}"></i>
          <span>${f.id}. ${esc(f.type)}</span><select data-fid="${f.id}">${pnlSlotOptions(map[f.id] ?? -1)}</select></label>`).join("")}</div>` : ""}
      ${i.family === "bambu" ? `<label class="chk-cb"><input type="checkbox" id="pnlLevel" checked> Bed leveling first</label>` : ""}
      <div class="row-actions"><button type="button" class="btn" data-pa="unpick">Choose another</button>
        <button type="button" class="btn primary" data-pa="start" ${busy || panel.busy ? "disabled" : ""}>Start print</button></div>
    </div>`;
  }
  return `<section class="sec"><h3>Start a print</h3>
    ${busy ? `<p class="note">The printer is ${esc(i.state)}. You can pick a file now and start it when it's free.</p>` : ""}
    ${chosen || `<div class="row-actions pnl-src">
      <button type="button" class="btn" data-pa="files">On the printer</button>
      <button type="button" class="btn" data-pa="browse">From a mapped drive (${esc((i.upload_types || []).join(", "))})</button></div>
      ${files ? (files.length ? `<ul class="pnl-files">${files.map((f, n) => `<li><button type="button" data-file="${n}">
          <span>${esc(f.name)}</span><small class="muted">${esc(f.folder || "")}</small></button></li>`).join("")}</ul>`
        : `<p class="note">No printable files on the printer.</p>`) : ""}`}
    ${i.upload ? `<p class="note">Copying ${esc(i.upload.name)} to the printer…</p>` : ""}
    ${pnlMsg("start")}
  </section>`;
}

function pnlRender() {
  const i = panel.info;
  if (!i) return;
  const p = pnlPrinter();
  if (i.blocked) {
    $("#panelBody").innerHTML = `<p class="note">${esc(i.blocked)}</p>`;
    return;
  }
  const html = [pnlStartHTML()];
  if (i.light !== undefined && i.light !== null || i.family === "bambu") {
    html.push(`<section class="sec"><h3>Light</h3><div class="seg pnl-seg">
      <button type="button" data-pa="light" data-on="1" aria-pressed="${i.light === "on"}">On</button>
      <button type="button" data-pa="light" data-on="0" aria-pressed="${i.light === "off"}">Off</button></div>${pnlMsg("light")}</section>`);
  }
  if (i.speeds) {
    html.push(`<section class="sec"><h3>Speed</h3><div class="seg pnl-seg">${Object.entries(i.speeds).map(([k, v]) =>
      `<button type="button" data-pa="speed" data-level="${k}" aria-pressed="${String(i.speed) === k}">${esc(v)}</button>`).join("")}</div>${pnlMsg("speed")}</section>`);
  } else if ("speed_pct" in i) {
    const n = pnlNum("speed", i.speed_pct ?? 100, "Speed", "%", `id="pnlSpeed" min="10" max="300"`);
    html.push(`<section class="sec"><h3>Speed</h3><div class="pnl-set">${n.input}<span>%</span>
      ${n.btn('data-pa="speedpct"')}${n.tag}</div>${pnlMsg("speed")}</section>`);
  }
  if ((i.heaters || []).length) {
    html.push(`<section class="sec"><h3>Temperatures</h3>${i.heaters.map((h) => {
      const n = pnlNum(`temp:${h.key}`, h.target ? Math.round(h.target) : 0, h.label, " °C", `min="0" max="320" data-heater="${esc(h.key)}"`);
      return `<div class="pnl-set"><span class="pnl-name">${esc(h.label)}</span>${n.input}<span>°C</span>
      ${n.btn(`data-pa="temp" data-key="${esc(h.key)}"`)}${n.tag}</div>`; }).join("")}
      <p class="note">0 turns a heater off.</p>${pnlMsg("temp")}</section>`);
  }
  if ((i.fans || []).length) {
    html.push(`<section class="sec"><h3>Fans</h3>${i.fans.map((f) => {
      const n = pnlNum(`fan:${f.key}`, f.percent ?? 0, f.label, "%", `min="0" max="100" data-fan="${esc(f.key)}"`);
      return `<div class="pnl-set"><span class="pnl-name">${esc(f.label)}</span>${n.input}<span>%</span>
      ${n.btn(`data-pa="fan" data-key="${esc(f.key)}"`)}${n.tag}</div>`; }).join("")}${pnlMsg("fan")}</section>`);
  }
  if ((i.slots || []).length) {
    html.push(`<section class="sec"><h3>AMS slots</h3><p class="note">What's loaded in each slot. Tap one to change it.</p>
      <div class="pnl-slots">${i.slots.map(pnlSlotNow).map((s, n) => `<button type="button" class="pnl-slot" data-pa="slot" data-slot="${n}" aria-haspopup="dialog"
        aria-label="${esc(`${s.label}: ${s.material || "nothing set"}${s.color ? `, ${pnlColorName(s.color)}` : ""}. Change`)}"><b>${esc(s.label)}</b>
        <i class="pnl-sw"${s.color ? ` style="background:${esc(s.color)}"` : ""}></i><span>${esc(s.material || "Nothing set")}</span><small class="muted">Change</small></button>`).join("")}</div>${pnlMsg("slot")}</section>`);
  }
  morph($("#panelBody"), html.join(""));
  if (p) $("#panelSub").textContent = `${p.maker} ${p.model}${i.dev_mode === "on" ? " · Developer Mode on" : ""}`;
}

async function pnlDo(sec, body, draft) {
  const sent = draft && panel.drafts[draft]?.value;
  panel.busy = true;
  pnlNote(sec, "Sending…");
  try {
    const r = await api("POST", `/api/printers/${panel.id}/panel`, body);
    if (draft && panel.drafts[draft]?.value === sent) delete panel.drafts[draft];
    if (draft === "speed") panel.info.speed_pct = body.percent;                 // shown at once; the printer's report follows
    for (const h of panel.info.heaters || []) if (draft === `temp:${h.key}`) h.target = body.target;
    for (const f of panel.info.fans || []) if (draft === `fan:${f.key}`) f.percent = body.percent;
    pnlNote(sec, r.message);
  } catch (err) { pnlNote(sec, err.message, true); }
  panel.busy = false;
  setTimeout(pnlLoadQuiet, 1500);                         // the printer's report catches up
}

async function pnlPickPlates(path, sent, pre) {
  pnlNote("start", "Reading the file…");
  try {
    const r = pre || await api("GET", `/api/printers/${panel.id}/files/plates?path=${encodeURIComponent(path)}`);
    panel.pick = { path: r.path || path, plates: r.plates, plate: r.plates[0]?.plate || 1, map: r.default || {}, sent };
    panel.notes.start = null;
    pnlRender();
  } catch (err) { pnlNote("start", err.message, true); }
}

$("#panelBody").addEventListener("change", (e) => {
  if (e.target.id === "pnlPlate" && panel.pick) { panel.pick.plate = e.target.value; pnlRender(); }
  const fid = e.target.dataset.fid;
  if (fid && panel.pick) {
    const k = String(panel.pick.plate);
    panel.pick.map[k] = { ...(panel.pick.map[k] || {}), [fid]: Number(e.target.value) };
  }
});

$("#panelBody").addEventListener("input", (e) => {
  const t = e.target, k = t.dataset.draft;
  if (!k) return;
  if (t.value === t.dataset.live) delete panel.drafts[k];
  else panel.drafts[k] = { value: t.value, name: t.dataset.name, unit: t.dataset.unit };
  const row = t.closest(".pnl-set"), on = k in panel.drafts;
  row.querySelector(".btn").classList.toggle("primary", on);
  row.querySelector(".pnl-unsent").hidden = !on;
});
$("#panelBody").addEventListener("keydown", (e) => {
  if (e.key === "Enter" && e.target.dataset.draft) { e.preventDefault(); e.target.closest(".pnl-set").querySelector(".btn").click(); }
});

$("#panelBody").addEventListener("click", async (e) => {
  const f = e.target.closest("[data-file]");
  if (f) { const x = panel.files[Number(f.dataset.file)]; panel.files = null; return pnlPickPlates(x.path, false); }
  const b = e.target.closest("[data-pa]");
  if (!b || b.disabled) return;
  const a = b.dataset.pa, i = panel.info;
  if (a === "light") return pnlDo("light", { action: "light", on: b.dataset.on === "1" });
  if (a === "speed") return pnlDo("speed", { action: "speed", level: Number(b.dataset.level) });
  if (a === "speedpct") return pnlDo("speed", { action: "speed", percent: Number($("#pnlSpeed").value) }, "speed");
  if (a === "temp") {
    const v = $(`#panelBody [data-heater="${CSS.escape(b.dataset.key)}"]`).value;
    return pnlDo("temp", { action: "temp", heater: b.dataset.key, target: Number(v) }, `temp:${b.dataset.key}`);
  }
  if (a === "fan") {
    const v = $(`#panelBody [data-fan="${CSS.escape(b.dataset.key)}"]`).value;
    return pnlDo("fan", { action: "fan", fan: b.dataset.key, percent: Number(v) }, `fan:${b.dataset.key}`);
  }
  if (a === "slot") return slotOpen(Number(b.dataset.slot));
  if (a === "files") {
    pnlNote("start", "Reading the printer's files…");
    try { panel.files = await api("GET", `/api/printers/${panel.id}/files`); panel.notes.start = null; pnlRender(); }
    catch (err) { pnlNote("start", err.message, true); }
    return;
  }
  if (a === "browse") { $("#panelPick").value = ""; return openBrowse("panelPick", "print"); }   // Browse lives in files.js
  if (a === "unpick") { panel.pick = null; panel.notes.start = null; return pnlRender(); }
  if (a === "start") return pnlConfirmStart();
});

// Browse picked a file on a mapped drive: copy it to the printer, then show its plates
$("#panelPick").addEventListener("input", async () => {
  const inp = $("#panelPick");
  if (!inp.dataset.loc) return;
  panel.busy = true;
  pnlNote("start", "Copying to the printer… (big files take a minute on Bambu printers)");
  const poll = setInterval(pnlLoadQuiet, 2000);
  try {
    const r = await api("POST", `/api/printers/${panel.id}/send`, { loc: inp.dataset.loc, path: inp.dataset.path });
    await pnlPickPlates(r.path, true, r);
  } catch (err) { pnlNote("start", err.message, true); }
  finally { clearInterval(poll); panel.busy = false; pnlLoadQuiet(); }
});
async function pnlLoadQuiet() {
  try { panel.info = await api("GET", `/api/printers/${panel.id}/panel`); pnlRender(); } catch (_) { /* keep the last */ }
}

function pnlConfirmStart() {
  const pick = panel.pick, p = pnlPrinter();
  const pl = pick.plates.find((x) => String(x.plate) === String(pick.plate)) || pick.plates[0];
  const dlg = $("#stopDlg");
  dlg.dataset.for = ""; dlg.dataset.panelStart = "1";
  $("#stopTitle").textContent = "Start print?";
  $("#stopText").textContent = `Start ${pick.path.split("/").pop()}${pick.plates.length > 1 ? ` (plate ${pl.plate})` : ""} on ${p?.name || "the printer"}? Make sure the plate is clear.`;
  $("#stopYes").textContent = "Start print";
  dlg.showModal();
}
async function pnlStart() {
  const pick = panel.pick, i = panel.info;
  const pl = pick.plates.find((x) => String(x.plate) === String(pick.plate)) || pick.plates[0];
  const map = pick.map[String(pl.plate)] || {};
  const top = Math.max(0, ...pl.filaments.map((f) => f.id));
  const mapping = Array.from({ length: top }, (_, n) => (pl.filaments.some((f) => f.id === n + 1) ? Number(map[n + 1] ?? -1) : -1));
  panel.busy = true;
  pnlNote("start", "Starting…");
  try {
    const r = await api("POST", `/api/printers/${panel.id}/start`, { path: pick.path, plate: pl.plate, mapping,
      bed_leveling: i.family === "bambu" ? $("#pnlLevel")?.checked !== false : true });
    panel.pick = null;
    pnlNote("start", r.message);
  } catch (err) { pnlNote("start", err.message, true); }
  panel.busy = false;
  setTimeout(pnlLoadQuiet, 2000);
}
$("#stopYes").addEventListener("click", (e) => {
  const dlg = $("#stopDlg");
  if (dlg.dataset.panelStart !== "1") return;
  e.stopImmediatePropagation();
  dlg.dataset.panelStart = "";
  dlg.close();
  pnlStart();
}, true);
$("#stopDlg").addEventListener("close", () => {          // back to the Stop wording for the next use
  $("#stopTitle").textContent = "Stop print?"; $("#stopYes").textContent = "Stop print"; $("#stopDlg").dataset.panelStart = "";
});

// buttons that open the panel (card, list row, Details, camera popup) + Developer Mode check (Details)
document.addEventListener("click", async (e) => {
  const b = e.target.closest("[data-panel]");
  if (b) {
    e.stopPropagation();
    const id = b.closest("[data-id]")?.dataset.id || b.closest("[data-ctl-for]")?.dataset.ctlFor || b.dataset.panel;
    if (id) openPanel(id);
    return;
  }
  const d = e.target.closest("[data-devcheck]");
  if (d) {
    d.disabled = true;
    const id = d.dataset.devcheck;
    try {
      const r = await api("POST", `/api/printers/${id}/devmode`);
      ctlNote[id] = { text: r.message, err: r.dev_mode !== "on" };
    } catch (err) { ctlNote[id] = { text: err.message, err: true }; }
    d.disabled = false;
    renderCtl(id);
  }
});
$("#panelDlg").addEventListener("close", () => { panel.id = null; panel.drafts = {}; });

// ---------- one AMS slot in its own box: type and color, then Save sends both
const SLOT_COLORS = [["Black", "#161616"], ["White", "#FFFFFF"], ["Gray", "#8E9089"], ["Red", "#C12E1F"], ["Orange", "#FF6A13"], ["Yellow", "#F4EE2A"],
  ["Green", "#00AE42"], ["Dark green", "#164B35"], ["Light blue", "#56B7E6"], ["Blue", "#0A2CA5"], ["Purple", "#5E43B7"], ["Pink", "#F55A74"], ["Brown", "#7D4E2D"], ["Beige", "#E8DBB7"]];
const pnlColorName = (hex) => SLOT_COLORS.find((c) => c[1] === String(hex).toUpperCase())?.[0] || String(hex).toUpperCase();
const slotKey = (s) => `${s.ams_id}-${s.tray_id}`;
/** A slot as last saved here, until the printer's own report says the same (or half a minute went by). */
function pnlSlotNow(s) {
  const v = panel.saved[slotKey(s)];
  if (!v) return s;
  const told = String(s.material || "").toUpperCase() === v.material && String(s.color || "").toUpperCase() === v.color;
  if (told || Date.now() > v.until) { delete panel.saved[slotKey(s)]; return s; }
  return { ...s, material: v.material, color: v.color };
}
let slot = null;      // { s, material, color, was: { material, color }, busy }
const slotChanged = () => !!slot && (slot.material !== slot.was.material || slot.color !== slot.was.color);

function slotOpen(n) {
  const s = pnlSlotNow(panel.info.slots[n]), kinds = panel.info.materials || [];
  const material = String(s.material || "").toUpperCase(), color = String(s.color || "").toUpperCase();
  slot = { s, was: { material, color }, material, color, busy: false };
  $("#slotTitle").textContent = s.label === "Ext" ? "External spool" : `Slot ${s.label}`;
  $("#slotSub").textContent = pnlPrinter()?.name || "";
  $("#slotKinds").innerHTML = kinds.map((m) => `<button type="button" class="btn" data-m="${esc(m)}">${esc(m)}</button>`).join("");
  $("#slotColors").innerHTML = SLOT_COLORS.map(([name, c]) => `<button type="button" class="slot-color" data-c="${c}" style="background:${c}" aria-label="${name}" title="${name}"></button>`).join("");
  $("#slotMsg").textContent = "";
  slotDraw();
  $("#slotDlg").showModal();
}
function slotDraw() {
  for (const b of $("#slotKinds").children) b.setAttribute("aria-pressed", String(b.dataset.m === slot.material));
  for (const b of $("#slotColors").children) b.setAttribute("aria-pressed", String(b.dataset.c === slot.color));
  $("#slotCustom").value = (slot.color || "#FFFFFF").toLowerCase();
  $("#slotNow").innerHTML = `<i class="pnl-sw"${slot.color ? ` style="background:${esc(slot.color)}"` : ""}></i><b>${esc(slot.material || "Pick a type")}</b>
    <span class="muted">${esc(slot.color ? pnlColorName(slot.color) : "Pick a color")}</span>${slotChanged() ? `<span class="pnl-unsent">Not saved yet</span>` : ""}`;
  const known = (panel.info?.materials || []).includes(slot.material);
  $("#slotSave").disabled = slot.busy || !slotChanged() || !known || !slot.color;
  $("#slotSave").textContent = slot.busy ? "Saving…" : "Save";
}
$("#slotDlg").addEventListener("click", (e) => {
  const m = e.target.closest("[data-m]"), c = e.target.closest("[data-c]");
  if (!slot || slot.busy) return;
  if (m) slot.material = m.dataset.m;
  if (c) slot.color = c.dataset.c;
  if (m || c) slotDraw();
});
$("#slotCustom").addEventListener("input", (e) => { if (slot && !slot.busy) { slot.color = e.target.value.toUpperCase(); slotDraw(); } });
$("#slotSave").addEventListener("click", async () => {
  const mine = slot, id = panel.id, { s, material, color } = mine;
  mine.busy = true; $("#slotMsg").textContent = ""; slotDraw();
  try {
    const r = await api("POST", `/api/printers/${id}/panel`, { action: "slot", ams_id: s.ams_id, tray_id: s.tray_id, material, color });
    if (panel.id !== id) return;
    panel.saved[slotKey(s)] = { material, color, until: Date.now() + 30000 };
    if (slot === mine) { slot = null; $("#slotDlg").close(); }
    pnlNote("slot", r.message === "Done." ? `${s.label} saved: ${material}, ${pnlColorName(color)}.` : `${s.label}: ${r.message}`);
    setTimeout(pnlLoadQuiet, 1500);
  } catch (err) {
    mine.busy = false;
    if (slot === mine) { $("#slotMsg").textContent = `Not saved: ${err.message}`; slotDraw(); }
  }
});

// Closing with something not saved asks first: the ✕, a tap beside the box, Cancel and Esc
let asking = false;
async function pnlLeave(dlg, title, text, stay) {
  if (asking) return;
  asking = true;
  const go = await pfAsk(title, { text, yes: "Leave without saving", no: stay, danger: true });
  asking = false;
  if (go) { if (dlg.id === "slotDlg") slot = null; else panel.drafts = {}; dlg.close(); }
}
function pnlGuard(dlg, dirty, ask) {
  dlg.addEventListener("click", (e) => {
    if ((e.target === dlg || e.target.closest("[data-close]")) && dirty()) { e.preventDefault(); e.stopPropagation(); ask(); }
    else if (e.target === dlg) dlg.close();
  }, true);
  dlg.addEventListener("cancel", (e) => { if (e.target === dlg && dirty()) { e.preventDefault(); ask(); } });
  dlg.addEventListener("keydown", (e) => { if (e.key === "Escape" && dirty()) { e.preventDefault(); ask(); } });   // a browser only lets a page refuse the first Esc's "cancel"
}
pnlGuard($("#slotDlg"), () => slotChanged() && !slot.busy, () =>
  pnlLeave($("#slotDlg"), `${$("#slotTitle").textContent} isn't saved`, `You changed it to ${slot.material || "no type"}, ${slot.color ? pnlColorName(slot.color) : "no color"}.`, "Keep editing"));
pnlGuard($("#panelDlg"), () => pnlUnsent().length > 0, () =>
  pnlLeave($("#panelDlg"), "Not set yet", `The printer doesn't have these: ${pnlUnsent().join(", ")}. Press Set next to each to send it.`, "Go back"));
addEventListener("beforeunload", (e) => { if (panel.id && (slotChanged() || pnlUnsent().length)) e.preventDefault(); });
// cards drawn before this file loaded don't have the button yet
if (typeof renderAll === "function" && state.printers.length) renderAll();
