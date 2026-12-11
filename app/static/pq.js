"use strict";
/* Print Queue tab (feature/print-queue). Uses app.js globals: $, esc, api, setWall, wall. */

const pq = {
  board: null, on: false, draft: null, edit: null, browse: null, dragId: null, drag: null,
  pendingRender: false, undo: null, archive: null, settingsDraft: null,
};
const PQ_SIZES = ["Mini", "Standard", "Large", "XL"];
const PQ_FIELD_LABEL = { due: "Due date", customer: "Customer", colors: "Colors", multi: "Multi-toolhead",
                         size: "Min size", notes: "Notes", path: "Path" };   // shown on cards: set in Queue settings
const PQ_ACTIVE = new Set(["printing", "preparing", "paused"]);

// ---------------------------------------------------------------- data
async function pqLoad() {
  try { pq.board = await api("GET", "/api/pq/board"); } catch (_) { return; }
  pqBadge();
  if (pq.on) pqRender();
  if ($("#pqInboxDlg").open) pqRenderInbox();
  if ($("#pqDoneDlg").open) pqRenderDone();
  if ($("#pqSettingsDlg").open && !pq.settingsDraft?.dirty) pqRenderSettings();
}
let pqTimer = null;
function pqSoon(ms = 250) { clearTimeout(pqTimer); pqTimer = setTimeout(pqLoad, ms); }

window.pqOnEvent = (ev) => {
  if (ev.type === "pq" || ev.type === "printers") pqSoon();
  else if (ev.type === "status" && pq.board) {
    const pr = pq.board.printers.find((p) => p.printer_id === ev.id);
    if (!pr) return;
    const st = ev.status || {}, was = `${pr.connection}|${pr.state}|${pr.job}|${pr.progress}`;
    pr.connection = st.connection; pr.state = st.state; pr.job = st.job?.name; pr.progress = st.job?.progress_pct;
    if (pq.on && was !== `${pr.connection}|${pr.state}|${pr.job}|${pr.progress}`) {
      const v = pqPrPrefs();                           // grouped / filtered by status: a change can move it
      if (v.group === "status" || v.filter?.status?.length) pqRender(); else pqRenderPrinter(pr);
    }
  }
};

async function pqDo(fn) {
  try { const out = await fn(); pqSoon(0); return out; } catch (err) { pqToast(err.message); return null; }
}

// ---------------------------------------------------------------- tab
function pqBadge() {
  const b = pq.board;
  $("#pqBtn").hidden = !b?.enabled;
  if (b && !b.enabled && pq.on) pqShow(false);
  const n = b?.inbox_count || 0, inbox = !!b?.settings?.show_inbox;   // Inbox off (default): no button, no count
  $("#pqBadge").textContent = n > 99 ? "99+" : String(n);
  $("#pqBadge").hidden = !n || !inbox;
  $("#pqInboxBtn").hidden = !inbox;
  $("#pqInboxBtn").textContent = n ? `Inbox (${n})` : "Inbox";
}
function pqShow(on) {
  if (on && wall.on) setWall(false);
  pq.on = on;
  document.body.dataset.pq = on ? "1" : "";
  $("#pq").hidden = !on;
  $("#pqBar").hidden = !on;
  $("#topTools").hidden = on;
  $("#grid").hidden = on || wall.on;
  syncMode();
  if (on) pqLoad();
}
window.pqShow = pqShow;

