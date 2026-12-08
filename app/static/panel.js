"use strict";
/* Control panel: start a print (from the printer or a mapped folder), light, speed, temperatures, fans, AMS slots.
   Uses app.js globals ($, esc, api, state, morph) and pq.js's Browse (window.pqOpenBrowse). Shown only when the
   printer allows it (Bambu: Developer Mode reported on). */

const panel = { id: null, info: null, files: null, pick: null, busy: false, notes: {} };
const PANEL_SVG = '<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12M20 18h0"/><circle cx="16" cy="6" r="2"/><circle cx="10" cy="12" r="2"/><circle cx="18" cy="18" r="2"/></svg>';
window.panelBtn = (p) => p.control?.panel
  ? `<button type="button" class="icon-btn panel-btn" data-panel aria-label="Controls: ${esc(p.name)}" title="Controls: start a print, light, temps, fans, AMS">${PANEL_SVG}</button>` : "";

function pnlPrinter() { return state.printers.find((x) => x.id === panel.id); }
function pnlNote(sec, text, err = false) { panel.notes[sec] = { text, err }; pnlRender(); }
const pnlBusyStates = new Set(["printing", "preparing", "paused"]);

async function openPanel(id) {
  panel.id = id; panel.info = null; panel.files = null; panel.pick = null; panel.notes = {};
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
      ${i.family === "bambu" ? `<label class="pq-cb"><input type="checkbox" id="pnlLevel" checked> Bed leveling first</label>` : ""}
      <div class="row-actions"><button type="button" class="btn ghost" data-pa="unpick">Choose another</button>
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
    html.push(`<section class="sec"><h3>Speed</h3><div class="pnl-set"><input type="number" id="pnlSpeed" min="10" max="300" value="${i.speed_pct ?? 100}"><span>%</span>
      <button type="button" class="btn" data-pa="speedpct">Set</button></div>${pnlMsg("speed")}</section>`);
  }
  if ((i.heaters || []).length) {
    html.push(`<section class="sec"><h3>Temperatures</h3>${i.heaters.map((h) => `<div class="pnl-set">
      <span class="pnl-name">${esc(h.label)}</span><input type="number" min="0" max="320" data-heater="${esc(h.key)}" value="${h.target ? Math.round(h.target) : 0}"><span>°C</span>
      <button type="button" class="btn" data-pa="temp" data-key="${esc(h.key)}">Set</button></div>`).join("")}
      <p class="note">0 turns a heater off.</p>${pnlMsg("temp")}</section>`);
  }
  if ((i.fans || []).length) {
    html.push(`<section class="sec"><h3>Fans</h3>${i.fans.map((f) => `<div class="pnl-set">
      <span class="pnl-name">${esc(f.label)}</span><input type="number" min="0" max="100" data-fan="${esc(f.key)}" value="${f.percent ?? 0}"><span>%</span>
      <button type="button" class="btn" data-pa="fan" data-key="${esc(f.key)}">Set</button></div>`).join("")}${pnlMsg("fan")}</section>`);
  }
  if ((i.slots || []).length) {
    html.push(`<section class="sec"><h3>AMS slots</h3><p class="note">What's loaded in each slot, as the printer's screen would set it.</p>
      ${i.slots.map((s, n) => `<div class="pnl-set pnl-slot" data-slot="${n}">
        <span class="pnl-name">${esc(s.label)}</span>
        <select data-k="material">${(i.materials || []).map((m) => `<option ${String(s.material || "").toUpperCase() === m ? "selected" : ""}>${m}</option>`).join("")}</select>
        <input type="color" data-k="color" value="${esc((s.color || "#FFFFFF").toLowerCase())}" aria-label="Color for ${esc(s.label)}">
        <button type="button" class="btn" data-pa="slot">Save</button></div>`).join("")}${pnlMsg("slot")}</section>`);
  }
  morph($("#panelBody"), html.join(""));
  if (p) $("#panelSub").textContent = `${p.maker} ${p.model}${i.dev_mode === "on" ? " · Developer Mode on" : ""}`;
}

async function pnlDo(sec, body) {
  panel.busy = true;
  pnlNote(sec, "Sending…");
  try {
    const r = await api("POST", `/api/printers/${panel.id}/panel`, body);
    pnlNote(sec, r.message);
  } catch (err) { pnlNote(sec, err.message, true); }
  panel.busy = false;
  setTimeout(pnlLoad, 1500);                         // the printer's report catches up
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

$("#panelBody").addEventListener("click", async (e) => {
  const f = e.target.closest("[data-file]");
  if (f) { const x = panel.files[Number(f.dataset.file)]; panel.files = null; return pnlPickPlates(x.path, false); }
  const b = e.target.closest("[data-pa]");
  if (!b || b.disabled) return;
  const a = b.dataset.pa, i = panel.info;
  if (a === "light") return pnlDo("light", { action: "light", on: b.dataset.on === "1" });
  if (a === "speed") return pnlDo("speed", { action: "speed", level: Number(b.dataset.level) });
  if (a === "speedpct") return pnlDo("speed", { action: "speed", percent: Number($("#pnlSpeed").value) });
  if (a === "temp") {
    const v = $(`#panelBody [data-heater="${CSS.escape(b.dataset.key)}"]`).value;
    return pnlDo("temp", { action: "temp", heater: b.dataset.key, target: Number(v) });
  }
  if (a === "fan") {
    const v = $(`#panelBody [data-fan="${CSS.escape(b.dataset.key)}"]`).value;
    return pnlDo("fan", { action: "fan", fan: b.dataset.key, percent: Number(v) });
  }
  if (a === "slot") {
    const row = b.closest("[data-slot]"), s = i.slots[Number(row.dataset.slot)];
    return pnlDo("slot", { action: "slot", ams_id: s.ams_id, tray_id: s.tray_id,
      material: row.querySelector('[data-k="material"]').value, color: row.querySelector('[data-k="color"]').value });
  }
  if (a === "files") {
    pnlNote("start", "Reading the printer's files…");
    try { panel.files = await api("GET", `/api/printers/${panel.id}/files`); panel.notes.start = null; pnlRender(); }
    catch (err) { pnlNote("start", err.message, true); }
    return;
  }
  if (a === "browse") { $("#panelPick").value = ""; return pqOpenBrowse("panelPick", "print"); }   // Browse lives in pq.js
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
$("#panelDlg").addEventListener("close", () => { panel.id = null; });
// cards drawn before this file loaded don't have the button yet
if (typeof renderAll === "function" && state.printers.length) renderAll();