// ---------------------------------------------------------------- board
function pqCardFields() { return pq.board.settings.card_defaults ?? []; }   // one choice for every card (Queue settings)
function pqImg(t, cls = "pq-img") {
  // ?k= changes with the file and plate, so a ticket edited to another plate doesn't show the old cached picture
  return t.has_image ? `<img class="${cls}" data-pq-pic="${t.id}" title="Show bigger" src="/api/pq/tickets/${t.id}/image?k=${encodeURIComponent(t.match_key || "")}&v=${encodeURIComponent(t.img_v || "")}" alt="" loading="lazy" draggable="false">`
                     : `<div class="${cls} ph" aria-hidden="true">${t.file_kind === "none" ? "💡" : t.file_kind === "stl" ? "STL" : "📄"}</div>`;
}
function pqFieldsHtml(t) {
  const out = [];
  for (const f of pqCardFields(t)) {
    if (f === "due" && t.due) out.push(`Due ${esc(t.due)}`);
    else if (f === "customer" && (t.customer || t.order_no)) out.push(esc([t.customer, t.order_no && `#${t.order_no}`].filter(Boolean).join(" ")));
    else if (f === "colors" && t.colors != null) out.push(`${t.colors} color${t.colors === 1 ? "" : "s"}`);
    else if (f === "size" && t.min_size) out.push(`${esc(t.min_size)}+`);
    else if (f === "notes" && t.notes) out.push(esc(t.notes.slice(0, 80)));
    else if (f === "path" && t.path_shown) out.push(`<span class="pq-path">${esc(t.path_shown)}</span>`);
  }
  return out.length ? `<div class="pq-meta">${out.map((x) => `<span>${x}</span>`).join("")}</div>` : "";
}
// Due date: overdue / today / tomorrow stand out on every ticket, whatever fields the card shows
function pqDueState(due) {
  if (!due) return null;
  const d = new Date(due + "T00:00:00"), today = new Date(); today.setHours(0, 0, 0, 0);
  const days = Math.round((d - today) / 86400000);
  if (Number.isNaN(days)) return null;
  if (days < 0) return ["over", days === -1 ? "Overdue: yesterday" : `Overdue ${-days} days`];
  if (days === 0) return ["today", "Due today"];
  if (days === 1) return ["soon", "Due tomorrow"];
  return null;
}
function pqPrinterName(pid) {
  return pq.board.printers.find((p) => p.printer_id === pid)?.name || pq.board.not_added.find((p) => p.id === pid)?.name || "";
}
// Tickets made for the plates of one 3MF share a project: "Plate 2 of 5", click to light up the rest of it
function pqProject(pid) {
  const b = pq.board, all = [...b.categories.flatMap((c) => c.tickets), ...b.printers.flatMap((p) => p.lineup), ...b.done];
  const mine = all.filter((t) => t.project_id === pid);
  return { plates: new Set(mine.map((t) => t.plate)).size, done: mine.filter((t) => t.status === "done").length, all: mine.length };
}
async function pqDupPlates(tid) {
  try {
    const r = await api("POST", `/api/pq/tickets/${tid}/duplicate-plates`);
    const bits = [r.made.length && `made ${r.made.length}`, r.linked && `linked ${r.linked} already there`].filter(Boolean);
    pqToast(bits.length ? `Project: ${bits.join(", ")}` : "Nothing to add: one plate, or every plate is already in the project");
    pqSoon(0);
  } catch (e) { pqToast(e.message); }
}
// The picked plate, on its own line under the name (above the tags): "Plate 2", or "Plate 2 of 5" for a project
// (click to light up the project's tickets)
function pqPlateRow(t) {
  if (t.project_id) {
    const p = pqProject(t.project_id);
    return `<div class="pq-badges"><button type="button" class="pq-badge proj" data-pq-proj="${esc(t.project_id)}"
      title="Part of a project: ${p.done} of ${p.all} done. Click to show its tickets">${t.plate ? `Plate ${t.plate} of ${p.plates}` : "Project"}</button></div>`;
  }
  return t.plate ? `<div class="pq-badges"><span class="pq-badge tag">Plate ${t.plate}</span></div>` : "";
}
function pqBadges(t) {
  const out = [], due = pqDueState(t.due);
  // multi-toolhead preferred: always shown, same purple as the "N heads" tag on printers
  for (const g of t.tags || []) out.push(`<span class="pq-badge tag">${esc(g)}</span>`);
  if (t.multi) out.push(`<span class="pq-badge multi" title="Multi-toolhead preferred">Multi-head</span>`);
  if (due) out.push(`<span class="pq-badge due-${due[0]}" title="Due ${esc(t.due)}">${esc(due[1])}</span>`);
  if (t.fail_at) {
    const at = new Date(t.fail_at), today = new Date().toDateString() === at.toDateString();
    const when = at.toLocaleString([], today ? { hour: "numeric", minute: "2-digit" } : { weekday: "short", hour: "numeric", minute: "2-digit" });
    const prn = pqPrinterName(t.fail_printer);
    out.push(`<span class="pq-badge fail" title="The last print of this ${t.fail_result === "cancelled" ? "was cancelled" : "failed"}${prn ? ` on ${esc(prn)}` : ""}, ${esc(at.toLocaleString())}. ⋯ menu → Clear failed mark">${
      t.fail_result === "cancelled" ? "Cancelled" : "Failed"}${prn ? ` · ${esc(prn)}` : ""} · ${esc(when)}</span>`);
  }
  return out.length ? `<div class="pq-badges">${out.join("")}</div>` : "";
}
function pqTicketHtml(t, opts = {}) {
  const warn = (t.warnings || []).length
    ? `<div class="pq-warn" title="${esc(t.warnings.join(" · "))}">⚠ ${esc(t.warnings.join(" · "))}</div>` : "";
  // On a printer: a bar in the color of the category it came from (e.g. Customer), set in Queue settings
  const cat = opts.line ? pq.board.categories.find((c) => c.id === t.category_id) : null;
  const bar = cat?.color ? ` style="--cat:${esc(cat.color)}" title="From ${esc(cat.name)}"` : "";
  return `<article class="pq-ticket${opts.line ? " line" : ""}${bar ? " has-cat" : ""}${opts.line && !pqTagOk(t) ? " pq-dim" : ""}${pq.hiProj && t.project_id === pq.hiProj ? " pq-hi" : ""}"${bar} draggable="true" data-tid="${t.id}">
    ${opts.n != null ? `<span class="pq-n">${opts.n}</span>` : ""}
    ${pqImg(t)}
    <div class="pq-tbody"><div class="pq-name">${esc(t.name)}</div>${pqPlateRow(t)}${pqBadges(t)}${pqFieldsHtml(t)}${warn}</div>
    <button type="button" class="icon-btn pq-more" data-pq-more="${t.id}" aria-label="Actions for ${esc(t.name)}">⋯</button>
    ${t.path_shown ? `<button type="button" class="icon-btn pq-pathbtn" data-pq-copy="${t.id}" title="${esc(t.path_shown)}\nClick to copy the folder"
      aria-label="Copy folder ${esc(pqFolderOf(t.path_shown))}"><svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true"><path fill="none" stroke="currentColor"
      stroke-width="2" stroke-linejoin="round" d="M3 6.5A1.5 1.5 0 0 1 4.5 5H9l2 2h8.5A1.5 1.5 0 0 1 21 8.5v9a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 17.5z"/></svg></button>` : ""}
    ${t.notes ? `<button type="button" class="icon-btn pq-notebtn${t.path_shown ? "" : " first"}" data-pq-notes="${t.id}" title="Notes" aria-label="Show notes">
      <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"
      stroke-linecap="round"><path d="M6 3h9l4 4v14H6z"/><path d="M15 3v4h4M9 12h7M9 16h5"/></svg></button>` : ""}
  </article>`;
}
// Tag filter for the whole board (per browser): a ticket shows when it has any of the picked tags
function pqTagPick() { try { return JSON.parse(localStorage.getItem("pqTagFilter") || "[]"); } catch (_) { return []; } }
function pqTagSave(v) { try { localStorage.setItem("pqTagFilter", JSON.stringify(v)); } catch (_) { /* private mode */ } }
function pqTagOk(t) {
  const pick = pqTagPick().map((x) => x.toLowerCase());
  return !pick.length || (t.tags || []).some((x) => pick.includes(x.toLowerCase()));
}
function pqRenderTagBtn() {
  const pick = pqTagPick().filter((x) => (pq.board?.tags || []).some((y) => y.toLowerCase() === x.toLowerCase()));
  const b = $("#pqTagBtn");
  b.textContent = pick.length ? `Tags: ${pick.join(", ")}` : "Tags";
  b.classList.toggle("on", !!pick.length);
  b.hidden = !(pq.board?.tags || []).length && !pick.length;
  $("#pqTagList").innerHTML = (pq.board?.tags || []).map((x) => `<option value="${esc(x)}">`).join("");
  $("#pqCustList").innerHTML = (pq.board?.customer_names || []).map((x) => `<option value="${esc(x)}">`).join("");
}
function pqView(c) {
  const f = c.filter || {};
  let list = c.tickets.filter((t) => pqTagOk(t) && (!f.max_colors || t.colors == null || t.colors <= f.max_colors)
    && (!f.multi || (f.multi === "multi" ? t.multi : !t.multi))
    && (!f.sizes?.length || !t.min_size || f.sizes.includes(t.min_size)));
  if (c.sort === "due") {
    list = [...list].sort((a, b) => (a.due || "9999").localeCompare(b.due || "9999") || a.position - b.position);
  } else if (c.sort === "az" || c.sort === "za") {
    list = [...list].sort((a, b) => a.name.localeCompare(b.name, undefined, { numeric: true, sensitivity: "base" }));
    if (c.sort === "za") list.reverse();
  }
  return list;
}
function pqViewChip(c, shown) {
  const f = c.filter || {}, bits = [];
  if (c.sort === "az") bits.push("A–Z"); else if (c.sort === "za") bits.push("Z–A"); else if (c.sort === "due") bits.push("Due date");
  if (f.group === "customer") bits.push("By customer");
  if (f.max_colors) bits.push(`≤${f.max_colors} colors`);
  if (f.multi) bits.push(f.multi === "multi" ? "Multi" : "No pref.");
  if (f.sizes?.length) bits.push(f.sizes.join("/"));
  if (!bits.length) return "";
  return `<div class="pq-chip"><span>${esc(bits.join(" · "))}</span><span class="n">${shown} of ${c.tickets.length}</span>
    <button type="button" class="chip-clear btn ghost" data-pq-clear="${c.id}">Clear</button></div>`;
}
function pqRender() {
  if (pq.drag) { pq.pendingRender = true; return; }
  const b = pq.board;
  if (!b) return;
  const keep = [[$("#pqCols"), "scrollLeft"], [$("#pqPrinters"), "scrollTop"], [$("#pqPrinters"), "scrollLeft"]]
    .map(([el, k]) => [el, k, el[k]]);
  const lists = [...document.querySelectorAll("#pq .pq-list")].map((el) => [el.dataset.cid || el.dataset.pid, el.scrollTop]);
  pqRenderBoard(b);
  keep.forEach(([el, k, v]) => { el[k] = v; });
  lists.forEach(([id, v]) => { const el = document.querySelector(`#pq .pq-list[data-cid="${CSS.escape(id || "")}"], #pq .pq-list[data-pid="${CSS.escape(id || "")}"]`); if (el) el.scrollTop = v; });
}
function pqRenderBoard(b) {
  pqSyncPane();
  pqRenderTagBtn();
  $("#pq").style.setProperty("--ncat", String(Math.max(1, b.categories.length)));
  $("#pqCols").innerHTML = b.categories.map((c) => {
    const shown = pqView(c);
    return `<section class="pq-col${c.color ? " has-cat" : ""}" data-cid="${c.id}"${c.color ? ` style="--cat:${esc(c.color)}"` : ""}>
      <header class="pq-col-head">
        <h3>${esc(c.name)}</h3><span class="pq-prio" title="Priority">P${c.priority}</span>
        <span class="pq-count">${c.tickets.length}</span>
        <button type="button" class="icon-btn mini pq-addcat" data-pq-new="${c.id}" aria-label="New in ${esc(c.name)}" title="New in ${esc(c.name)}">+</button>
        <button type="button" class="icon-btn mini pq-viewbtn" data-pq-view="${c.id}" aria-label="Sort and filter ${esc(c.name)}" title="Sort and filter">⇅</button>
      </header>
      ${pqViewChip(c, shown.length)}
      <div class="pq-list" data-drop="cat" data-cid="${c.id}">
        ${(c.filter?.group === "customer" ? pqCustomerGroups(shown) : shown.map((t) => pqTicketHtml(t)).join(""))
          || `<p class="pq-empty muted">Nothing here</p>`}
      </div>
    </section>`;
  }).join("");
  const prs = $("#pqPrinters");
  pqRenderPrBar();
  if (!b.printers.length) {
    prs.innerHTML = `<div class="pq-noprinters"><p class="muted">No printers in the queue yet.</p>
      <button type="button" class="btn" data-pq-settings>Add printers</button></div>`;
  } else {
    const shown = b.printers.filter(pqPrMatch);
    const groups = pqPrGroups(shown);
    prs.innerHTML = groups.map(([label, list]) =>
      (label != null ? `<div class="pq-prgroup">${esc(label)} <span class="n">${list.length}</span></div>` : "")
      + list.map((p) => `<section class="pq-printer" data-pid="${esc(p.printer_id)}"></section>`).join("")).join("")
      || `<p class="muted pq-prgroup">No printers match the filter.</p>`;
    shown.forEach(pqRenderPrinter);
  }
}
// Group by customer + order: a header per order with where the whole order stands (waiting / on printers / done)
function pqOrderKey(t) { return t.customer ? `${t.customer}\u0000${t.order_no || ""}` : ""; }
function pqCustomerGroups(list) {
  const b = pq.board, groups = new Map();
  for (const t of list) { const k = pqOrderKey(t); if (!groups.has(k)) groups.set(k, []); groups.get(k).push(t); }
  const all = [...b.categories.flatMap((c) => c.tickets)];
  const lined = b.printers.flatMap((p) => p.lineup);
  return [...groups.entries()].sort(([a], [b2]) => (a === "") - (b2 === "") || a.localeCompare(b2)).map(([k, ts]) => {
    if (!k) return `<div class="pq-ogroup"><span class="pq-oname muted">No customer</span></div>${ts.map((t) => pqTicketHtml(t)).join("")}`;
    const [cust, ord] = k.split("\u0000");
    const n = (arr) => arr.filter((t) => pqOrderKey(t) === k).length;
    const wait = n(all), on = n(lined), done = n(b.done);
    const total = wait + on + done;
    return `<div class="pq-ogroup"><span class="pq-oname">${esc(cust)}${ord ? ` <span class="muted">#${esc(ord)}</span>` : ""}</span>
      <span class="pq-oprog" title="${wait} waiting · ${on} on printers · ${done} done (last ${b.settings.done_days} days)">${done} of ${total} done${on ? ` · ${on} printing/lined up` : ""}</span></div>
      ${ts.map((t) => pqTicketHtml(t)).join("")}`;
  }).join("");
}
function pqStateText(p) {
  if (p.connection && p.connection !== "online") return ["offline", "Offline"];
  const s = p.state || "unknown";
  return [PQ_ACTIVE.has(s) ? s : (s === "failed" || s === "error" ? "failed" : "idle"),
          { printing: "Printing", preparing: "Preparing", paused: "Paused", finished: "Finished", failed: "Failed",
            cancelled: "Cancelled", error: "Error", idle: "Idle" }[s] || "Idle"];
}
function pqRenderPrinter(p) {
  const el = $(`#pqPrinters [data-pid="${CSS.escape(p.printer_id)}"]`);
  if (!el) return;
  const [cls, label] = pqStateText(p);
  const now = PQ_ACTIVE.has(p.state) && p.job
    ? `<div class="pq-now"><span>${esc(p.job)}</span>${p.progress != null ? `<b>${Math.round(p.progress)}%</b>` : ""}</div>` : "";
  const idle = p.connection === "online" && !PQ_ACTIVE.has(p.state);
  // What kind of printer at a glance: toolheads (single / multi) and size, color-coded
  const th = Number(p.toolheads) || 0;
  const tags = `<div class="pq-tags">${th ? `<span class="pq-tag ${th > 1 ? "th-multi" : "th-single"}" title="Toolheads">${th > 1 ? `${th} heads` : "1 head"}</span>` : ""}${
    p.size ? `<span class="pq-tag sz-${esc(String(p.size).toLowerCase())}" title="Size">${esc(p.size)}</span>` : ""}${
    p.slots ? `<span class="pq-tag colors" title="Color slots">${p.slots} color${p.slots === 1 ? "" : "s"}</span>` : ""}</div>`;
  el.innerHTML = `<header class="pq-pr-head"><i class="pq-dot ${cls}" aria-hidden="true"></i>
      <h3>${esc(p.name)}</h3><span class="muted">${esc(label)}</span></header>${tags}
    ${now}
    <div class="pq-list pq-lineup" data-drop="line" data-pid="${esc(p.printer_id)}">
      ${p.lineup.map((t, i) => pqTicketHtml(t, { line: true, n: i + 1 })).join("")
        || (idle ? `${p.next ? `<div class="pq-next"><span class="muted">Next up</span><b>${esc(p.next.name)}</b>
              <span class="muted pq-why">${esc(p.next.why)}</span></div>` : ""}
            <button type="button" class="btn pq-options" data-pq-options="${esc(p.printer_id)}">${p.next ? "Other options" : "Options"}</button>`
                 : `<p class="pq-empty muted">Drag something here to line it up</p>`)}
    </div>`;
}

// ---------------------------------------------------------------- printer panel: filter + group
// Its own choices (not the PrintFloor tab's), remembered per browser. Location, tags and maker come from PrintFloor.
const PQ_PR_GROUPS = { none: "None", heads: "Toolheads", size: "Size", status: "Status", location: "Location",
                       maker: "Maker", model: "Model" };
function pqPrPrefs() {
  try { return JSON.parse(localStorage.getItem("pqPrinterView") || "{}"); } catch (_) { return {}; }
}
function pqPrSave(v) { try { localStorage.setItem("pqPrinterView", JSON.stringify(v)); } catch (_) { /* private mode */ } }
function pqPrFacts(p) {
  const pf = (typeof state !== "undefined" ? state.printers : []).find((x) => x.id === p.printer_id) || {};
  const th = Number(p.toolheads) || 0;
  return { heads: th > 1 ? "Multi-toolhead" : th === 1 ? "Single toolhead" : "Unknown",
           size: p.size || "Unknown", status: pqStateText(p)[1] === "Finished" ? "Idle" : pqStateText(p)[1],
           location: (typeof locName === "function" && pf.id ? locName(locOf(pf)) : "") || "No location",
           maker: pf.maker || "Unknown", model: pf.model || p.model || "Unknown", tags: pf.tags || [] };
}
function pqPrMatch(p) {
  const f = pqPrPrefs().filter || {}, x = pqPrFacts(p);
  for (const k of ["heads", "size", "status", "location", "maker", "model"]) {
    if (f[k]?.length && !f[k].includes(x[k])) return false;
  }
  if (f.tags?.length && !f.tags.some((t) => x.tags.includes(t))) return false;
  return true;
}
function pqPrGroups(list) {
  const g = pqPrPrefs().group || "none";
  if (g === "none") return [[null, list]];
  const order = { heads: ["Multi-toolhead", "Single toolhead", "Unknown"], size: [...PQ_SIZES, "Unknown"],
                  status: ["Idle", "Printing", "Preparing", "Paused", "Failed", "Cancelled", "Error", "Offline"] }[g];
  const m = new Map();
  for (const p of list) { const k = pqPrFacts(p)[g]; if (!m.has(k)) m.set(k, []); m.get(k).push(p); }
  return [...m.entries()].sort(([a], [b]) => order ? ((order.indexOf(a) + 99) % 99) - ((order.indexOf(b) + 99) % 99)
                                                   : String(a).localeCompare(String(b)));
}
function pqRenderPrBar() {
  const b = pq.board, v = pqPrPrefs(), f = v.filter || {};
  if (!b.printers.length) { $("#pqPrBar").innerHTML = ""; return; }
  const n = Object.values(f).reduce((a, x) => a + (x?.length || 0), 0);
  const shown = b.printers.filter(pqPrMatch).length;
  $("#pqPrBar").innerHTML = `<span class="lbl">Printers</span>
    <button type="button" class="chip" data-pq-prfilter aria-pressed="${n > 0}">Filter${n ? ` (${n})` : ""}</button>
    <label class="lbl">Group <select id="pqPrGroup">${Object.entries(PQ_PR_GROUPS).map(([k, l]) =>
      `<option value="${k}" ${(v.group || "none") === k ? "selected" : ""}>${l}</option>`).join("")}</select></label>
    ${n ? `<span class="muted" style="font-size:13px">${shown} of ${b.printers.length}</span>
      <button type="button" class="btn ghost chip-clear" data-pq-prclear>Clear</button>` : ""}`;
}
function pqPrFilterMenu(btn) {
  const all = pq.board.printers.map(pqPrFacts), f = pqPrPrefs().filter || {};
  const uniq = (k) => [...new Set(all.flatMap((x) => (k === "tags" ? x.tags : [x[k]])))].sort();
  const sec = (k, label) => {
    const vals = uniq(k);
    if (vals.length < 2 && k !== "tags") return "";
    if (!vals.length) return "";
    return `<div class="pq-pop-sec">${label}</div><div class="pq-checks" data-k="${k}">${vals.map((x) =>
      `<label><input type="checkbox" value="${esc(x)}" ${(f[k] || []).includes(x) ? "checked" : ""}> ${esc(x)}</label>`).join("")}</div>`;
  };
  const pop = pqPop(btn, `<div class="pq-viewpop pq-prfilter">
    ${sec("heads", "Toolheads")}${sec("size", "Size")}${sec("status", "Status")}${sec("location", "Location")}
    ${sec("tags", "Tags")}${sec("maker", "Maker")}${sec("model", "Model")}
    <p class="note">Ticks in one section: any of them. Different sections: all must match.</p>
    <div class="pop-foot"><button type="button" class="btn ghost" data-a="clear">Clear</button>
      <button type="button" class="btn primary" data-a="apply">Apply</button></div></div>`, (e, el) => {
    const a = e.target.closest("[data-a]")?.dataset.a;
    if (!a) return;
    const v = pqPrPrefs();
    v.filter = a === "clear" ? {} : Object.fromEntries([...el.querySelectorAll(".pq-checks[data-k]")].map((g) =>
      [g.dataset.k, [...g.querySelectorAll("input:checked")].map((x) => x.value)]));
    pqPrSave(v); pqPopClose(); pqRender();
  });
  pop.classList.add("wide");
}
document.addEventListener("change", (e) => {
  if (e.target.id !== "pqPrGroup") return;
  const v = pqPrPrefs(); v.group = e.target.value; pqPrSave(v); pqRender();
});

// ---------------------------------------------------------------- floating menus
function pqPop(anchor, html, onClick) {
  pqPopClose();
  const pop = document.createElement("div");
  pop.className = "menu pq-pop"; pop.id = "pqPop"; pop.setAttribute("role", "menu");
  pop.innerHTML = html;
  document.body.appendChild(pop);
  const r = anchor.getBoundingClientRect(), w = pop.offsetWidth, h = pop.offsetHeight;
  pop.style.left = `${Math.max(8, Math.min(r.right - w, innerWidth - w - 8))}px`;
  pop.style.top = `${r.bottom + 4 + h > innerHeight ? Math.max(8, r.top - h - 4) : r.bottom + 4}px`;
  pop.addEventListener("click", (e) => onClick(e, pop));
  pop.querySelector("button, input, select")?.focus();
  return pop;
}
function pqPopClose() { $("#pqPop")?.remove(); }
document.addEventListener("click", (e) => {
  if (!e.target.closest("#pqPop, [data-pq-more], [data-pq-view], [data-pq-options], [data-pq-prfilter], [data-pq-notes], #pqMenuBtn, #pqTagBtn")) pqPopClose();
});
document.addEventListener("keydown", (e) => { if (e.key === "Escape") pqPopClose(); });

function pqFind(tid) {
  const b = pq.board;
  for (const c of b.categories) { const t = c.tickets.find((x) => x.id === tid); if (t) return t; }
  for (const p of b.printers) { const t = p.lineup.find((x) => x.id === tid); if (t) return t; }
  return b.done.find((x) => x.id === tid);
}

async function pqCopy(text) {
  try {
    if (navigator.clipboard && window.isSecureContext) { await navigator.clipboard.writeText(text); }
    else {
      const ta = document.createElement("textarea");
      ta.value = text; ta.setAttribute("readonly", ""); ta.style.position = "fixed"; ta.style.opacity = "0";
      document.body.appendChild(ta); ta.select(); document.execCommand("copy"); ta.remove();
    }
    pqToast("Path copied");
  } catch (_) { pqToast("Couldn't copy. Path: " + text); }
}

// The folder a file sits in: "Y:\\Sandy\\a.3mf" -> "Y:\\Sandy" (a path that is already a folder stays as it is)
function pqFolderOf(p) {
  const i = Math.max(p.lastIndexOf("\\"), p.lastIndexOf("/"));
  if (i < 0 || !/\.[A-Za-z0-9]{1,5}$/.test(p.slice(i + 1))) return p;
  return /^[A-Za-z]:$/.test(p.slice(0, i)) ? p.slice(0, i + 1) : p.slice(0, i);
}
function pqMoreMenu(btn, tid) {
  const t = pqFind(tid);
  if (!t) return;
  const prs = pq.board.printers;
  const lined = t.status === "assigned";
  const p = lined ? prs.find((x) => x.printer_id === t.printer_id) : null;
  const idx = p ? p.lineup.findIndex((x) => x.id === tid) : -1;
  pqPop(btn, `
    <button type="button" role="menuitem" data-a="edit">Edit</button>
    <button type="button" role="menuitem" data-a="dup">Duplicate</button>
    <button type="button" role="menuitem" data-a="done">Mark done</button>
    ${t.file_kind === "3mf" && t.has_image ? `<button type="button" role="menuitem" data-a="dupplates" title="One ticket per plate; tickets already made for this file are linked into the same project">Duplicate per plate</button>` : ""}
    ${t.path_shown ? `<button type="button" role="menuitem" data-a="copydir">Copy folder path</button>
    <button type="button" role="menuitem" data-a="copy">Copy file path</button>` : ""}
    ${lined && idx > 0 ? `<button type="button" role="menuitem" data-a="up">Move up</button>` : ""}
    ${lined && idx < p.lineup.length - 1 ? `<button type="button" role="menuitem" data-a="down">Move down</button>` : ""}
    ${lined ? `<button type="button" role="menuitem" data-a="back">Back to the queue</button>` : ""}
    ${prs.length ? `<div class="pq-pop-sec">Line up on</div>${prs.filter((x) => x.printer_id !== t.printer_id).map((x) =>
      `<button type="button" role="menuitem" data-a="assign" data-pid="${esc(x.printer_id)}">${esc(x.name)}</button>`).join("")}` : ""}
    ${!lined ? `<div class="pq-pop-sec">Move to</div>${pq.board.categories.filter((c) => c.id !== t.category_id).map((c) =>
      `<button type="button" role="menuitem" data-a="cat" data-cid="${c.id}">${esc(c.name)}</button>`).join("")}` : ""}
    ${t.fail_at ? `<button type="button" role="menuitem" data-a="unfail">Clear failed mark</button>` : ""}
    <button type="button" role="menuitem" data-a="del" class="pq-danger">Delete</button>`, async (e) => {
    const b = e.target.closest("[data-a]");
    if (!b) return;
    pqPopClose();
    const a = b.dataset.a;
    if (a === "edit") pqOpenEdit(t);
    else if (a === "dup") pqDo(() => api("POST", `/api/pq/tickets/${tid}/duplicate`));
    else if (a === "dupplates") pqDupPlates(tid);
    else if (a === "copy") pqCopy(t.path_shown);
    else if (a === "copydir") pqCopy(pqFolderOf(t.path_shown));
    else if (a === "assign") pqDo(() => api("POST", `/api/pq/tickets/${tid}/assign`, { printer_id: b.dataset.pid }));
    else if (a === "back") pqDo(() => api("POST", `/api/pq/tickets/${tid}/assign`, { printer_id: null }));
    else if (a === "cat") {
      const c = pq.board.categories.find((x) => x.id === b.dataset.cid);
      pqDo(() => api("PUT", `/api/pq/categories/${c.id}/order`, { ids: [...c.tickets.map((x) => x.id), tid] }));
    } else if (a === "up" || a === "down") {
      const ids = p.lineup.map((x) => x.id), j = idx + (a === "up" ? -1 : 1);
      [ids[idx], ids[j]] = [ids[j], ids[idx]];
      pqDo(() => api("PUT", `/api/pq/printers/${encodeURIComponent(p.printer_id)}/lineup`, { ids }));
    } else if (a === "done") pqDo(() => api("POST", `/api/pq/tickets/${tid}/done`));
    else if (a === "unfail") pqDo(() => api("POST", `/api/pq/tickets/${tid}/clear-fail`));
    else if (a === "del") {
      try { await api("DELETE", `/api/pq/tickets/${tid}`); } catch (err) { pqToast(err.message); return; }
      pqSoon(0);
      pqToast(`Deleted “${t.name}”`, "Undo", () => pqDo(() => api("POST", `/api/pq/tickets/${tid}/undo`)));
    }
  });
}

function pqViewMenu(btn, cid) {
  const c = pq.board.categories.find((x) => x.id === cid);
  const f = c.filter || {};
  const pop = pqPop(btn, `<div class="pq-viewpop">
    <div class="pq-pop-sec">Sort</div>
    <div class="seg mini">${[["manual", "My order"], ["due", "Due date"], ["az", "A–Z"], ["za", "Z–A"]].map(([v, l]) =>
      `<button type="button" data-pqsort="${v}" aria-pressed="${c.sort === v}">${l}</button>`).join("")}</div>
    <label class="pq-cb"><input type="checkbox" id="pqfGroup" ${f.group === "customer" ? "checked" : ""}> Group by customer / order</label>
    <div class="pq-pop-sec">Show</div>
    <label class="field"><span>Colors up to</span><input type="number" min="1" max="99" id="pqfColors" value="${f.max_colors || ""}" placeholder="Any"></label>
    <label class="field"><span>Printer type</span><select id="pqfMulti">
      <option value="">Any</option><option value="multi" ${f.multi === "multi" ? "selected" : ""}>Multi-toolhead preferred</option>
      <option value="none" ${f.multi === "none" ? "selected" : ""}>No preference</option></select></label>
    <div class="field"><span>Min size</span><div class="pq-checks">${PQ_SIZES.map((s) =>
      `<label><input type="checkbox" value="${s}" ${(f.sizes || []).includes(s) ? "checked" : ""}> ${s}</label>`).join("")}</div></div>
    <p class="note">Items with that field blank still show.</p>
    <div class="pop-foot"><button type="button" class="btn ghost" data-a="clear">Clear</button>
      <button type="button" class="btn primary" data-a="apply">Apply</button></div></div>`, (e, el) => {
    const s = e.target.closest("[data-pqsort]");
    if (s) el.querySelectorAll("[data-pqsort]").forEach((x) => x.setAttribute("aria-pressed", String(x === s)));
    const a = e.target.closest("[data-a]")?.dataset.a;
    if (a === "clear") { pqPopClose(); pqSetView(cid, "manual", {}); }
    if (a === "apply") {
      const sort = el.querySelector("[data-pqsort][aria-pressed=true]")?.dataset.pqsort || "manual";
      const flt = { max_colors: Number(el.querySelector("#pqfColors").value) || null,
                    multi: el.querySelector("#pqfMulti").value || null,
                    sizes: [...el.querySelectorAll(".pq-checks input:checked")].map((x) => x.value),
                    group: el.querySelector("#pqfGroup").checked ? "customer" : null };
      pqPopClose(); pqSetView(cid, sort, flt);
    }
  });
  pop.classList.add("wide");
}
function pqSetView(cid, sort, filter) {
  const c = pq.board.categories.find((x) => x.id === cid);
  c.sort = sort; c.filter = filter; pqRender();                // show it right away
  pqDo(() => api("PUT", `/api/pq/categories/${cid}/view`, { sort, filter }));
}

function pqOptionsMenu(btn, pid) {
  const p = pq.board.printers.find((x) => x.printer_id === pid);
  pqPop(btn, `<div class="pq-pop-sec">Next for ${esc(p.name)}</div>
    ${p.options.map((o) => `<button type="button" role="menuitem" data-tid="${o.ticket_id}" class="pq-opt">
      <span>${esc(o.name)}</span>${o.warnings.length ? `<small class="pq-warn">⚠ ${esc(o.warnings.join(" · "))}</small>` : ""}</button>`).join("")
      || `<p class="note" style="padding:6px 10px">The queue is empty.</p>`}`, (e) => {
    const b = e.target.closest("[data-tid]");
    if (!b) return;
    pqPopClose();
    pqDo(() => api("POST", `/api/pq/tickets/${b.dataset.tid}/assign`, { printer_id: pid }));
  });
}

// Click a picture: show it big (the printer card's preview window)
function pqShowPic(src, title, sub) {
  if (!src) return;
  $("#thumbTitle").textContent = title || "";
  $("#thumbSub").textContent = sub || "";
  $("#thumbImg").src = src;
  $("#thumbImg").alt = title ? `Picture of ${title}` : "";
  $("#thumbDlg").showModal();
}
document.addEventListener("click", (e) => {
  const pic = e.target.closest("[data-pq-pic], #pqNewPic img, #pqePic img");
  if (!pic) return;
  e.stopPropagation();
  const t = pic.dataset.pqPic ? pqFind(Number(pic.dataset.pqPic)) : null;
  const name = t?.name || $("#pqeName")?.value || $("#pqNewName")?.value || "";
  pqShowPic(pic.getAttribute("src"), name, t?.path_shown || "");
}, true);

// Picture size on the cards (remembered per browser)
function pqTSize() { try { return Number(localStorage.getItem("pqTicketSize")) || 96; } catch (_) { return 96; } }
function pqApplyTSize() {
  const n = Math.min(200, Math.max(40, pqTSize()));
  document.body.style.setProperty("--tsize", `${n}px`);
  $("#pqTicketSize").value = String(n);
}
$("#pqTicketSize").addEventListener("input", (e) => {
  try { localStorage.setItem("pqTicketSize", e.target.value); } catch (_) { /* private mode */ }
  pqApplyTSize();
});
pqApplyTSize();

$("#pq").addEventListener("click", (e) => {
  const m = e.target.closest("[data-pq-more]");
  if (m) return pqMoreMenu(m, Number(m.dataset.pqMore));
  const pj = e.target.closest("[data-pq-proj]");
  if (pj) { pq.hiProj = pq.hiProj === pj.dataset.pqProj ? null : pj.dataset.pqProj; pqRender(); return; }
  const nb = e.target.closest("[data-pq-notes]");
  if (nb) {                                       // notes, read-only; Edit changes them
    const x = pqFind(Number(nb.dataset.pqNotes));
    if (x?.notes) pqPop(nb, `<div class="pq-pop-sec">Notes · ${esc(x.name)}</div><div class="pq-notes">${esc(x.notes)}</div>`, () => {});
    $("#pqPop").classList.add("wide"); $("#pqPop").setAttribute("role", "dialog");
    return;
  }
  const cp = e.target.closest("[data-pq-copy]");
  if (cp) { const x = pqFind(Number(cp.dataset.pqCopy)); if (x?.path_shown) pqCopy(pqFolderOf(x.path_shown)); return; }
  const pf = e.target.closest("[data-pq-prfilter]");
  if (pf) return pqPrFilterMenu(pf);
  if (e.target.closest("[data-pq-prclear]")) { const v = pqPrPrefs(); v.filter = {}; pqPrSave(v); return pqRender(); }
  const nw = e.target.closest("[data-pq-new]");
  if (nw) return pqOpenNew(nw.dataset.pqNew);
  const v = e.target.closest("[data-pq-view]");
  if (v) return pqViewMenu(v, v.dataset.pqView);
  const c = e.target.closest("[data-pq-clear]");
  if (c) return pqSetView(c.dataset.pqClear, "manual", {});
  const o = e.target.closest("[data-pq-options]");
  if (o) return pqOptionsMenu(o, o.dataset.pqOptions);
  if (e.target.closest("[data-pq-settings]")) return pqOpenSettings();
  const t = e.target.closest(".pq-ticket");
  if (t && !e.target.closest("button")) { const x = pqFind(Number(t.dataset.tid)); if (x) pqOpenEdit(x); }
});

// ---------------------------------------------------------------- drag and drop
function pqDropIndex(list, y) {
  const items = [...list.querySelectorAll(".pq-ticket:not(.dragging)")];
  const i = items.findIndex((el) => { const r = el.getBoundingClientRect(); return y < r.top + r.height / 2; });
  return i < 0 ? items.length : i;
}
function pqMarker(list, idx) {
  $(".pq-marker")?.remove();
  const mk = document.createElement("div");
  mk.className = "pq-marker";
  const items = [...list.querySelectorAll(".pq-ticket:not(.dragging)")];
  if (items[idx]) list.insertBefore(mk, items[idx]); else list.appendChild(mk);
}
$("#pq").addEventListener("dragstart", (e) => {
  const t = e.target.closest?.(".pq-ticket");
  if (!t) return;
  pq.drag = Number(t.dataset.tid);
  t.classList.add("dragging");
  e.dataTransfer.effectAllowed = "move";
  try { e.dataTransfer.setData("text/plain", String(pq.drag)); } catch (_) { /* old browsers */ }
  pqPopClose();
});
$("#pq").addEventListener("dragover", (e) => {
  if (pq.drag == null) return;
  const list = e.target.closest(".pq-list");
  if (!list) return;
  e.preventDefault();
  e.dataTransfer.dropEffect = "move";
  document.querySelectorAll(".pq-list.over").forEach((x) => x !== list && x.classList.remove("over"));
  list.classList.add("over");
  const c = list.dataset.drop === "cat" && pq.board.categories.find((x) => x.id === list.dataset.cid);
  if (c && c.sort !== "manual") { $(".pq-marker")?.remove(); return; }    // sorted: no reordering there
  pqMarker(list, pqDropIndex(list, e.clientY));
});
$("#pq").addEventListener("drop", (e) => {
  const list = e.target.closest(".pq-list");
  if (pq.drag == null || !list) return;
  e.preventDefault();
  const tid = pq.drag, b = pq.board;
  const idx = pqDropIndex(list, e.clientY);
  pqDragEnd();
  if (list.dataset.drop === "line") {
    const p = b.printers.find((x) => x.printer_id === list.dataset.pid);
    const ids = p.lineup.map((x) => x.id).filter((x) => x !== tid);
    ids.splice(idx, 0, tid);
    pqDo(() => api("PUT", `/api/pq/printers/${encodeURIComponent(p.printer_id)}/lineup`, { ids }));
  } else {
    const c = b.categories.find((x) => x.id === list.dataset.cid);
    const all = c.tickets.map((x) => x.id).filter((x) => x !== tid);
    if (c.sort !== "manual") {
      if (all.length === c.tickets.length) all.push(tid);              // from elsewhere: to the end of My order
      else return;                                                     // within a sorted column: nothing to do
    } else {
      const shown = pqView(c).map((x) => x.id).filter((x) => x !== tid);
      const before = shown[idx];                                       // filtered column: place by the visible neighbour
      const at = before == null ? (shown.length ? all.indexOf(shown[shown.length - 1]) + 1 : all.length) : all.indexOf(before);
      all.splice(at, 0, tid);
    }
    pqDo(() => api("PUT", `/api/pq/categories/${c.id}/order`, { ids: all }));
  }
});
function pqDragEnd() {
  pq.drag = null;
  $(".pq-marker")?.remove();
  document.querySelectorAll(".pq-list.over").forEach((x) => x.classList.remove("over"));
  document.querySelectorAll(".pq-ticket.dragging").forEach((x) => x.classList.remove("dragging"));
  if (pq.pendingRender) { pq.pendingRender = false; pqRender(); }
}
$("#pq").addEventListener("dragend", pqDragEnd);

// ---------------------------------------------------------------- toast (with Undo)
function pqToast(msg, action, fn) {
  const el = $("#pqToast");
  clearTimeout(pq.undo);
  el.innerHTML = `<span>${esc(msg)}</span>${action ? `<button type="button" class="btn ghost">${esc(action)}</button>` : ""}`;
  el.hidden = false;
  if (action) el.querySelector("button").onclick = () => { el.hidden = true; fn(); };
  pq.undo = setTimeout(() => { el.hidden = true; }, action ? 8000 : 3500);
}

// ---------------------------------------------------------------- new
// One simple box: name, optional path, then a row per plate (colors, min size, plate, copies, multi).
// A pasted path inside a folder mapped in the compose file (PQ_PATHS) is read from the server for plates
// and a picture; anything else is kept exactly as typed.
function pqCatOptions(sel) {
  return pq.board.categories.map((c) => `<option value="${c.id}" ${c.id === sel ? "selected" : ""}>${esc(c.name)}</option>`).join("");
}
function pqBlankRow(m = {}) {
  return { plate: "", colors: m.colors ?? "", multi: !!m.multi, min_size: m.min_size || "", copies: m.copies || 1 };
}
function pqOpenNew(catId) {
  pq.draft = { info: null, rows: [pqBlankRow()], nameTouched: false, seq: 0 };
  $("#pqNewCat").innerHTML = pqCatOptions(typeof catId === "string" ? catId : pq.board.categories[0]?.id);
  ["pqNewName", "pqNewPath", "pqNewDue", "pqNewCustomer", "pqNewOrder", "pqNewNotes", "pqNewTags"].forEach((id) => { $("#" + id).value = ""; });
  $("#pqNewError").textContent = "";
  $("#pqNewMore").open = false;
  pqRenderNew();
  $("#pqNewDlg").showModal();
  $("#pqNewName").focus();
}
$("#pqNewBtn").addEventListener("click", pqOpenNew);

function pqImgUrl(info, plate) {
  return `/api/pq/image?loc=${encodeURIComponent(info.loc)}&path=${encodeURIComponent(info.path)}${plate ? `&plate=${plate}` : ""}`;
}
function pqRenderNew() {
  const d = pq.draft, info = d.info;
  const plates = info?.plates || [];
  const pic = info?.readable && (info.kind === "3mf" || info.kind === "folder");
  const firstPlate = Number(d.rows[0]?.plate) || (plates.length === 1 ? plates[0] : null);
  $("#pqNewPic").innerHTML = pic ? `<img src="${pqImgUrl(info, firstPlate)}" alt="" draggable="false">` : "";
  $("#pqNewPic").hidden = !pic;
  $("#pqNewPathNote").textContent = !info ? ""
    : info.readable ? (info.kind === "stl" ? "STL: no picture." : "")
    : info.mapped ? "Not found on the server, kept as typed (no picture)."
    : "Kept as typed (no picture: that folder isn't mapped on the server).";
  const plateSel = (r) => plates.length > 1
    ? `<select data-f="plate"><option value="">All</option>${plates.map((n) => `<option value="${n}" ${String(r.plate) === String(n) ? "selected" : ""}>${n}</option>`).join("")}</select>`
    : `<select data-f="plate" disabled><option>${plates.length === 1 ? plates[0] : "–"}</option></select>`;
  $("#pqRows").innerHTML = d.rows.map((r, i) => `<div class="pq-row" data-i="${i}">
    <label><span>Colors</span><input type="number" min="0" max="99" data-f="colors" value="${esc(r.colors)}" placeholder="–"></label>
    <label><span>Min size</span><select data-f="min_size"><option value="">Any</option>${PQ_SIZES.map((s) => `<option ${r.min_size === s ? "selected" : ""}>${s}</option>`).join("")}</select></label>
    <label><span>Plate</span>${plateSel(r)}</label>
    <label><span>Copies</span><input type="number" min="1" max="200" data-f="copies" value="${esc(r.copies)}"></label>
    <label class="pq-cb"><input type="checkbox" data-f="multi" ${r.multi ? "checked" : ""}> Multi-toolhead preferred</label>
    ${i ? `<button type="button" class="icon-btn mini" data-rmrow aria-label="Remove this plate">✕</button>` : ""}
  </div>`).join("") + (plates.length > 1 ? `<button type="button" class="btn ghost pq-addrow" id="pqAddRow">+ Another plate</button>` : "");
}
$("#pqRows").addEventListener("input", (e) => {
  const row = e.target.closest("[data-i]"), f = e.target.dataset.f;
  if (!row || !f) return;
  const r = pq.draft.rows[row.dataset.i];
  r[f] = e.target.type === "checkbox" ? e.target.checked : e.target.value;
  if (f === "plate") {                               // remembered settings for that plate
    const m = pq.draft.info?.rows?.[r.plate] || {};
    Object.assign(r, pqBlankRow(m), { plate: r.plate });
    pqRenderNew();
  }
});
$("#pqRows").addEventListener("click", (e) => {
  if (e.target.closest("#pqAddRow")) {
    const used = new Set(pq.draft.rows.map((r) => String(r.plate)));
    const next = pq.draft.info.plates.find((n) => !used.has(String(n)));
    pq.draft.rows.push({ ...pqBlankRow(pq.draft.info.rows?.[next] || {}), plate: next ?? "" });
    pqRenderNew();
  }
  const rm = e.target.closest("[data-rmrow]");
  if (rm) { pq.draft.rows.splice(Number(rm.closest("[data-i]").dataset.i), 1); pqRenderNew(); }
});
$("#pqNewName").addEventListener("input", () => { pq.draft.nameTouched = !!$("#pqNewName").value; });

let pqPathTimer = null;
$("#pqNewPath").addEventListener("input", () => {
  clearTimeout(pqPathTimer);
  pqPathTimer = setTimeout(pqLookPath, 400);
});
async function pqLookPath() {
  const d = pq.draft, text = $("#pqNewPath").value.trim().replace(/^"|"$/g, "");
  const seq = ++d.seq;
  $("#pqNewError").textContent = "";
  if (!text) { d.info = null; d.rows = [pqBlankRow(d.rows[0])]; pqRenderNew(); return; }
  let info;
  try { info = await api("POST", "/api/pq/fileinfo", { pasted: text }); } catch (err) { info = null; }
  if (seq !== d.seq) return;                         // typed again meanwhile
  d.info = info;
  if (info) {
    if (!d.nameTouched) $("#pqNewName").value = info.name;
    const k = info.plates.length === 1 ? String(info.plates[0]) : "";
    d.rows = [pqBlankRow(info.rows?.[k] || {})];
  }
  pqRenderNew();
}

$("#pqNewForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  clearTimeout(pqPathTimer);
  const d = pq.draft, path = $("#pqNewPath").value.trim();
  if (path && (!d.info || d.info.shown !== path.replace(/^"|"$/g, ""))) await pqLookPath();
  const multi = (d.info?.plates.length || 0) > 1;
  const rows = d.rows.map((r) => ({ ...r, plate: multi && r.plate ? Number(r.plate) : null }));
  const body = { name: $("#pqNewName").value, category_id: $("#pqNewCat").value, rows,
                 due: $("#pqNewDue").value, customer: $("#pqNewCustomer").value, order_no: $("#pqNewOrder").value,
                 notes: $("#pqNewNotes").value, tags: $("#pqNewTags").value };
  if (path) body.source = { pasted: path };
  try {
    const made = await api("POST", "/api/pq/tickets", body);
    $("#pqNewDlg").close();
    pqToast(made.length === 1 ? "Added" : `Added ${made.length}`);
    pqSoon(0);
  } catch (err) { $("#pqNewError").textContent = err.message; }
});

// ---------------------------------------------------------------- edit
// Same box as New (minus Copies): name, path + Browse, colors / min size / plate / multi, category, folded extras.
function pqPlateSelect(plates, sel, id) {
  return plates.length > 1
    ? `<select id="${id}"><option value="">All</option>${plates.map((n) => `<option value="${n}" ${String(sel ?? "") === String(n) ? "selected" : ""}>${n}</option>`).join("")}</select>`
    : `<select id="${id}" disabled><option>${plates.length === 1 ? plates[0] : "–"}</option></select>`;
}
function pqOpenEdit(t) {
  pq.edit = t;
  pq.editInfo = null; pq.editSeq = 0; pq.editPathChanged = false;
  $("#pqEditTitle").textContent = t.status === "done" ? "Done" : "Edit";
  const more = !!(t.due || t.customer || t.order_no || t.notes);
  $("#pqEditBody").innerHTML = `
    <div class="pq-new-top">
      <div class="pq-new-fields">
        <label class="field"><span>Name</span><input id="pqeName" maxlength="120" value="${esc(t.name)}"></label>
        <div class="field"><span>Path</span><div class="pq-pathrow">
          <input id="pqePath" aria-label="Path" maxlength="500" value="${esc(t.path_shown || "")}" placeholder="Paste a file or folder path (optional)" autocomplete="off" spellcheck="false">
          <button type="button" class="btn" data-browse="pqePath">Browse</button></div></div>
        <div class="pq-copyrow" id="pqeCopy" ${t.path_shown ? "" : "hidden"}>
          <button type="button" class="btn ghost mini" data-ecopy="dir">Copy folder path</button>
          <button type="button" class="btn ghost mini" data-ecopy="file">Copy file path</button></div>
        <p class="note" id="pqePathNote"></p>
        ${t.done_at ? `<p class="note">Done ${esc(new Date(t.done_at).toLocaleString())}</p>` : ""}
      </div>
      <div class="pq-new-pic" id="pqePic" hidden></div>
    </div>
    <div class="pq-row">
      <label><span>Colors</span><input type="number" min="0" max="99" id="pqeColors" value="${t.colors ?? ""}" placeholder="–"></label>
      <label><span>Min size</span><select id="pqeSize"><option value="">Any</option>${PQ_SIZES.map((s) => `<option ${t.min_size === s ? "selected" : ""}>${s}</option>`).join("")}</select></label>
      <label><span>Plate</span><span id="pqePlateWrap">${pqPlateSelect(t.plate ? [t.plate] : [], t.plate, "pqePlate")}</span></label>
      <label class="pq-cb"><input type="checkbox" id="pqeMulti" ${t.multi ? "checked" : ""}> Multi-toolhead preferred</label>
    </div>
    <label class="field"><span>Category${t.status === "queued" ? "" : ` <span class="muted">(its color bar; back to the queue goes here)</span>`}</span>
      <select id="pqeCat">${pqCatOptions(t.category_id)}</select></label>
    <label class="field"><span>Tags</span><input id="pqeTags" maxlength="400" list="pqTagList" autocomplete="off"
      value="${esc((t.tags || []).join(", "))}" placeholder="Comma between tags, e.g. Holiday, Etsy"></label>
    <details id="pqeMore" ${more ? "open" : ""}><summary>Due date, customer, notes</summary>
      <div class="pq-row">
        <label><span>Due</span><input type="date" id="pqeDue" value="${esc(t.due || "")}"></label>
        <label><span>Customer</span><input id="pqeCustomer" maxlength="80" list="pqCustList" autocomplete="off" value="${esc(t.customer || "")}"></label>
        <label><span>Order #</span><input id="pqeOrder" maxlength="40" value="${esc(t.order_no || "")}"></label>
      </div>
      <label class="field"><span>Notes</span><textarea id="pqeNotes" rows="3" maxlength="2000">${esc(t.notes || "")}</textarea></label>
    </details>`;
  $("#pqEditError").textContent = "";
  $("#pqEditDupPlates").hidden = !(t.file_kind === "3mf" && t.has_image);
  $("#pqEditRequeue").hidden = t.status === "queued";       // lined up or done: one click back to its category
  pqEditPic();
  $("#pqEditDlg").showModal();
  if (t.path_shown) pqEditLook();
}
function pqEditPic() {
  const t = pq.edit, info = pq.editInfo;
  const plate = Number($("#pqePlate")?.value) || null;
  let src = "";
  if (info) {
    if (info.readable && (info.kind === "3mf" || info.kind === "folder")) {
      src = pqImgUrl(info, plate || (info.plates.length === 1 ? info.plates[0] : null));
    }
  } else if (!pq.editPathChanged && t.has_image) src = `/api/pq/tickets/${t.id}/image?k=${encodeURIComponent(t.match_key || "")}&v=${encodeURIComponent(t.img_v || "")}`;
  $("#pqePic").innerHTML = src ? `<img src="${src}" alt="" draggable="false">` : "";
  $("#pqePic").hidden = !src;
}
async function pqEditLook() {
  const text = $("#pqePath").value.trim().replace(/^"|"$/g, "");
  const seq = ++pq.editSeq;
  if (!text) { pq.editInfo = null; $("#pqePlateWrap").innerHTML = pqPlateSelect([], null, "pqePlate"); $("#pqePathNote").textContent = ""; pqEditPic(); return; }
  let info = null;
  try { info = await api("POST", "/api/pq/fileinfo", { pasted: text }); } catch (_) { info = null; }
  if (seq !== pq.editSeq || !$("#pqEditDlg").open) return;
  pq.editInfo = info;
  const keep = pq.editPathChanged ? null : pq.edit.plate;
  $("#pqePlateWrap").innerHTML = pqPlateSelect(info?.plates || [], keep, "pqePlate");
  $("#pqePathNote").textContent = !info ? "" : info.readable ? (info.kind === "stl" ? "STL: no picture." : "")
    : info.mapped ? "Not found on the server, kept as typed (no picture)."
    : "Kept as typed (no picture: that folder isn't mapped on the server).";
  pqEditPic();
}
let pqEditTimer = null;
$("#pqEditBody").addEventListener("input", (e) => {
  if (e.target.id === "pqePath") {
    pq.editPathChanged = true;
    $("#pqeCopy").hidden = !e.target.value.trim();
    clearTimeout(pqEditTimer);
    pqEditTimer = setTimeout(pqEditLook, 400);
  }
  if (e.target.id === "pqePlate") {
    pqEditPic();
    const n = $("#pqeName"), m = n.value.match(/^(.*) : plate \d+$/);      // keep the ": plate N" ending in step
    if (m) n.value = e.target.value ? `${m[1]} : plate ${e.target.value}` : m[1];
  }
});
$("#pqEditForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  clearTimeout(pqEditTimer);
  const t = pq.edit, sel = $("#pqePlate");
  const body = { name: $("#pqeName").value, colors: $("#pqeColors").value, min_size: $("#pqeSize").value,
                 multi: $("#pqeMulti").checked, due: $("#pqeDue").value, customer: $("#pqeCustomer").value,
                 order_no: $("#pqeOrder").value, notes: $("#pqeNotes").value, tags: $("#pqeTags").value,
                 source: { pasted: $("#pqePath").value.trim() },
                 plate: sel.disabled ? (pq.editPathChanged ? null : t.plate) : (sel.value || null) };
  try {
    if ($("#pqeCat").value !== t.category_id) {
      if (t.status === "queued") {     // in the queue: moves to the end of that category
        const c = pq.board.categories.find((x) => x.id === $("#pqeCat").value);
        await api("PUT", `/api/pq/categories/${c.id}/order`, { ids: [...c.tickets.map((x) => x.id), t.id] });
      } else body.category_id = $("#pqeCat").value;   // lined up / done: stays put, just changes category
    }
    await api("PATCH", `/api/pq/tickets/${t.id}`, body);
    $("#pqEditDlg").close();
    pqSoon(0);
  } catch (err) { $("#pqEditError").textContent = err.message; }
});
$("#pqEditRequeue").addEventListener("click", async () => {
  const t = pq.edit;
  await pqDo(() => t.status === "done" ? api("POST", `/api/pq/tickets/${t.id}/requeue`)
                                       : api("POST", `/api/pq/tickets/${t.id}/assign`, { printer_id: null }));
  $("#pqEditDlg").close();
});
$("#pqEditDupPlates").addEventListener("click", async () => {
  $("#pqEditDlg").close();
  await pqDupPlates(pq.edit.id);
});
$("#pqEditDup").addEventListener("click", async () => {
  await pqDo(() => api("POST", `/api/pq/tickets/${pq.edit.id}/duplicate`));
  $("#pqEditDlg").close();
  pqToast("Duplicated");
});
$("#pqEditBody").addEventListener("click", (e) => {
  const b = e.target.closest("[data-ecopy]");
  if (!b) return;
  const p = $("#pqePath").value.trim().replace(/^"|"$/g, "");
  if (p) pqCopy(b.dataset.ecopy === "dir" ? pqFolderOf(p) : p);
});

// ---------------------------------------------------------------- browse (New and Edit)
// Like Windows: the drives are the mapped paths as your computers show them (Y:\, Z:\), a clickable trail,
// folders first, then model files; List or Icons (a 3MF's own picture). Picking fills the Path box.
const pqB = { target: null, loc: null, path: "", data: null, seq: 0, kinds: "models" };
function pqBView() { try { return localStorage.getItem("pqBrowseView") || "icons"; } catch (_) { return "icons"; } }
const PQ_FOLDER_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true" fill="currentColor"><path d="M3 6.5A2.5 2.5 0 0 1 5.5 4h4l2 2h7A2.5 2.5 0 0 1 21 8.5v9a2.5 2.5 0 0 1-2.5 2.5h-13A2.5 2.5 0 0 1 3 17.5z"/></svg>';
const PQ_DRIVE_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="3" y="7" width="18" height="10" rx="2"/><circle cx="17" cy="12" r="1" fill="currentColor"/></svg>';
function pqBIcon(e) {
  if (e.kind === "location") return `<span class="pq-bico drive">${PQ_DRIVE_SVG}</span>`;
  if (e.kind === "folder") return `<span class="pq-bico folder">${PQ_FOLDER_SVG}</span>`;
  return `<span class="pq-bico file">${esc(e.kind.toUpperCase())}</span>`;
}
function pqBThumb(e) {
  if (e.kind !== "3mf") return pqBIcon(e);
  const url = `/api/pq/image?loc=${encodeURIComponent(e.loc)}&path=${encodeURIComponent(e.path)}&v=${encodeURIComponent(e.v || "")}`;
  return `<img src="${url}" alt="" loading="lazy" draggable="false" data-fallback="3MF">`;
}
function pqOpenBrowse(targetId, kinds = "models") {
  pqB.target = targetId;
  pqB.kinds = kinds;                                   // "print": sliced files a printer can print (.3mf, .gcode)
  pqBRenderView();
  $("#pqBrowseDlg").showModal();
  pqBrowseGo(pqB.loc, pqB.path);
}
async function pqBrowseGo(loc, path) {
  const seq = ++pqB.seq;
  $("#pqBrowseBody").setAttribute("aria-busy", "true");
  let data;
  try { data = await api("GET", `/api/pq/browse?${loc ? `loc=${encodeURIComponent(loc)}&` : ""}path=${encodeURIComponent(path || "")}&kinds=${pqB.kinds}`); }
  catch (err) {
    if (seq !== pqB.seq) return;
    if (loc) {                                         // folder gone: back to the drives, saying why
      pqB.loc = null; pqB.path = "";
      await pqBrowseGo(null, "");
      $("#pqBrowseBody").insertAdjacentHTML("afterbegin", `<p class="form-error">${esc(err.message)}</p>`);
    } else $("#pqBrowseBody").innerHTML = `<p class="form-error">${esc(err.message)}</p>`;
    return;
  }
  if (seq !== pqB.seq) return;
  pqB.loc = data.loc; pqB.path = data.path || ""; pqB.data = data;
  pqBRender();
}
function pqBSize() { try { return Number(localStorage.getItem("pqBrowseSize")) || 160; } catch (_) { return 160; } }
function pqBApplySize() {
  const n = Math.min(320, Math.max(80, pqBSize()));
  $("#pqBrowseBody").style.setProperty("--bsize", `${n}px`);
  $("#pqBrowseSize").value = String(n);
}
$("#pqBrowseSize").addEventListener("input", (e) => {
  try { localStorage.setItem("pqBrowseSize", e.target.value); } catch (_) { /* private mode */ }
  pqBApplySize();
});
function pqBRenderView() {
  const v = pqBView();
  $("#pqBrowseSizeWrap").hidden = v !== "icons";             // size only matters for Icons
  pqBApplySize();
  document.querySelectorAll("#pqBrowseView [data-v]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.v === v)));
  $("#pqBrowseBody").dataset.view = v;
}
function pqBRender() {
  const d = pqB.data;
  $("#pqBrowseBody").removeAttribute("aria-busy");
  const crumbs = [`<button type="button" data-go-loc="" data-go-path="">Drives</button>`];
  if (d.loc) {
    crumbs.push(`<button type="button" data-go-loc="${esc(d.loc)}" data-go-path="">${esc(d.loc_name)}</button>`);
    let acc = "";
    for (const part of (d.path || "").split("/").filter(Boolean)) {
      acc = acc ? `${acc}/${part}` : part;
      crumbs.push(`<button type="button" data-go-loc="${esc(d.loc)}" data-go-path="${esc(acc)}">${esc(part)}</button>`);
    }
  }
  $("#pqCrumbs").innerHTML = crumbs.join(`<span aria-hidden="true">›</span>`);
  $("#pqBrowseDir").hidden = !d.loc || pqB.kinds === "print";       // printing needs a file, not a folder
  const icons = pqBView() === "icons";
  const items = d.entries.map((e, i) => `<button type="button" class="pq-bitem" data-bi="${i}" title="${esc(e.shown || e.name)}">
      ${icons ? `<span class="pq-bthumb">${pqBThumb(e)}</span>` : pqBIcon(e)}<span class="pq-bname">${esc(e.name)}</span></button>`).join("");
  $("#pqBrowseBody").innerHTML = items
    ? `<div class="pq-bitems">${items}</div>`
    : `<p class="note">${d.loc ? "No folders or model files here." : "No mapped drives yet. Set PQ_PATHS in the compose file (see Queue settings)."}</p>`;
  $("#pqBrowseBody").querySelectorAll("img[data-fallback]").forEach((img) => {
    img.addEventListener("error", () => { img.replaceWith(Object.assign(document.createElement("span"), { className: "pq-bico file", textContent: "3MF" })); }, { once: true });
  });
  $("#pqBrowseBody").scrollTop = 0;
}
function pqBPick(shown, loc, path) {
  const input = $("#" + pqB.target);
  $("#pqBrowseDlg").close();
  if (!input) return;
  input.value = shown;
  input.dataset.loc = loc || ""; input.dataset.path = path || "";
  input.dispatchEvent(new Event("input", { bubbles: true }));
}
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-browse]");
  if (b) { e.preventDefault(); pqOpenBrowse(b.dataset.browse); }
});
$("#pqCrumbs").addEventListener("click", (e) => {
  const b = e.target.closest("[data-go-loc]");
  if (b) pqBrowseGo(b.dataset.goLoc || null, b.dataset.goPath);
});
$("#pqBrowseBody").addEventListener("click", (e) => {
  const b = e.target.closest("[data-bi]");
  if (!b) return;
  const en = pqB.data.entries[Number(b.dataset.bi)];
  if (en.kind === "location" || en.kind === "folder") pqBrowseGo(en.loc, en.path);
  else pqBPick(en.shown, en.loc, en.path);
});
$("#pqBrowseDir").addEventListener("click", () => { if (pqB.data?.loc) pqBPick(pqB.data.shown, pqB.data.loc, pqB.data.path); });
$("#pqBrowseView").addEventListener("click", (e) => {
  const b = e.target.closest("[data-v]");
  if (!b) return;
  try { localStorage.setItem("pqBrowseView", b.dataset.v); } catch (_) { /* private mode */ }
  pqBRenderView();
  if (pqB.data) pqBRender();
});

// ---------------------------------------------------------------- phone: one list at a time
function pqPane() { try { return localStorage.getItem("pqPane") || "cats"; } catch (_) { return "cats"; } }
function pqSyncPane() {
  const v = pqPane();
  document.body.dataset.pqpane = v;
  document.querySelectorAll("#pqPaneSeg [data-pane]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.pane === v)));
  const n = pq.board?.printers.length;
  const pb = $('#pqPaneSeg [data-pane="printers"]');
  if (pb) pb.textContent = n ? `Printers (${n})` : "Printers";
}
$("#pqPaneSeg").addEventListener("click", (e) => {
  const b = e.target.closest("[data-pane]");
  if (!b) return;
  try { localStorage.setItem("pqPane", b.dataset.pane); } catch (_) { /* private mode */ }
  pqSyncPane();
});
pqSyncPane();

// ---------------------------------------------------------------- inbox
$("#pqInboxBtn").addEventListener("click", () => { pqRenderInbox(); $("#pqInboxDlg").showModal(); });
async function pqRenderInbox() {
  const el = $("#pqInboxBody");
  let items;
  try { items = await api("GET", "/api/pq/inbox"); } catch (err) { el.innerHTML = `<p class="form-error">${esc(err.message)}</p>`; return; }
  if (!items.length) { el.innerHTML = `<p class="note">Nothing to sort. Prints PrintFloor sees that aren't in the queue show up here.</p>`; return; }
  const b = pq.board;
  el.innerHTML = items.map((i) => {
    const line = b.printers.find((p) => p.printer_id === i.printer_id)?.lineup || [];
    const queued = b.categories.flatMap((c) => c.tickets);
    const opt = (t) => `<option value="${t.id}">${esc(t.name)}</option>`;
    return `<div class="pq-inbox-item" data-iid="${i.id}">
      <div><b>${esc(i.print_name)}</b><div class="muted">${esc(i.printer_name || "")} · ${esc(new Date(i.ended_at).toLocaleString())}</div></div>
      <div class="pq-inbox-acts">
        <select aria-label="Which one"><option value="">Which one?</option>
          ${line.length ? `<optgroup label="Lined up on this printer">${line.map(opt).join("")}</optgroup>` : ""}
          <optgroup label="Queue">${queued.map(opt).join("")}</optgroup></select>
        <button type="button" class="btn" data-act="link">Link</button>
        <button type="button" class="btn ghost" data-act="new">New</button>
        <button type="button" class="btn ghost" data-act="dismiss">Not a job</button>
      </div></div>`;
  }).join("") + `<p class="note">Link it once: later prints of the same file count by themselves.</p>`;
}
$("#pqInboxBody").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-act]");
  if (!b) return;
  const item = b.closest("[data-iid]"), act = b.dataset.act;
  const body = { action: act };
  if (act === "link") {
    body.ticket_id = Number(item.querySelector("select").value);
    if (!body.ticket_id) { pqToast("Pick which one first"); return; }
  }
  await pqDo(() => api("POST", `/api/pq/inbox/${item.dataset.iid}`, body));
});

// ---------------------------------------------------------------- done + archive
function pqOpenDone() { pq.archive = null; pqRenderDone(); $("#pqDoneDlg").showModal(); }
$("#pqTagBtn").addEventListener("click", (e) => {
  const pick = pqTagPick().map((x) => x.toLowerCase());
  pqPop(e.currentTarget, `<div class="pq-pop-sec">Show tickets tagged</div>
    ${(pq.board.tags || []).map((g) => `<label class="pq-cb"><input type="checkbox" value="${esc(g)}" ${pick.includes(g.toLowerCase()) ? "checked" : ""}> ${esc(g)}</label>`).join("")}
    <div class="pq-pop-foot"><button type="button" class="btn ghost" data-a="clear">Show all</button></div>`, (ev) => {
    const el = $("#pqPop");
    if (ev.target.closest("[data-a=clear]")) { pqTagSave([]); pqPopClose(); }
    else if (ev.target.matches("input[type=checkbox]")) pqTagSave([...el.querySelectorAll("input:checked")].map((x) => x.value));
    else return;
    pqRender();
  });
});
$("#pqMenuBtn").addEventListener("click", (e) => {
  pqPop(e.currentTarget, `
    <button type="button" role="menuitem" data-a="done">Done &amp; archive</button>
    <button type="button" role="menuitem" data-a="customers">Customers</button>`, (ev) => {
    const b = ev.target.closest("[data-a]");
    if (!b) return;
    pqPopClose();
    if (b.dataset.a === "done") pqOpenDone(); else if (b.dataset.a === "customers") pqOpenCustomers();
  });
});
function pqDoneRow(t) {
  const prn = pq.board.printers.find((p) => p.printer_id === t.done_printer)?.name
    || pq.board.not_added.find((p) => p.id === t.done_printer)?.name || "";
  return `<li data-tid="${t.id}">${pqImg(t, "pq-img")}<div><b>${esc(t.name)}</b>
    <div class="muted">${esc(new Date(t.done_at).toLocaleString())}${prn ? ` · ${esc(prn)}` : ""}</div></div>
    <button type="button" class="btn ghost" data-requeue="${t.id}">Back to queue</button></li>`;
}
function pqRenderDone() {
  const b = pq.board;
  $("#pqDoneBody").innerHTML = `<p class="note">Finished in the last ${b.settings.done_days} day(s).</p>
    <ul class="pq-donelist">${b.done.map(pqDoneRow).join("") || `<li class="muted">None</li>`}</ul>
    <h3 class="pq-h3">Archive</h3>
    ${pq.archive ? `<ul class="pq-donelist">${pq.archive.map(pqDoneRow).join("") || `<li class="muted">Empty</li>`}</ul>
      ${pq.archive.length >= 200 ? `<button type="button" class="btn" id="pqArchMore">Older</button>` : ""}`
      : `<button type="button" class="btn" id="pqArchLoad">Show archive</button>`}`;
}
$("#pqDoneBody").addEventListener("click", async (e) => {
  if (e.target.closest("#pqArchLoad")) { pq.archive = await api("GET", "/api/pq/archive"); pqRenderDone(); return; }
  if (e.target.closest("#pqArchMore")) {
    const last = pq.archive[pq.archive.length - 1];
    pq.archive = pq.archive.concat(await api("GET", `/api/pq/archive?before=${encodeURIComponent(last.done_at)}`));
    pqRenderDone(); return;
  }
  const r = e.target.closest("[data-requeue]");
  if (r) {
    await pqDo(() => api("POST", `/api/pq/tickets/${r.dataset.requeue}/requeue`));
    if (pq.archive) pq.archive = pq.archive.filter((x) => x.id !== Number(r.dataset.requeue));
  }
});

// ---------------------------------------------------------------- settings
function pqOpenSettings() {
  if (!pq.board) return;
  const s = pq.board.settings;
  pq.settingsDraft = {
    dirty: false, enabled: s.enabled, done_days: s.done_days, image_check_min: s.image_check_min, show_inbox: !!s.show_inbox, card_defaults: [...s.card_defaults],
    cats: pq.board.categories.map((c) => ({ id: c.id, name: c.name, priority: c.priority, color: c.color || "", n: c.tickets.length })),
    moves: {}, locations: s.saved_locations.map((l) => ({ ...l })),
  };
  pqRenderSettings();
  $("#pqSettingsDlg").showModal();
}
$("#pqSettingsMenu").addEventListener("click", async () => { if (!pq.board) await pqLoad(); pqOpenSettings(); });

function pqRenderSettings() {
  const d = pq.settingsDraft, b = pq.board;
  if (!d) return;
  const removed = b.categories.filter((c) => !d.cats.some((x) => x.id === c.id));
  $("#pqSettingsBody").innerHTML = `
    <label class="pq-cb"><input type="checkbox" id="pqsEnabled" ${d.enabled ? "checked" : ""}> Show PrintQueue</label>
    <label class="pq-cb"><input type="checkbox" id="pqsInbox" ${d.show_inbox ? "checked" : ""}> Show the Inbox (prints PrintQueue couldn't match to a ticket; they're collected either way)</label>

    <h3 class="pq-h3">Categories</h3>
    <p class="note">Lower priority number goes first. Same number: the one further left goes first.</p>
    <div class="pq-set-list">${d.cats.map((c, i) => `<div class="pq-set-row" data-i="${i}">
      <input data-k="name" maxlength="40" value="${esc(c.name)}" aria-label="Name">
      <input data-k="priority" type="number" min="1" max="999" value="${c.priority}" aria-label="Priority" class="pq-num">
      <label class="pq-cb pq-catcolor" title="Bar on its cards when lined up on a printer"><input type="checkbox" data-k="hascolor" ${c.color ? "checked" : ""}> Color
        <input type="color" data-k="color" value="${esc((c.color || "#22c55e").toLowerCase())}" ${c.color ? "" : "disabled"} aria-label="Color for ${esc(c.name)}"></label>
      <button type="button" class="icon-btn mini" data-mv="-1" ${i ? "" : "disabled"} aria-label="Move left">▲</button>
      <button type="button" class="icon-btn mini" data-mv="1" ${i < d.cats.length - 1 ? "" : "disabled"} aria-label="Move right">▼</button>
      <button type="button" class="icon-btn mini" data-rm aria-label="Remove">✕</button></div>`).join("")}</div>
    ${removed.map((c) => `<label class="field pq-move"><span>“${esc(c.name)}” has ${c.tickets.length} ticket(s). Move them to</span>
      <select data-move="${c.id}">${d.cats.map((x, i) => `<option value="${x.id || "new" + i}" ${(d.moves[c.id] || "") === (x.id || "new" + i) ? "selected" : ""}>${esc(x.name)}</option>`).join("")}</select></label>`).join("")}
    <button type="button" class="btn" id="pqsAddCat">Add category</button>

    <h3 class="pq-h3">Printers</h3>
    <p class="note">Filled in from PrintFloor. Change anything it got wrong; blank = use what PrintFloor reports. Used only for warnings.</p>
    <div class="pq-set-list">${b.printers.map((p) => `<div class="pq-set-row pq-prow" data-pid="${esc(p.printer_id)}">
      <span class="pq-pname">${esc(p.name)}</span>
      <label>Toolheads<select data-k="toolheads"><option value="">Auto (${p.detected.toolheads ?? "?"})</option>
        ${[1, 2, 3, 4, 5, 6, 7, 8].map((n) => `<option ${p.set.toolheads === n ? "selected" : ""}>${n}</option>`).join("")}</select></label>
      <label>Colors<input data-k="slots" type="number" min="1" max="64" class="pq-num" value="${p.set.slots ?? ""}" placeholder="${p.detected.slots ?? "?"}"></label>
      <label>Size<select data-k="size"><option value="">Auto (${esc(p.detected.size)})</option>
        ${PQ_SIZES.map((s) => `<option ${p.set.size === s ? "selected" : ""}>${s}</option>`).join("")}</select></label>
      <button type="button" class="icon-btn mini" data-prm aria-label="Remove ${esc(p.name)} from the queue">✕</button></div>`).join("")
      || `<p class="muted">None yet.</p>`}</div>
    ${b.not_added.length ? `<div class="pq-add-pr"><select id="pqsAddPr">${b.not_added.map((p) => `<option value="${esc(p.id)}">${esc(p.name)} (${esc(p.model)})</option>`).join("")}</select>
      <button type="button" class="btn" id="pqsAddPrBtn">Add to queue</button></div>` : ""}

    <h3 class="pq-h3">File paths</h3>
    <p class="note">Pasted paths that start with one of these get plate pictures. Easiest: in the compose file mount the
      folder and set PQ_PATHS, e.g. <code>PQ_PATHS: 'Y:\\=/models'</code>.</p>
    ${b.settings.env_locations.length ? `<ul class="pq-maplist">${b.settings.env_locations.map((l) =>
      `<li><code>${esc(l.show_as)}</code> → <code>${esc(l.path)}</code> <span class="muted">(compose file)</span></li>`).join("")}</ul>` : ""}
    <div class="pq-set-list">${d.locations.map((l, i) => `<div class="pq-set-row pq-lrow" data-li="${i}">
      <input data-k="show_as" value="${esc(l.show_as)}" placeholder="Y:\\" aria-label="Path on your computers">
      <span aria-hidden="true">→</span>
      <input data-k="path" value="${esc(l.path)}" placeholder="/models" aria-label="Folder on the server">
      <button type="button" class="icon-btn mini" data-lrm aria-label="Remove">✕</button></div>`).join("")}</div>
    <button type="button" class="btn" id="pqsAddLoc">Add path</button>

    <h3 class="pq-h3">Cards</h3>
    <label class="field"><span>Keep done items on the board for (days)</span>
      <input type="number" id="pqsDays" min="0" max="365" value="${d.done_days}" class="pq-num"></label>
    <label class="field"><span>Check pictures for changed files every (minutes, 0 = never)</span>
      <input type="number" id="pqsImg" min="0" max="1440" value="${d.image_check_min}" class="pq-num"></label>
    <div class="field"><span>Always show on cards (besides name and picture)</span><div class="pq-checks" id="pqsFields">
      ${Object.entries(PQ_FIELD_LABEL).map(([k, l]) => `<label><input type="checkbox" value="${k}" ${d.card_defaults.includes(k) ? "checked" : ""}> ${l}</label>`).join("")}</div></div>`;
}
$("#pqSettingsBody").addEventListener("input", (e) => {
  const d = pq.settingsDraft;
  d.dirty = true;
  const cat = e.target.closest("[data-i]"), loc = e.target.closest("[data-li]");
  if (cat && e.target.dataset.k === "hascolor") {
    const c = d.cats[cat.dataset.i], pick = cat.querySelector('[data-k="color"]');
    c.color = e.target.checked ? pick.value.toUpperCase() : ""; pick.disabled = !e.target.checked;
  } else if (cat && e.target.dataset.k === "color") d.cats[cat.dataset.i].color = e.target.value.toUpperCase();
  else if (cat && e.target.dataset.k) d.cats[cat.dataset.i][e.target.dataset.k] = e.target.value;
  if (loc && e.target.dataset.k) d.locations[loc.dataset.li][e.target.dataset.k] = e.target.value;
  if (e.target.dataset.move) d.moves[e.target.dataset.move] = e.target.value;
  if (e.target.id === "pqsEnabled") d.enabled = e.target.checked;
  if (e.target.id === "pqsDays") d.done_days = e.target.value;
  if (e.target.id === "pqsImg") d.image_check_min = e.target.value;
  if (e.target.id === "pqsInbox") d.show_inbox = e.target.checked;
  if (e.target.closest("#pqsFields")) d.card_defaults = [...document.querySelectorAll("#pqsFields input:checked")].map((x) => x.value);
});
$("#pqSettingsBody").addEventListener("change", (e) => {
  const pr = e.target.closest("[data-pid]");
  if (pr && e.target.dataset.k) {
    pqDo(() => api("PATCH", `/api/pq/printers/${encodeURIComponent(pr.dataset.pid)}`, { [e.target.dataset.k]: e.target.value || null }));
  }
});
$("#pqSettingsBody").addEventListener("click", async (e) => {
  const d = pq.settingsDraft;
  const row = e.target.closest("[data-i]");
  const mv = e.target.closest("[data-mv]");
  if (mv && row) {
    const i = Number(row.dataset.i), j = i + Number(mv.dataset.mv);
    [d.cats[i], d.cats[j]] = [d.cats[j], d.cats[i]]; d.dirty = true; pqRenderSettings(); return;
  }
  if (e.target.closest("[data-rm]") && row) {
    if (d.cats.length === 1) { pqToast("Keep at least one category"); return; }
    d.cats.splice(Number(row.dataset.i), 1); d.dirty = true; pqRenderSettings(); return;
  }
  if (e.target.closest("#pqsAddCat")) {
    d.cats.push({ name: "New category", priority: Math.max(1, ...d.cats.map((c) => Number(c.priority) || 1)) + 1 });
    d.dirty = true; pqRenderSettings(); return;
  }
  if (e.target.closest("#pqsAddLoc")) { d.locations.push({ name: "", path: "", show_as: "" }); d.dirty = true; pqRenderSettings(); return; }
  const lr = e.target.closest("[data-lrm]");
  if (lr) { d.locations.splice(Number(lr.closest("[data-li]").dataset.li), 1); d.dirty = true; pqRenderSettings(); return; }
  if (e.target.closest("#pqsAddPrBtn")) {
    await pqDo(() => api("POST", "/api/pq/printers", { printer_id: $("#pqsAddPr").value }));
    pq.board = await api("GET", "/api/pq/board"); pqRenderSettings(); return;
  }
  const prm = e.target.closest("[data-prm]");
  if (prm) {
    await pqDo(() => api("DELETE", `/api/pq/printers/${encodeURIComponent(prm.closest("[data-pid]").dataset.pid)}`));
    pq.board = await api("GET", "/api/pq/board"); pqRenderSettings();
  }
});
$("#pqSettingsForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const d = pq.settingsDraft;
  $("#pqSettingsError").textContent = "";
  try {
    const cats = d.cats.map((c, i) => ({ id: c.id, name: c.name, priority: Number(c.priority) || 1, color: c.color || "", ref: c.id ? null : "new" + i }));
    const moves = {};
    for (const c of pq.board.categories) {
      if (!d.cats.some((x) => x.id === c.id)) moves[c.id] = d.moves[c.id] || cats[0].id || cats[0].ref;
    }
    await api("PUT", "/api/pq/categories", { categories: cats, moves });
    await api("PUT", "/api/pq/settings", { enabled: d.enabled, done_days: Number(d.done_days) || 0,
      image_check_min: Math.max(0, Number(d.image_check_min) || 0), show_inbox: d.show_inbox,
      card_defaults: d.card_defaults,
      locations: d.locations.filter((l) => l.show_as || l.path).map((l) => ({ ...l, name: l.name || l.show_as || l.path })) });
    d.dirty = false;
    pq.settingsDraft = null;
    $("#pqSettingsDlg").close();
    pqSoon(0);
  } catch (err) { $("#pqSettingsError").textContent = err.message; }
});
$("#pqSettingsDlg").addEventListener("close", () => { pq.settingsDraft = null; });

pqLoad();

// Splitter between categories and printers: width of the categories side in % of the board, per browser
{
  const board = document.querySelector(".pq-board"), split = $("#pqSplit");
  const get = () => { try { return Number(localStorage.getItem("pqSplit")) || null; } catch (_) { return null; } };
  const apply = (pct) => {
    if (pct) board.style.setProperty("--pqsplit", `minmax(0, ${pct}%)`); else board.style.removeProperty("--pqsplit");
    split.setAttribute("aria-valuenow", String(Math.round(pct || 40)));
  };
  const set = (pct) => {
    pct = pct == null ? null : Math.max(15, Math.min(85, pct));
    try { pct ? localStorage.setItem("pqSplit", String(pct)) : localStorage.removeItem("pqSplit"); } catch (_) { /* private mode */ }
    apply(pct);
  };
  const now = () => { const r = board.getBoundingClientRect(); return ($("#pqCols").getBoundingClientRect().width / r.width) * 100; };
  apply(get());
  split.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    e.preventDefault();
    split.setPointerCapture(e.pointerId);
    split.classList.add("drag"); document.body.classList.add("pq-resizing");
    const r = board.getBoundingClientRect();
    const move = (ev) => set(((ev.clientX - r.left - 8) / r.width) * 100);
    const up = () => {
      split.classList.remove("drag"); document.body.classList.remove("pq-resizing");
      split.removeEventListener("pointermove", move); split.removeEventListener("pointerup", up); split.removeEventListener("pointercancel", up);
    };
    split.addEventListener("pointermove", move); split.addEventListener("pointerup", up); split.addEventListener("pointercancel", up);
  });
  split.addEventListener("dblclick", () => set(null));
  split.addEventListener("keydown", (e) => {
    if (e.key === "ArrowLeft" || e.key === "ArrowRight") { e.preventDefault(); set((get() || now()) + (e.key === "ArrowLeft" ? -2 : 2)); }
    else if (e.key === "Home" || e.key === "Escape") set(null);
  });
}

// ---------------------------------------------------------------- customers (⋯ → Customers)
// Customers across time: where they came from, how many orders, what got printed. Totals per source show where
// advertising time pays off. Tickets point at a customer by name; a new name on a ticket adds the customer.
const PQ_SOURCES = ["FB Marketplace", "Shopify", "Etsy", "Vendor event", "Word of mouth", "Website", "Repeat"];
const pqC = { list: null, q: "", open: null };
const pqDay = (iso) => iso ? new Date(iso).toLocaleDateString([], { month: "short", day: "numeric", year: "numeric" }) : "";
async function pqOpenCustomers() {
  pqC.open = null; pqC.q = "";
  $("#pqCustDlg").showModal();
  await pqCustLoad();
}
async function pqCustLoad() {
  $("#pqCustBody").innerHTML = `<p class="muted">Loading…</p>`;
  try { pqC.list = await api("GET", "/api/pq/customers"); } catch (e) { $("#pqCustBody").innerHTML = `<p class="form-error">${esc(e.message)}</p>`; return; }
  const srcs = new Set([...PQ_SOURCES, ...pqC.list.customers.map((c) => c.source).filter(Boolean)]);
  $("#pqSrcList").innerHTML = [...srcs].map((x) => `<option value="${esc(x)}">`).join("");
  pqC.open ? pqCustOpen(pqC.open) : pqCustRenderList();
}
function pqCustRenderList() {
  const L = pqC.list, q = pqC.q.toLowerCase();
  const rows = L.customers.filter((c) => !q || [c.name, c.email, c.phone, c.source].some((x) => (x || "").toLowerCase().includes(q)));
  $("#pqCustTitle").textContent = "Customers";
  $("#pqCustBody").innerHTML = `
    <div class="pq-src"><div class="pq-pop-sec">By source</div>
      <table class="pq-tbl"><thead><tr><th>Source</th><th>Customers</th><th>Came back</th><th>Orders</th><th>Prints done</th></tr></thead><tbody>
      ${L.sources.map((s) => `<tr><td>${s.source ? esc(s.source) : `<span class="muted">Not set</span>`}</td><td>${s.customers}</td>
        <td>${s.repeat}</td><td>${s.orders}</td><td>${s.prints_done}</td></tr>`).join("") || `<tr><td colspan="5" class="muted">No customers yet</td></tr>`}
      </tbody></table></div>
    <div class="pq-cust-tools"><input type="search" id="pqCustQ" placeholder="Search name, email, phone, source" value="${esc(pqC.q)}">
      <button type="button" class="btn" id="pqCustNew">+ Customer</button></div>
    <table class="pq-tbl pq-cust-tbl"><thead><tr><th>Name</th><th>Source</th><th>Orders</th><th>Done</th><th>Open</th><th>Last</th></tr></thead><tbody>
      ${rows.map((c) => `<tr data-cust="${c.id}" tabindex="0"><td><b>${esc(c.name)}</b>${c.orders > 1 ? ` <span class="pq-badge tag">repeat</span>` : ""}</td>
        <td>${esc(c.source || "")}</td><td>${c.orders}</td><td>${c.prints_done}</td><td>${c.open}</td><td>${esc(pqDay(c.last))}</td></tr>`).join("")
        || `<tr><td colspan="6" class="muted">Nobody matches</td></tr>`}
    </tbody></table>`;
}
async function pqCustOpen(id) {
  pqC.open = id;
  const c = id === "new" ? { id: "new", name: "", email: "", phone: "", source: "", notes: "", tickets: [] }
    : await api("GET", `/api/pq/customers/${id}`).catch((e) => ({ error: e.message }));
  if (c.error) { $("#pqCustBody").innerHTML = `<p class="form-error">${esc(c.error)}</p>`; return; }
  $("#pqCustTitle").textContent = c.name || "New customer";
  const st = (t) => t.status === "done" ? `Done ${esc(pqDay(t.done_at))}` : t.status === "assigned" ? `On ${esc(pqPrinterName(t.printer_id) || "a printer")}` : "Waiting";
  $("#pqCustBody").innerHTML = `
    <button type="button" class="btn ghost" id="pqCustBack">← All customers</button>
    <form id="pqCustForm" class="pq-cust-form" novalidate>
      <label class="field"><span>Name</span><input id="pqcName" maxlength="80" value="${esc(c.name)}"></label>
      <div class="pq-row">
        <label><span>Email</span><input id="pqcEmail" type="email" maxlength="120" value="${esc(c.email || "")}"></label>
        <label><span>Phone</span><input id="pqcPhone" maxlength="40" value="${esc(c.phone || "")}"></label>
        <label><span>Source</span><input id="pqcSource" maxlength="60" list="pqSrcList" autocomplete="off" placeholder="FB Marketplace, Shopify…" value="${esc(c.source || "")}"></label>
      </div>
      <label class="field"><span>Notes</span><textarea id="pqcNotes" rows="3" maxlength="2000">${esc(c.notes || "")}</textarea></label>
      <p class="form-error" id="pqcError" role="alert"></p>
      <div class="pq-cust-save"><button type="submit" class="btn primary">${id === "new" ? "Add" : "Save"}</button></div>
    </form>
    ${id === "new" ? "" : `<div class="pq-pop-sec">Prints (${c.tickets.length})</div>
    <ul class="pq-cust-tickets">${c.tickets.map((t) => `<li><span>${esc(t.name)}${t.order_no ? ` <span class="muted">#${esc(t.order_no)}</span>` : ""}</span>
      <span class="muted">${st(t)}</span></li>`).join("") || `<li class="muted">Nothing yet</li>`}</ul>`}`;
  $("#pqcName").focus();
}
$("#pqCustBody").addEventListener("input", (e) => {
  if (e.target.id === "pqCustQ") { pqC.q = e.target.value; const pos = e.target.selectionStart; pqCustRenderList(); const q = $("#pqCustQ"); q.focus(); q.setSelectionRange(pos, pos); }
});
$("#pqCustBody").addEventListener("click", (e) => {
  const r = e.target.closest("[data-cust]");
  if (r) return pqCustOpen(Number(r.dataset.cust));
  if (e.target.closest("#pqCustNew")) return pqCustOpen("new");
  if (e.target.closest("#pqCustBack")) { pqC.open = null; return pqCustLoad(); }
});
$("#pqCustBody").addEventListener("keydown", (e) => {
  const r = e.target.closest("[data-cust]");
  if (r && e.key === "Enter") pqCustOpen(Number(r.dataset.cust));
});
$("#pqCustBody").addEventListener("submit", async (e) => {
  e.preventDefault();
  const body = { name: $("#pqcName").value, email: $("#pqcEmail").value, phone: $("#pqcPhone").value,
                 source: $("#pqcSource").value, notes: $("#pqcNotes").value };
  try {
    const c = pqC.open === "new" ? await api("POST", "/api/pq/customers", body) : await api("PATCH", `/api/pq/customers/${pqC.open}`, body);
    pqToast("Saved"); pqC.open = c.id; await pqCustLoad(); pqSoon(0);
  } catch (err) { $("#pqcError").textContent = err.message; }
});
