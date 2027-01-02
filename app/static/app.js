"use strict";
/* PF PrintFloor - read-only status. No build step, no external scripts. */

const $ = (s, el = document) => el.querySelector(s);

/* A modal opening or closing must never leave the page scrolled sideways (seen in the installed Edge app:
   Details shifted the board left and it stayed there). Whatever moved it, put the page back where it was. */
{
  const show = HTMLDialogElement.prototype.showModal;
  HTMLDialogElement.prototype.showModal = function () {
    const x = scrollX;
    show.call(this);
    if (scrollX !== x) scrollTo(x, scrollY);
    this.addEventListener("close", () => {
      if (scrollX !== x) scrollTo(x, scrollY);
      requestAnimationFrame(() => { if (scrollX !== x) scrollTo(x, scrollY); });
    }, { once: true });
  };
}
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const state = { printers: [], catalog: [], account: null, detailsId: null, view: "full", overlayId: null,
                filter: new Set(), locs: new Set(), groupBy: "none", collapsed: new Set(), laneOrder: {},
                layout: { dashboard: { name: "PF PrintFloor", banner: true }, locations: { items: [], default: null } } };
const VIEWS = ["full", "compact", "list", "lanes"];   // lanes: Labs (new look) only

// Card size: Full or Compact for every card, remembered in this browser. In Compact, Expand opens
// one card full-size in an overlay; the grid itself stays compact.
function loadView() {
  try { state.view = VIEWS.includes(localStorage.getItem("view")) ? localStorage.getItem("view") : "full"; }
  catch (_) { /* storage blocked: default to Full */ }
  if (state.view === "lanes" && document.documentElement.dataset.look !== "b") state.view = "full";   // Lanes: new look only
}
function saveView() {
  try { localStorage.setItem("view", state.view); } catch (_) { /* ignore */ }
}

const JOB_LABEL = {
  idle: "Idle", preparing: "Preparing", printing: "Printing", paused: "Paused", finished: "Finished",
  cancelled: "Cancelled", failed: "Failed", error: "Error", unknown: "Unknown",
};
const CONN_LABEL = {
  connecting: "Connecting", offline: "Offline", auth_error: "Access code rejected",
  busy: "Connection slots full", error: "Driver error",
};
// no name yet while it heats up and reads the file
const noJob = (st) => (ACTIVE.has(st?.state) ? "Getting ready…" : "No job running");
const ACTIVE = new Set(["printing", "preparing", "paused"]);

// ---------------------------------------------------------------- api
async function api(method, url, body) {
  const r = await fetch(url, {
    method, headers: body ? { "Content-Type": "application/json" } : {},
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!r.ok) {
    let msg = `${r.status} ${r.statusText}`;
    try {
      const j = await r.json();
      if (typeof j.detail === "string") msg = j.detail;
      else if (Array.isArray(j.detail)) msg = j.detail.map((d) => `${d.loc?.slice(-1)[0]}: ${d.msg}`).join("; ");
    } catch (_) { /* not json */ }
    throw new Error(msg);
  }
  return r.status === 204 ? null : r.json();
}

// ---------------------------------------------------------------- formatting
function fmtDur(s) {
  if (s == null) return "";
  s = Math.max(0, Math.round(s));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60);
  return h ? `${h}h ${String(m).padStart(2, "0")}m` : `${m}m`;
}
function fmtEta(iso) {
  if (!iso) return "";
  const d = new Date(iso), now = new Date();
  const t = d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  if (d.toDateString() === now.toDateString()) return t;
  return `${d.toLocaleDateString([], { weekday: "short" })} ${t}`;
}
function fmtTemp(t) {
  if (!t || t.current == null) return "";
  const cur = Math.round(t.current);
  return t.target ? `${cur}°<span class="tgt">/${Math.round(t.target)}°</span>` : `${cur}°`;
}

// Offline cards: when the printer itself last reported. Today: "9:14 AM"; this week: "Mon 9:14 AM"; older: "Oct 28".
function fmtSeen(iso) {
  if (!iso) return "";
  const d = new Date(iso), now = new Date();
  const t = d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
  if (d.toDateString() === now.toDateString()) return t;
  if (now - d < 6 * 864e5) return `${d.toLocaleDateString([], { weekday: "short" })} ${t}`;
  return d.toLocaleDateString([], { month: "short", day: "numeric", ...(d.getFullYear() === now.getFullYear() ? {} : { year: "numeric" }) });
}
function fmtUp(iso) {                 // "3 d 4 h" / "5 h 12 min" since the printer's computer started
  const m = Math.max(0, Math.floor((Date.now() - new Date(iso)) / 60000));
  const d = Math.floor(m / 1440), h = Math.floor((m % 1440) / 60);
  return d ? `${d} d ${h} h` : h ? `${h} h ${m % 60} min` : `${m} min`;
}
function seenText(p) {
  const st = p.status;
  const off = p.power?.on === false || (st && st.connection !== "online" && st.connection !== "connecting");
  return off && st?.last_seen_at ? `Last seen ${fmtSeen(st.last_seen_at)}` : "";
}

// Automatic power cycle: one short line for the card's bottom slot (and the list's Time column).
const PAUSE_SVG = '<svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true" fill="currentColor"><rect x="6" y="5" width="4" height="14" rx="1"/><rect x="14" y="5" width="4" height="14" rx="1"/></svg>';
const PLAY_SVG = '<svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true" fill="currentColor"><path d="M7 5l12 7-12 7z"/></svg>';
const RESTART_SVG = '<svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M4 12a8 8 0 1 0 2.4-5.7"/><path d="M4 4v4h4"/></svg>';
function cycleInfo(p) {
  const a = p.autocycle;
  if (!a || !a.enabled || seenText(p)) return null;
  const mins = (iso) => Math.max(0, Math.ceil((new Date(iso) - Date.now()) / 60000));
  switch (a.phase) {
    case "scheduled": return { cls: "", text: `Reboot at ${fmtEta(a.at)}`, tip: "Automatic power cycle" };
    case "countdown": { const m = mins(a.at); return { cls: "soon", text: m ? `Reboot in ${m} min` : "Rebooting now", tip: "Automatic power cycle", btns: ["pause", "restart"] }; }
    case "paused": return { cls: "", text: "Reboot paused", btns: ["resume"], tip: `Automatic power cycle skipped until ${fmtEta(a.until)}` };
    case "cycling": return { cls: "busy", text: "Rebooting…", tip: "Automatic power cycle: plug off, 15 s, plug on" };
    case "failed": return { cls: "bad", text: "Reboot failed", tip: a.note || "" };
    case "waiting": return ["printing", "preparing", "receiving a file"].includes(a.why)
      ? { cls: "", text: "Reboot after this print", tip: "Automatic power cycle is due" }
      : { cls: "", text: "Reboot waiting", tip: `Automatic power cycle is due, waiting: ${a.why}` };
    default: return null;
  }
}
const inCycle = (p) => ["countdown", "paused", "cycling"].includes(p.autocycle?.enabled && p.autocycle.phase);
function cycleHTML(p) {
  const c = cycleInfo(p);
  if (!c) return "";
  const btn = { pause: ["data-cycle=\"pause\"", "Pause: skip today's power cycle", PAUSE_SVG],
                restart: ["data-cycle=\"restart\"", "Restart the countdown", RESTART_SVG],
                resume: ["data-cycle=\"resume\"", "Resume automatic power cycle", PLAY_SVG] };
  return `<span class="cycle ${c.cls}" title="${esc(c.tip || "")}">${esc(c.text)}</span>${(c.btns || []).map((b) =>
    `<button type="button" class="mini-btn" ${btn[b][0]} title="${btn[b][1]}" aria-label="${btn[b][1]} (${esc(p.name)})">${btn[b][2]}</button>`).join("")}`;
}
// Card's bottom slot, most important first: offline "Last seen", the power-cycle line, then uptime (U1).
function upText(p) {
  const st = p.status;
  return st?.booted_at && st.connection === "online" ? `Up ${fmtUp(st.booted_at)}` : "";
}
function slotHTML(p) {
  const seen = seenText(p);
  if (seen) return `<span class="muted">${esc(seen)}</span>`;
  const cyc = cycleHTML(p);
  if (cyc) return cyc;
  const up = upText(p);
  return up ? `<span class="muted" title="Since ${esc(fmtWhen(p.status.booted_at))}">${esc(up)}</span>` : "";
}

// ---------------------------------------------------------------- pieces
function activeSlot(st) {
  for (const u of st?.filament || []) for (const s of u.slots) if (s.active) return s;
  return null;
}
function slotStyle(s) {
  if (!s.present) return "";
  const cols = [s.color_hex, ...(s.extra_colors || [])].filter((c) => /^#[0-9a-f]{6}$/i.test(c || ""));   // goes into CSS
  if (cols.length > 1) {
    const step = 360 / cols.length;
    const stops = cols.map((c, i) => `${c} ${i * step}deg ${(i + 1) * step}deg`).join(", ");
    return `--c: conic-gradient(${stops})`;
  }
  return cols.length ? `--c: ${cols[0]}` : "--c: var(--track)";
}
function slotName(s) {
  if (!s || !s.present) return "Empty";
  const mat = s.sub_type && s.material && s.sub_type.includes(s.material) ? s.sub_type
    : [s.material, s.sub_type].filter(Boolean).join(" ");
  return mat || "Unknown filament";
}
function spoolEl(s) {
  const cls = ["spool", s.present ? "" : "empty", s.active ? "active" : ""].join(" ").trim();
  const label = `${s.source === "external" ? "External spool" : `Slot ${s.index + 1}`}: ${slotName(s)}${s.brand ? `, ${s.brand}` : ""}`;
  return `<span class="${cls}" style="${esc(slotStyle(s))}" title="${esc(label)}" role="img" aria-label="${esc(label)}"></span>`;
}

const PLATE_SVG = `<svg viewBox="0 0 48 48" aria-hidden="true"><path d="M8 34h32l-4 6H12z" fill="currentColor"/><rect x="18" y="14" width="12" height="16" rx="2" fill="none" stroke="currentColor" stroke-width="3"/><path d="M24 4v6" stroke="currentColor" stroke-width="3"/></svg>`;

function ringEl(st, color) {
  const job = st?.job || {};
  const pct = job.progress_pct;
  const r = 44, c = 2 * Math.PI * r;
  const off = pct == null ? c : c * (1 - Math.min(100, Math.max(0, pct)) / 100);
  const stroke = color || "var(--state)";
  const sub = st && ACTIVE.has(st.state) && job.remaining_s != null ? `${fmtDur(job.remaining_s)} left`
    : st && st.state === "finished" ? "Done" : "";
  return `<div class="ring" role="img" aria-label="${pct == null ? "No job progress" : `${Math.round(pct)} percent done`}">
    <svg viewBox="0 0 100 100" aria-hidden="true">
      <circle class="edge" cx="50" cy="50" r="${r}" fill="none" stroke-width="13"/>
      <circle class="track" cx="50" cy="50" r="${r}" fill="none" stroke-width="11"/>
      <circle class="arc" cx="50" cy="50" r="${r}" fill="none" stroke="${esc(stroke)}" stroke-width="11"
              stroke-dasharray="${c.toFixed(1)}" stroke-dashoffset="${off.toFixed(1)}" stroke-linecap="butt"/>
    </svg>
    <div class="ring-text"><b>${pct == null ? "" : Math.round(pct) + "%"}</b><small>${esc(sub)}</small></div>
  </div>`;
}

function thumbEl(p, big = false) {
  const url = p.status?.job?.thumbnail_url;
  const cls = big ? "thumb big-thumb" : "thumb";
  if (url) return `<div class="${cls}"><button type="button" class="thumb-open" data-thumb-open="${esc(p.id)}" aria-label="Show preview bigger" title="Show bigger"><img src="${esc(url)}" alt="Preview of ${esc(p.status.job.name || "the current job")}" loading="lazy"></button></div>`;
  const hasJob = p.status?.job?.name && ACTIVE.has(p.status?.state);
  return `<div class="${cls}">${hasJob ? `<span>Preview<br>not available yet</span>` : PLATE_SVG}</div>`;
}

// "Paused: <why>" - unless the printer's phrase already starts with the state word ("Paused by user")
function withState(state, reason) {
  const word = JOB_LABEL[state] || "";
  return reason.toLowerCase().startsWith(word.toLowerCase()) ? reason : `${word}: ${reason}`;
}
// pill tooltip: why it's paused/failed when the printer says, else the connection detail
function pillTitle(st, p = null) {
  const c = p ? cycleInfo(p) : null;
  const extra = c ? ` - ${c.text}` : "";
  if (st?.connection === "online" && st.reason && ["paused", "failed", "error"].includes(st.state)) return withState(st.state, st.reason) + extra;
  return (st?.connection_detail || (c && st ? JOB_LABEL[st.state] || "" : "")) + extra;
}
// The status pill. When the printer says why it's paused / failed, the pill is a button: tap it to read why
// (phones have no hover for the tooltip). Danny 2026-12-19.
function pillWhy(st, p) {
  return p?.power?.on !== false && st?.connection === "online" && st.reason && ["paused", "failed", "error"].includes(st.state);
}
function pillEl(st, p) {
  const text = pillText(st, false, p);
  if (!pillWhy(st, p)) return `<span class="pill" title="${esc(pillTitle(st, p))}">${esc(text)}</span>`;
  return `<button type="button" class="pill pill-why" data-why aria-label="${esc(text)} - why? ${esc(p.name)}" aria-haspopup="dialog" title="${esc(pillTitle(st, p))}">${esc(text)}<span class="why-i" aria-hidden="true"></span></button>`;
}
function openWhy(id) {
  const p = state.printers.find((x) => x.id === id);
  const st = p?.status;
  if (!pillWhy(st, p)) return;
  $("#whyTitle").textContent = `Why ${p.name} is ${(JOB_LABEL[st.state] || st.state).toLowerCase()}`;
  $("#whyText").textContent = st.reason.replace(/^(paused|failed|error)\s*:\s*/i, "");
  const job = st.job || {};
  $("#whyJob").textContent = job.name ? `${job.name}${job.progress_pct != null ? ` · ${Math.round(job.progress_pct)}%` : ""}` : "";
  $("#whyDlg").dataset.id = id;
  $("#whyDlg").showModal();
}
function pillText(st, withStage = false, p = null) {
  if (p?.power?.on === false) return "Powered off";
  if (p?.power?.starting) return "Starting up";
  if (!st) return "Connecting";
  if (st.connection !== "online") return CONN_LABEL[st.connection] || st.connection;
  const job = st.job || {};
  if (job.transferring && st.state === "preparing")
    return job.transfer_pct != null ? `Downloading ${Math.round(job.transfer_pct)}%` : "Receiving file";
  if (withStage && st.reason && ["paused", "failed", "error"].includes(st.state)) return withState(st.state, st.reason);
  const stage = withStage && job.sub_state && st.state !== "idle" ? job.sub_state : "";
  // the printer's stage text can already start with the state word ("Paused: filament runout"): don't say it twice
  if (stage && stage.toLowerCase().startsWith(JOB_LABEL[st.state].toLowerCase())) return stage;
  return JOB_LABEL[st.state] + (stage ? `: ${stage}` : "");
}

function tempsFor(st) {
  const temps = st?.temps?.length ? st.temps : [
    { key: "nozzle", label: "Nozzle" }, { key: "bed", label: "Bed" }, { key: "chamber", label: "Chamber" }];
  return temps.slice(0, 3);
}

// ---------------------------------------------------------------- in-place updates
// Rebuilding a card with innerHTML on every status message (Bambus send ~1/s) recreated the
// thumbnail <img> and the ring each time, which made the page blink. morph() walks the old and
// new DOM together and only touches nodes, attributes and text that actually changed.
function morph(target, html) {
  const tpl = document.createElement("template");
  tpl.innerHTML = html;
  morphChildren(target, tpl.content);
}
function morphChildren(oldParent, newParent) {
  const olds = [...oldParent.childNodes], news = [...newParent.childNodes];
  for (let i = 0; i < news.length; i++) {
    const o = olds[i], n = news[i];
    if (!o) { oldParent.appendChild(n.cloneNode(true)); continue; }
    morphNode(o, n);
  }
  for (let i = olds.length - 1; i >= news.length; i--) olds[i].remove();
}
function morphNode(o, n) {
  if (o.nodeType !== n.nodeType || o.nodeName !== n.nodeName) { o.replaceWith(n.cloneNode(true)); return; }
  if (o.nodeType === Node.TEXT_NODE || o.nodeType === Node.COMMENT_NODE) {
    if (o.nodeValue !== n.nodeValue) o.nodeValue = n.nodeValue;
    return;
  }
  if (o.nodeType !== Node.ELEMENT_NODE) return;
  for (const a of [...o.attributes]) if (!n.hasAttribute(a.name)) o.removeAttribute(a.name);
  for (const a of n.attributes) if (o.getAttribute(a.name) !== a.value) o.setAttribute(a.name, a.value);
  morphChildren(o, n);
}

// ---------------------------------------------------------------- card
function cardHTML(p, inOverlay = false) {
  const st = p.status;
  const job = st?.job || {};
  const act = activeSlot(st);
  const color = act && act.color_hex && st && ACTIVE.has(st.state) ? act.color_hex : null;
  const showJob = st && st.state !== "idle" && job.name;
  // Not reachable: the reason goes in the job-name slot (2 lines reserved), so the card keeps its size.
  const connMsg = p.power?.on === false ? "Powered off at the plug."
    : st && st.connection !== "online" && st.connection !== "connecting" ? (st.connection_detail || CONN_LABEL[st.connection] || "")
    // paused / failed: why, in the job-name slot (the job name moves to the tooltip)
    : st?.reason && ["paused", "failed", "error"].includes(st.state) ? withState(st.state, st.reason) : "";
  const units = st?.filament || [];
  const spools = units.map((u) => `<span class="spool-group" title="${esc(u.kind)}">${u.slots.map(spoolEl).join("")}</span>`).join("");

  return `
    <div class="card-head">
      <button type="button" class="grip" data-grip aria-label="Drag to reorder ${esc(p.name)}" title="Drag to reorder">
        <svg width="14" height="22" viewBox="0 0 14 22" aria-hidden="true" fill="currentColor"><circle cx="4" cy="5" r="1.6"/><circle cx="10" cy="5" r="1.6"/><circle cx="4" cy="11" r="1.6"/><circle cx="10" cy="11" r="1.6"/><circle cx="4" cy="17" r="1.6"/><circle cx="10" cy="17" r="1.6"/></svg>
      </button>
      <div class="card-name"><h3>${esc(p.name)}${updDot(p)}</h3><p>${modelLine(p)}</p></div>
      ${pillEl(st, p)}
    </div>
    <div class="media">${thumbEl(p)}${ringEl(st, color)}</div>
    <div class="card-body">
      ${connMsg ? `<p class="job-name conn-note" title="${esc(connMsg + (showJob ? ` (${job.name})` : ""))}">${esc(connMsg)}</p>`
        : `<p class="job-name ${showJob ? "" : "none"}">${showJob ? esc(job.name) : noJob(st)}</p>`}
      <dl class="facts">
        <div class="fact"><dt>Done at</dt><dd>${showJob && ACTIVE.has(st.state) ? esc(fmtEta(job.eta)) : ""}</dd></div>
        <div class="fact"><dt>Layer</dt><dd>${showJob && job.total_layers ? `${job.layer ?? 0}<span class="tgt">/${job.total_layers}</span>` : ""}</dd></div>
        <div class="fact"><dt>Elapsed</dt><dd>${showJob ? esc(fmtDur(job.elapsed_s)) : ""}</dd></div>
        ${tempsFor(st).map((t) => `<div class="fact"><dt>${esc(t.label)}</dt><dd>${fmtTemp(t)}</dd></div>`).join("")}
      </dl>
      <div class="spools${units.length > 4 ? " dense denser" : units.length > 2 ? " dense" : ""}">${spools}</div>
    </div>
    <div class="card-foot">
      <span class="seen">${slotHTML(p)}</span>
      <span class="foot-actions">
        ${inOverlay ? `<button type="button" class="btn" data-overlay-close>Close</button>` : ""}
        ${iconStack(p)}
        <button type="button" class="btn" data-details>Details</button>
      </span>
    </div>`;
}

const CAM_SVG = '<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M3 8a2 2 0 0 1 2-2h2l1.5-2h7L17 6h2a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><circle cx="12" cy="12.5" r="3.5"/></svg>';
const SCREEN_SVG = '<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="12" rx="2"/><path d="M8 20h8M12 16v4"/><path d="M10.5 8.5v4l1.2-1.1 1 2 .9-.4-1-2h1.6z" fill="currentColor" stroke-width="1"/></svg>';
const POWER_SVG = '<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M12 3v8"/><path d="M6.3 6.8a8 8 0 1 0 11.4 0"/></svg>';
function pwrBtn(p) {
  if (!p.power) return "";
  // green = plug on, red = plug off, yellow = plug not online / state unknown
  const s = p.power.online === false || p.power.on == null ? "unknown" : p.power.on ? "on" : "off";
  const tip = { on: "Plug is on", off: "Plug is off", unknown: p.power.online === false ? "Plug is not online" : "Plug state not known yet" }[s];
  return `<button type="button" class="icon-btn pwr-btn" data-power-open data-pstate="${s}" aria-label="Power for ${esc(p.name)}: ${tip}" title="${tip}">${POWER_SVG}</button>`;
}
// Always two slots (camera over power) so every card has the same size; a missing button leaves blank space.
// A U1 running the extended firmware's Remote Screen gets a third button beside them (a second column).
function iconStack(p) {
  const ph = `<span class="icon-ph" aria-hidden="true"></span>`;
  return `<span class="icon-stack">${camBtn(p) || ph}${pwrBtn(p) || ph}${screenBtn(p)}${window.panelBtn ? window.panelBtn(p) : ""}</span>`;
}
function screenBtn(p) {
  if (!p.status?.screen_url) return "";
  return `<button type="button" class="icon-btn screen-btn" data-screen aria-label="Remote Screen: ${esc(p.name)}" title="Remote Screen: the printer's touchscreen">${SCREEN_SVG}</button>`;
}
// Bambu reached through Bambu's cloud (away from the LAN): no built-in camera that way.
const viaCloud = (p) => p.status?.link === "cloud" && p.status?.connection === "online";
const updDot = (p) => p.status?.update_available ? ` <span class="upd-dot" title="Firmware update available: ${esc(p.status.update_available)} (apply it on the printer)" role="img" aria-label="Firmware update available"></span>` : "";
const modelLine = (p) => `${esc(p.model)}${viaCloud(p) ? ` <span class="via-cloud" title="Not on this network: status comes through the Bambu cloud. No camera this way.">via cloud</span>` : ""}`;
function camBtn(p) {
  if (viaCloud(p) && p.camera?.kind === "builtin") return "";
  return p.camera?.kind ? `<button type="button" class="icon-btn cam-btn" data-camera aria-label="Camera: ${esc(p.name)}" title="Camera">${CAM_SVG}</button>` : "";
}

// ---------------------------------------------------------------- control (pause / resume / stop)
// Shown in Details and under the camera. The server checks again and the printer has the last word.
const ctlNote = {};                                  // printer id -> {text, err} from the last button press
const DEV_MODE = "Bambu printers take commands only in Developer Mode (printer: Settings → Network → LAN Only Mode, then Developer Mode).";
function ctlBlocked(p) {
  const st = p.status;
  if (!st || st.connection !== "online") return "Not connected to the printer right now.";
  if (p.family === "bambu" && st.link === "cloud") return "Reached through the Bambu cloud right now: controls only work on the home network.";
  if (p.family === "bambu" && st.dev_mode === "off") return "The printer reports Developer Mode off. " + DEV_MODE;
  return p.control?.blocked || "";
}
function ctlHTML(p, where) {
  if (!p?.control?.supported) return "";
  const s = p.status?.state;
  const blocked = ctlBlocked(p);
  const dis = blocked ? " disabled" : "";
  const btns = [];
  if (s === "printing" || s === "preparing") btns.push(`<button type="button" class="btn" data-ctl="pause"${dis}>Pause</button>`);
  if (s === "paused") btns.push(`<button type="button" class="btn" data-ctl="resume"${dis}>Resume</button>`);
  if (ACTIVE.has(s)) btns.push(`<button type="button" class="btn danger" data-ctl="stop"${dis}>Stop</button>`);
  const n = ctlNote[p.id];
  // Why there are no controls (e.g. Developer Mode off) shows even when nothing is printing.
  const why = blocked || (where === "details" && !p.control?.panel ? p.control?.panel_blocked : "") || "";
  const note = n ? n.text : why;
  const more = p.control?.panel && where !== "panel" ? `<button type="button" class="btn" data-panel="${esc(p.id)}">More controls…</button>` : "";
  // Bambu: the panel needs Developer Mode reported on. Not reported yet (A1 / P1 often don't): offer a check.
  const check = where === "details" && p.family === "bambu" && !p.control?.panel && p.status?.connection === "online"
    && p.status?.link !== "cloud"
    ? `<button type="button" class="btn" data-devcheck="${esc(p.id)}" title="Sends the external spool's own settings back unchanged: only Developer Mode accepts it">Check Developer Mode</button>` : "";
  if (!btns.length && where === "cam") return `${more}${n ? `<span class="ctl-msg${n.err ? " err" : ""}">${esc(n.text)}</span>` : ""}`;
  return `<div class="ctl" data-ctl-for="${esc(p.id)}">
    ${btns.length ? `<span class="ctl-btns">${btns.join("")}</span>` : `${where === "details" ? "" : `<span class="muted">Pause, Resume and Stop show here while a print runs.</span>`}`}
    ${more}${check}
    ${note ? `<span class="ctl-msg${n?.err ? " err" : ""}" role="status">${esc(note)}</span>` : ""}
  </div>`;
}
/** The top of Details: what it's doing, and everything you can press. */
function controlsHTML(p) {
  const st = p.status || {}, job = st.job || {}, active = ACTIVE.has(st.state);
  const facts = [job.progress_pct != null && active ? `${Math.round(job.progress_pct)}%` : "", active && job.remaining_s != null ? `${fmtDur(job.remaining_s)} left` : "",
    active && job.eta ? `done at ${fmtEta(job.eta)}` : ""].filter(Boolean).join(" · ");
  const camera = p.camera?.kind && !(viaCloud(p) && p.camera.kind === "builtin");
  return `<div class="det-now">${thumbEl(p)}<div><b>${esc(pillText(st, true, p))}</b>
      ${st.state !== "idle" && job.name ? `<span class="det-job" title="${esc(job.name)}">${esc(job.name)}</span>` : ""}${facts ? `<span class="sub">${esc(facts)}</span>` : ""}</div></div>
    <div class="det-ctl">${ctlHTML(p, "details")}
      ${camera ? `<button class="btn" type="button" data-camera-open>Camera</button>` : ""}${st.screen_url ? `<button class="btn" type="button" data-screen-open>Remote Screen</button>` : ""}</div>
    <div class="det-power">${powerSwitchHTML(p)}</div>`;
}
function renderCtl(id) {
  const p = state.printers.find((x) => x.id === id);
  if ($("#camDlg").open && $("#camDlg").dataset.for === id) morph($("#camCtl"), ctlHTML(p, "cam"));
  const sec = $("#ctlSec");
  if (sec && state.detailsId === id) morph(sec, controlsHTML(p));
  if (window.panelCtl) window.panelCtl(id);
}
async function sendCtl(id, action) {
  const p = state.printers.find((x) => x.id === id);
  if (!p) return;
  for (const b of document.querySelectorAll(`[data-ctl-for="${CSS.escape(id)}"] [data-ctl]`)) b.disabled = true;
  ctlNote[id] = { text: `Sending ${action}…`, err: false };
  renderCtl(id);
  try {
    const r = await api("POST", `/api/printers/${id}/control`, { action });
    ctlNote[id] = { text: r.message, err: false };
  } catch (err) {
    ctlNote[id] = { text: err.message, err: true };
  }
  renderCtl(id);
  setTimeout(() => { if (ctlNote[id] && !ctlNote[id].err) { delete ctlNote[id]; renderCtl(id); } }, 15000);
}
function askStop(id) {
  const p = state.printers.find((x) => x.id === id);
  if (!p) return;
  const dlg = $("#stopDlg");
  dlg.dataset.for = id;
  $("#stopText").textContent = `Stop the print on ${p.name}${p.status?.job?.name ? ` (${p.status.job.name})` : ""}? It can't be resumed afterwards.`;
  dlg.showModal();
}
$("#stopYes").addEventListener("click", () => {
  const dlg = $("#stopDlg"), id = dlg.dataset.for;
  dlg.close();
  if (id) sendCtl(id, "stop");
});
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-ctl]");
  if (!b || b.disabled) return;
  const id = b.closest("[data-ctl-for]")?.dataset.ctlFor;
  if (!id) return;
  e.stopPropagation();
  if (b.dataset.ctl === "stop") askStop(id); else sendCtl(id, b.dataset.ctl);
});

function compactHTML(p) {
  const st = p.status;
  const act = activeSlot(st);
  const color = act && act.color_hex && st && ACTIVE.has(st.state) ? act.color_hex : null;
  return `
    <div class="card-head">
      <button type="button" class="grip" data-grip aria-label="Drag to reorder ${esc(p.name)}" title="Drag to reorder">
        <svg width="14" height="22" viewBox="0 0 14 22" aria-hidden="true" fill="currentColor"><circle cx="4" cy="5" r="1.6"/><circle cx="10" cy="5" r="1.6"/><circle cx="4" cy="11" r="1.6"/><circle cx="10" cy="11" r="1.6"/><circle cx="4" cy="17" r="1.6"/><circle cx="10" cy="17" r="1.6"/></svg>
      </button>
      <div class="card-name"><h3>${esc(p.name)}${updDot(p)}</h3><p>${modelLine(p)}</p></div>
      ${iconStack(p)}
    </div>
    ${pillEl(st, p)}
    ${ringEl(st, color)}
    <div class="card-foot">
      <span class="seen">${slotHTML(p)}</span>
      <span class="foot-actions">
        <button type="button" class="btn" data-size="expand" aria-label="Expand ${esc(p.name)}">Expand</button>
        <button type="button" class="btn" data-details>Details</button>
      </span>
    </div>`;
}

// ---------------------------------------------------------------- lanes view (new look): a short card, buttons down the end
const CTL_SVG = '<svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M4 7h10M18 7h2M4 17h4M12 17h8"/><circle cx="16" cy="7" r="2"/><circle cx="10" cy="17" r="2"/></svg>';
function laneHTML(p) {
  const st = p.status;
  const job = st?.job || {};
  const act = activeSlot(st);
  const live = st && ACTIVE.has(st.state);
  const color = act && act.color_hex && live ? act.color_hex : null;
  const showJob = st && st.state !== "idle" && job.name;
  const pct = showJob ? job.progress_pct : null;
  const time = seenText(p) || (live ? (job.remaining_s != null ? `${fmtDur(job.remaining_s)} left` : "")
    : st?.state === "finished" && showJob ? "Done" : pillText(st, false, p));
  const problem = p.power?.on === false ? "" : st?.reason && ["paused", "failed", "error"].includes(st.state) ? st.reason : "";
  const url = job.thumbnail_url;
  const thumb = url ? `<button type="button" class="thumb-open" data-thumb-open="${esc(p.id)}" aria-label="Show preview bigger" title="Show bigger"><img src="${esc(url)}" alt="" loading="lazy"></button>` : PLATE_SVG;
  return `
    <div class="ln-thumb">${thumb}</div>
    <div class="ln-main">
      <h3>${esc(p.name)}${updDot(p)}</h3>
      <p class="ln-job${showJob ? "" : " none"}">${showJob ? esc(job.name) : noJob(st)}</p>
      <div class="ln-num"><b class="num">${pct == null ? "–" : `${Math.round(pct)}%`}</b><small>${esc(time)}</small></div>
      <span class="bar" aria-hidden="true"><i style="width:${pct == null ? 0 : Math.min(100, Math.max(0, pct)).toFixed(1)}%;${color ? ` background:${esc(color)}` : ""}"></i></span>
      ${problem ? `<button type="button" class="ln-problem" data-details title="${esc(problem)}">${esc(problem)}</button>` : ""}
    </div>
    <div class="ln-btns">${camBtn(p)}${screenBtn(p)}${window.panelBtn ? window.panelBtn(p) : ""}<button type="button" class="icon-btn" data-details aria-label="Controls and details: ${esc(p.name)}" title="Controls and details">${CTL_SVG}</button>${pwrBtn(p)}</div>`;
}

// ---------------------------------------------------------------- list view (one row per printer)
const GRIP = `<button type="button" class="grip" data-grip aria-label="Drag to reorder" title="Drag to reorder">
        <svg width="14" height="22" viewBox="0 0 14 22" aria-hidden="true" fill="currentColor"><circle cx="4" cy="5" r="1.6"/><circle cx="10" cy="5" r="1.6"/><circle cx="4" cy="11" r="1.6"/><circle cx="10" cy="11" r="1.6"/><circle cx="4" cy="17" r="1.6"/><circle cx="10" cy="17" r="1.6"/></svg>
      </button>`;
// [column key, header label, sort it sets (none = not sortable)]
const LIST_COLS = [["grip", ""], ["thumb", ""], ["printer", "Printer", "name"], ["status", "Status", "status"],
  ["job", "Job", "job"], ["progress", "Progress", "progress"], ["time", "Time left / Done at", "left"],
  ["filament", "Filament"], ["location", "Location", "location"], ["actions", ""]];

function listHeadEl(grid) {
  let el = grid.querySelector(":scope > .lhead");
  if (!el) { el = document.createElement("div"); el.className = "lhead"; }
  morph(el, LIST_COLS.map(([k, label, sort]) => {
    if (!sort) return `<span class="lc lc-${k}">${esc(label)}</span>`;
    const on = state.sort === sort;
    const words = SORT_WORDS[sort];
    const tip = on ? `Sorted ${words[state.sortDir === "desc" ? 1 : 0]}. Click to reverse.` : `Sort by ${SORT_LABEL[sort]}`;
    return `<button type="button" class="lc lc-${k}" data-col-sort="${sort}" aria-pressed="${on}" title="${esc(tip)}">${esc(label)}<i class="arr" aria-hidden="true">${on ? (state.sortDir === "desc" ? "↓" : "↑") : ""}</i></button>`;
  }).join(""));
  return el;
}

function rowHTML(p) {
  const st = p.status;
  const job = st?.job || {};
  const act = activeSlot(st);
  const color = act && act.color_hex && st && ACTIVE.has(st.state) ? act.color_hex : null;
  const showJob = st && st.state !== "idle" && job.name;
  const live = st && ACTIVE.has(st.state);
  const pct = showJob ? job.progress_pct : null;
  const cyc = !seenText(p) && !live ? (cycleHTML(p) || (upText(p) ? `<span class="muted">${esc(upText(p))}</span>` : "")) : "";
  const time = seenText(p) || (live ? [job.remaining_s != null ? `${fmtDur(job.remaining_s)} left` : "", fmtEta(job.eta)].filter(Boolean).join(" · ")
    : st?.state === "finished" && showJob ? "Done" : "");
  const units = st?.filament || [];
  const spools = units.map((u) => `<span class="spool-group" title="${esc(u.kind)}">${u.slots.map(spoolEl).join("")}</span>`).join("");
  const url = job.thumbnail_url;
  const thumb = url ? `<button type="button" class="thumb-open" data-thumb-open="${esc(p.id)}" aria-label="Show preview bigger" title="Show bigger"><img src="${esc(url)}" alt="" loading="lazy"></button>` : PLATE_SVG;
  const ph = `<span class="icon-ph" aria-hidden="true"></span>`;
  return `
    <div class="lc lc-grip">${GRIP}</div>
    <div class="lc lc-thumb"><div class="thumb mini">${thumb}</div></div>
    <div class="lc lc-printer"><b>${esc(p.name)}${updDot(p)}</b><small>${modelLine(p)}</small></div>
    <div class="lc lc-status">${pillEl(st, p)}</div>
    <div class="lc lc-job${showJob ? "" : " none"}" title="${esc(showJob ? job.name : "")}">${showJob ? esc(job.name) : noJob(st)}</div>
    <div class="lc lc-progress">${pct == null ? "" : `<span class="bar" aria-hidden="true"><i style="width:${Math.min(100, Math.max(0, pct)).toFixed(1)}%;${color ? ` background:${esc(color)}` : ""}"></i></span><b>${Math.round(pct)}%</b>`}</div>
    <div class="lc lc-time">${cyc || esc(time)}</div>
    <div class="lc lc-filament"><div class="spools dense${units.length > 2 || units.reduce((n, u) => n + u.slots.length, 0) > 7 ? " denser" : ""}">${spools}</div></div>
    <div class="lc lc-location">${esc(locName(locOf(p)))}</div>
    <div class="lc lc-actions">${window.panelBtn ? window.panelBtn(p) : ""}${screenBtn(p)}${camBtn(p) || ph}${pwrBtn(p) || ph}<button type="button" class="btn" data-details>Details</button></div>`;
}

function renderCard(p, el) {
  el = el || document.createElement("article");
  const compact = state.view === "compact", row = state.view === "list", lane = state.view === "lanes";
  el.className = "card" + (compact ? " compact" : row ? " row" : lane ? " ln" : "");
  el.dataset.id = p.id;
  el.dataset.state = p.status?.state || "unknown";
  el.dataset.conn = p.status?.connection || "connecting";
  el.dataset.power = p.power?.on === false ? "off" : p.power?.starting ? "starting" : "";
  el.setAttribute("aria-label", p.name);
  const html = compact ? compactHTML(p) : row ? rowHTML(p) : lane ? laneHTML(p) : cardHTML(p);
  if (el.childNodes.length) morph(el, html); else el.innerHTML = html;
  return el;
}

function renderAll() {
  const grid = $("#grid");
  const ids = state.printers.map((p) => p.id);
  for (const el of [...grid.querySelectorAll(".card")]) if (!ids.includes(el.dataset.id)) el.remove();   // lanes: inside lane boxes
  for (const p of state.printers) {                  // applyOrder() puts everything (and section headers) in place
    const el = grid.querySelector(`.card[data-id="${CSS.escape(p.id)}"]`);
    const card = renderCard(p, el);
    if (!el) grid.appendChild(card);
  }
  $("#empty").hidden = state.printers.length > 0;
  applyOrder();
  renderSummary();
  if (state.overlayId) overlayCard();
  if (state.detailsId) renderDetails();
  if ($("#powerDlg").open) renderPowerDlg();
}

// Status filter: chips with counts; "All" or any combination (OR). Remembered in this browser.
const FILTERS = [
  ["printing", "Printing", "var(--printing)"], ["paused", "Paused", "var(--paused)"],
  ["finished", "Finished", "var(--done)"], ["failed", "Failed", "var(--fail)"],
  ["idle", "Idle", "var(--idle)"], ["offline", "Offline", "var(--idle)"]];

function category(p) {
  if (p.power?.on === false || p.power?.starting) return "offline";
  const st = p.status;
  if (!st || st.connection !== "online") return "offline";        // offline, connecting, busy, auth/driver error
  if (st.state === "paused") return "paused";
  if (ACTIVE.has(st.state)) return "printing";                     // printing, preparing
  if (st.state === "finished") return "finished";
  if (["failed", "error", "cancelled"].includes(st.state)) return "failed";
  return "idle";
}

// Groups: automatic (maker, model) + the user's tags. Within one kind any match counts; across kinds all must match.
function groupKeys(p) {
  return [`maker:${p.maker}`, `model:${p.model}`, ...(p.tags || []).map((t) => `tag:${t.toLowerCase()}`)];
}
function groupLabel(key) {
  const [kind, val] = [key.slice(0, key.indexOf(":")), key.slice(key.indexOf(":") + 1)];
  if (kind === "tag") {
    for (const p of state.printers) for (const t of p.tags || []) if (t.toLowerCase() === val) return t;
  }
  return val;
}
function groupMatch(p) {
  if (!state.groups.size) return true;
  const mine = new Set(groupKeys(p));
  const byKind = {};
  for (const k of state.groups) (byKind[k.split(":")[0]] ||= []).push(k);
  return Object.values(byKind).every((keys) => keys.some((k) => mine.has(k)));
}

function shown(p) {
  return (!state.filter.size || state.filter.has(category(p)) || (state.filter.has("cycle") && inCycle(p))) && groupMatch(p) && locMatch(p);
}

// ---------------------------------------------------------------- locations (filter + optional sections)
function locItems() { return state.layout.locations.items || []; }
function locOf(p) { return p.location || state.layout.locations.default; }
function locName(id) { return locItems().find((l) => l.id === id)?.name || ""; }
function locIndex(id) { const i = locItems().findIndex((l) => l.id === id); return i < 0 ? 999 : i; }
function locMatch(p) { return !state.locs.size || state.locs.has(locOf(p)); }
// ---------------------------------------------------------------- lanes (Group: None / Status / Maker / Model / Location)
const GROUP_BYS = [["none", "None"], ["status", "Status"], ["maker", "Maker"], ["model", "Model"], ["location", "Location"]];
// Lanes view (new look) always shows lanes: by status unless you picked another grouping.
const newLook = () => document.documentElement.dataset.look === "b";
const gb = () => ((state.view === "lanes" || (state.view === "list" && newLook())) && state.groupBy === "none" ? "status" : state.groupBy);
const grouped = () => gb() !== "none";
function laneOf(p) {
  switch (gb()) {
    case "status": return category(p);
    case "maker": return p.maker || "Other";
    case "model": return p.model || "Other";
    case "location": return locOf(p);
    default: return "";
  }
}
// lanes in display order: [{id, name, color?}]. Your order from the Group menu (per kind, per browser) comes
// first; lanes it doesn't name yet (a new maker, say) follow in their usual order.
function lanes() {
  const list = defaultLanes(), mine = state.laneOrder[gb()];
  if (!Array.isArray(mine) || !mine.length) return list;
  const at = new Map(mine.map((id, i) => [id, i]));
  return list.map((l, i) => [l, at.has(l.id) ? at.get(l.id) : mine.length + i]).sort((a, b) => a[1] - b[1]).map((x) => x[0]);
}
function defaultLanes() {
  const byName = (a, b) => a.localeCompare(b, undefined, { numeric: true });
  switch (gb()) {
    case "status": return Object.keys(STATUS_RANK).sort((a, b) => STATUS_RANK[a] - STATUS_RANK[b])
      .map((k) => { const f = FILTERS.find((x) => x[0] === k); return { id: k, name: f[1], color: f[2] }; });
    case "maker": case "model": return [...new Set(state.printers.map(laneOf))].sort(byName).map((v) => ({ id: v, name: v }));
    case "location": return locItems().map((l) => ({ id: l.id, name: l.name }));
    default: return [];
  }
}
const laneKey = (id) => `${gb()}:${id}`;           // collapsed lanes are remembered per kind of grouping
function folded(p) { return grouped() && state.collapsed.has(laneKey(laneOf(p))); }
// [[lane or null, printers]]: one unnamed section when not grouped; else one per lane that has printers
function sections(list) {
  if (!grouped()) return [[null, list]];
  return lanes().map((l) => [l, list.filter((p) => laneOf(p) === l.id)]).filter(([, ps]) => ps.length);
}
function laneHeadEl(box, l) {
  const key = laneKey(l.id);
  let el = box.querySelector(`:scope > [data-lane-head="${CSS.escape(key)}"]`);
  if (!el) { el = document.createElement("div"); el.className = "loc-head"; el.dataset.laneHead = key; }
  const open = !state.collapsed.has(key);
  morph(el, `<button type="button" class="loc-toggle" data-lane-toggle aria-expanded="${open}" title="${open ? "Hide" : "Show"} these printers"><i class="chev" aria-hidden="true"></i>${l.color ? `<i class="lane-dot" style="background:${l.color}" aria-hidden="true"></i>` : ""}<span class="loc-name">${esc(l.name)}</span><span class="n"></span></button>`);
  return el;
}
function updateHeads(box) {                       // count of printers the filters let through; hide empty lanes
  for (const h of box.querySelectorAll(":scope > .loc-head, :scope > .lane-box > .loc-head")) {
    const n = state.printers.filter((p) => laneKey(laneOf(p)) === h.dataset.laneHead && shown(p) && (box.id !== "wallGrid" || p.camera?.kind)).length;
    h.querySelector(".n").textContent = String(n);
    if (h.hidden !== !n) h.hidden = !n;
    const lb = h.parentElement.classList.contains("lane-box") ? h.parentElement : null;
    if (lb && lb.hidden !== !n) lb.hidden = !n;
  }
}
const samePeers = (p) => (grouped() ? state.printers.filter((x) => laneOf(x) === laneOf(p)) : state.printers);
function placeNodes(box, nodes) {
  for (const el of [...box.children]) if (!nodes.includes(el)) el.remove();
  nodes.forEach((n, i) => { if (box.children[i] !== n) box.insertBefore(n, box.children[i] || null); });
}

// Sort: My order (drag), Time left (soonest first), Name, Status.
const STATUS_RANK = { printing: 0, paused: 1, failed: 2, finished: 3, idle: 4, offline: 5 };
function sortedPrinters() {
  const list = [...state.printers];
  const left = (p) => {
    const c = category(p), r = p.status?.job?.remaining_s;
    return c === "printing" ? (r ?? 9e9) : c === "paused" ? 1e10 : 2e10 + STATUS_RANK[c];
  };
  const dir = state.sortDir === "desc" ? -1 : 1;
  const byName = (a, b) => a.name.localeCompare(b.name, undefined, { numeric: true });
  if (state.sort === "left") {
    // printing printers by time left (dir flips that), then paused, then everything else - those stay at the end
    const group = (p) => { const c = category(p); return c === "printing" ? 0 : c === "paused" ? 1 : 2; };
    list.sort((a, b) => group(a) - group(b)
      || (group(a) === 0 ? dir * ((a.status?.job?.remaining_s ?? 9e9) - (b.status?.job?.remaining_s ?? 9e9)) : 0)
      || (group(a) === 2 ? STATUS_RANK[category(a)] - STATUS_RANK[category(b)] : 0) || byName(a, b));
  } else if (state.sort === "name") list.sort((a, b) => dir * byName(a, b));
  else if (state.sort === "job") {
    const jn = (p) => (p.status && p.status.state !== "idle" && p.status.job?.name) || "";
    list.sort((a, b) => (!jn(a)) - (!jn(b)) || dir * jn(a).localeCompare(jn(b), undefined, { numeric: true }) || byName(a, b));
  } else if (state.sort === "progress") {
    const pr = (p) => (p.status && p.status.state !== "idle" && p.status.job?.name ? p.status.job.progress_pct : null);
    list.sort((a, b) => (pr(a) == null) - (pr(b) == null) || dir * ((pr(a) ?? 0) - (pr(b) ?? 0)) || byName(a, b));
  } else if (state.sort === "location") list.sort((a, b) => dir * (locIndex(locOf(a)) - locIndex(locOf(b))) || byName(a, b));
  else if (state.sort === "status") list.sort((a, b) => dir * (STATUS_RANK[category(a)] - STATUS_RANK[category(b)]) || byName(a, b));
  if (grouped()) {                               // lanes keep the sort inside them (stable sort)
    const order = new Map(list.map((p, i) => [p.id, i]));
    const at = new Map(lanes().map((l, i) => [l.id, i]));
    list.sort((a, b) => (at.get(laneOf(a)) ?? 999) - (at.get(laneOf(b)) ?? 999) || order.get(a.id) - order.get(b.id));
  }
  return list;
}
const SORT_WORDS = { left: ["least time left first", "most time left first"], name: ["A to Z", "Z to A"],
  status: ["printing first", "printing last"], job: ["A to Z", "Z to A"], progress: ["least done first", "most done first"],
  location: ["in your location order", "in reverse location order"] };
const SORT_LABEL = { manual: "my order", left: "time left", name: "name", status: "status", job: "job", progress: "progress",
  location: "location" };
const SORTS = Object.keys(SORT_LABEL);
// Click a sort: ascending. Click the same one again: reversed. Switching to another sort starts ascending again.
function setSort(s) {
  if (s === state.sort) { if (s === "manual") return; state.sortDir = state.sortDir === "asc" ? "desc" : "asc"; }
  else { state.sort = s; state.sortDir = "asc"; }
  saveFilter(); renderSortSeg(); applyOrder(); if (state.detailsId) renderDetails();
}
function renderSortSeg() {
  for (const b of document.querySelectorAll("#sortSeg [data-sort]")) {
    const s = b.dataset.sort, on = s === state.sort;
    b.setAttribute("aria-pressed", String(on));
    const arr = b.querySelector(".arr");
    if (arr) arr.textContent = on ? (state.sortDir === "desc" ? "↓" : "↑") : "";
    const words = SORT_WORDS[s];
    b.title = words ? (on ? `Sorted ${words[state.sortDir === "desc" ? 1 : 0]}. Click to reverse.` : `Sort by ${SORT_LABEL[s]}`) : "Your own order (drag cards to change it)";
  }
}
function applyOrder() {
  const grid = $("#grid");
  const nodes = state.view === "list" && state.printers.length ? [listHeadEl(grid)] : [];
  const cardEl = (p) => grid.querySelector(`.card[data-id="${CSS.escape(p.id)}"]`);
  for (const [l, ps] of sections(sortedPrinters())) {
    if (state.view === "lanes" && l) {            // a box per lane: its head, then its cards side by side
      const key = laneKey(l.id);
      let box = grid.querySelector(`:scope > [data-lane-box="${CSS.escape(key)}"]`);
      if (!box) { box = document.createElement("section"); box.className = "lane-box"; box.dataset.laneBox = key; box.innerHTML = '<div class="lane-cards"></div>'; }
      box.style.setProperty("--lane", l.color || "var(--line)");
      const head = laneHeadEl(box, l);
      if (box.firstElementChild !== head) box.insertBefore(head, box.firstElementChild);
      placeNodes(box.querySelector(".lane-cards"), ps.map(cardEl).filter(Boolean));
      nodes.push(box);
      continue;
    }
    if (l) nodes.push(laneHeadEl(grid, l));
    for (const p of ps) { const el = cardEl(p); if (el) nodes.push(el); }
  }
  placeNodes(grid, nodes);
  updateHeads(grid);
  document.body.dataset.sort = state.sort;
  document.body.dataset.groupBy = gb();
  if (wall && wall.on) renderWall();
}

function loadFilter() {
  try { state.filter = new Set(JSON.parse(localStorage.getItem("filter") || "[]").filter((k) => k === "cycle" || FILTERS.some((f) => f[0] === k))); }
  catch (_) { state.filter = new Set(); }
  try { state.groups = new Set(JSON.parse(localStorage.getItem("groups") || "[]")); } catch (_) { state.groups = new Set(); }
  try { state.sort = SORTS.includes(localStorage.getItem("sort")) ? localStorage.getItem("sort") : "manual"; }
  catch (_) { state.sort = "manual"; }
  try { state.sortDir = localStorage.getItem("sortDir") === "desc" ? "desc" : "asc"; } catch (_) { state.sortDir = "asc"; }
  try { state.locs = new Set(JSON.parse(localStorage.getItem("locs") || "[]")); } catch (_) { state.locs = new Set(); }
  try {
    const g = localStorage.getItem("groupBy");
    state.groupBy = GROUP_BYS.some((x) => x[0] === g) ? g : localStorage.getItem("groupLoc") === "1" ? "location" : "none";
  } catch (_) { state.groupBy = "none"; }
  try {
    const lanesSaved = localStorage.getItem("collapsedLanes");
    state.collapsed = new Set(lanesSaved != null ? JSON.parse(lanesSaved)
      : JSON.parse(localStorage.getItem("collapsedLocs") || "[]").map((id) => `location:${id}`));   // from before lanes
  } catch (_) { state.collapsed = new Set(); }
  try {
    const o = JSON.parse(localStorage.getItem("laneOrder") || "{}");
    state.laneOrder = o && typeof o === "object" && !Array.isArray(o) ? o : {};
  } catch (_) { state.laneOrder = {}; }
}
function saveFilter() {
  try {
    localStorage.setItem("filter", JSON.stringify([...state.filter]));
    localStorage.setItem("groups", JSON.stringify([...state.groups]));
    localStorage.setItem("laneOrder", JSON.stringify(state.laneOrder));
    localStorage.setItem("sort", state.sort);
    localStorage.setItem("sortDir", state.sortDir);
    localStorage.setItem("locs", JSON.stringify([...state.locs]));
    localStorage.setItem("collapsedLanes", JSON.stringify([...state.collapsed]));
    localStorage.setItem("groupBy", state.groupBy);
  } catch (_) { /* ignore */ }
}

function renderSummary() {                                          // card visibility + Filters / Group buttons
  if (!state.printers.some((p) => p.autocycle?.enabled)) state.filter.delete("cycle");
  let visible = 0;
  for (const p of state.printers) {
    const el = $(`#grid [data-id="${CSS.escape(p.id)}"]`);
    const show = shown(p);
    const hide = !show || folded(p);
    if (el && el.hidden !== hide) el.hidden = hide;
    if (show) visible++;
  }
  updateHeads($("#grid"));
  const none = $("#noMatch");
  none.hidden = !(state.printers.length && !visible);
  renderFilters();
  renderGroupBtn();
  renderBarSum();
  if (wall && wall.on) renderWall();
}

// ---------------------------------------------------------------- Filters: status, location, maker, model, tags
// Within one section any pick matches; across sections all must match. Remembered in this browser.
const STATUS_LABEL = Object.fromEntries([...FILTERS.map((f) => [f[0], f[1]]), ["cycle", "Power cycle"]]);
const STATUS_COLOR = Object.fromEntries([...FILTERS.map((f) => [f[0], f[2]]), ["cycle", "var(--paused)"]]);
function activeFilters() {               // [[key, label, color?]] for the chips
  return [...[...state.filter].map((k) => [`status:${k}`, STATUS_LABEL[k], STATUS_COLOR[k]]),
    ...[...state.locs].map((k) => [`loc:${k}`, locName(k)]),
    ...[...state.groups].map((k) => [`grp:${k}`, groupLabel(k)])];
}
function renderFilters() {
  // drop picks that no longer exist (tag deleted, printer removed, location deleted)
  const all = new Set(state.printers.flatMap(groupKeys));
  for (const k of [...state.groups]) if (!all.has(k)) state.groups.delete(k);
  const ids = new Set(locItems().map((l) => l.id));
  for (const k of [...state.locs]) if (!ids.has(k)) state.locs.delete(k);
  const act = activeFilters();
  const chips = act.map(([k, label, color]) =>
    `<button type="button" class="chip" aria-pressed="true" data-unfilter="${esc(k)}" title="Remove this filter">${color ? `<i style="background:${color}"></i>` : ""}${esc(label)} <span class="n">✕</span></button>`).join("")
    + (act.length > 1 ? `<button type="button" class="link-btn chip-clear" data-filters-clear>Clear all</button>` : "");
  const fc = $("#filterChips");
  if (fc.childNodes.length) morph(fc, chips); else fc.innerHTML = chips;
  $("#filtersBtn").textContent = act.length ? `Filters (${act.length})` : "Filters";
  $("#foldDot").hidden = !act.length;          // small windows: Filters is folded away, so its button shows a dot
  $("#foldBtn").setAttribute("aria-label", act.length ? `Filter and view (${act.length} filter${act.length === 1 ? "" : "s"} on)` : "Filter and view");
  renderStatusChips();
  if (!$("#filtersPop").hidden) renderFiltersPop();
}
// Small windows: how many are printing, paused, finished… in one line that scrolls. Tap one to see just those, again for all.
function renderStatusChips() {
  const near = state.printers.filter((p) => groupMatch(p) && locMatch(p));
  const chip = (attr, on, label, n, color = "") => `<button type="button" class="chip" ${attr} aria-pressed="${on}">${color ? `<i style="background:${color}"></i>` : ""}${esc(label)}${n == null ? ` <span class="n" aria-hidden="true">✕</span>` : ` <span class="n">${n}</span>`}</button>`;
  const html = (wall.on ? chip(`data-chip-wall title="Leave the camera wall"`, true, "Cameras") : "")
    + chip(`data-chip=""`, !state.filter.size, "All", near.length)
    + FILTERS.map(([k, label, color]) => [k, label, color, near.filter((p) => category(p) === k).length]).filter(([k, , , n]) => n || state.filter.has(k))
      .map(([k, label, color, n]) => chip(`data-chip="${k}"`, state.filter.has(k), label, n, color)).join("")
    + activeFilters().filter(([k]) => k === "status:cycle" || !k.startsWith("status:")).map(([k, label]) => chip(`data-unfilter="${esc(k)}" title="Remove this filter"`, true, label)).join("");
  const box = $("#statusChips");
  if (box.childNodes.length) morph(box, html); else box.innerHTML = html;
}
function unfilter(k) {
  const kind = k.slice(0, k.indexOf(":")), val = k.slice(k.indexOf(":") + 1);
  ({ status: state.filter, loc: state.locs, grp: state.groups })[kind]?.delete(val);
  saveFilter(); renderSummary();
}
function renderFiltersPop() {
  const n = (f) => state.printers.filter(f).length;
  const box = (attr, key, on, label, count, color) => `<label class="check"><input type="checkbox" ${attr}="${esc(key)}" ${on ? "checked" : ""}>
      <span>${color ? `<i class="lane-dot" style="background:${color}"></i>` : ""}${esc(label)}</span><span class="n">${count}</span></label>`;
  const sec = (title, items, empty = "") => `<div class="pop-sec"><h4>${title}</h4>${items || `<p class="muted pop-empty">${empty}</p>`}</div>`;
  const statuses = [...FILTERS.map((f) => f[0]), ...(state.printers.some((p) => p.autocycle?.enabled) ? ["cycle"] : [])];
  const status = statuses.map((k) => box("data-fstatus", k, state.filter.has(k), STATUS_LABEL[k],
    n((p) => (k === "cycle" ? inCycle(p) : category(p) === k)), STATUS_COLOR[k])).join("");
  const counts = {};
  for (const p of state.printers) for (const k of new Set(groupKeys(p))) counts[k] = (counts[k] || 0) + 1;
  const grp = (kind) => Object.keys(counts).filter((k) => k.startsWith(kind + ":"))
    .sort((a, b) => groupLabel(a).localeCompare(groupLabel(b), undefined, { numeric: true }))
    .map((k) => box("data-group", k, state.groups.has(k), groupLabel(k), counts[k])).join("");
  const locs = locItems().length > 1
    ? sec("Location", locItems().map((l) => box("data-loc", l.id, state.locs.has(l.id), l.name, n((p) => locOf(p) === l.id))).join("")) : "";
  const html = sec("Status", status) + locs + sec("Maker", grp("maker")) + sec("Model", grp("model"))
    + sec("Tags", grp("tag"), "No tags yet. Add them in a printer's Details.")
    + `<div class="pop-foot">${activeFilters().length ? `<button type="button" class="link-btn" data-filters-clear>Clear all</button>` : ""}
       <button type="button" class="link-btn" data-manage-locs>Manage locations…</button></div>`;
  const pop = $("#filtersPop");
  if (pop.childNodes.length) morph(pop, html); else pop.innerHTML = html;
  syncChecks(pop);
}
// morph() copies attributes, but a checkbox's ticked state is a property: set it from the markup
function syncChecks(box) { for (const i of box.querySelectorAll("input[type=checkbox], input[type=radio]")) i.checked = i.hasAttribute("checked"); }
function clearFilters() { state.filter.clear(); state.groups.clear(); state.locs.clear(); saveFilter(); renderSummary(); }
function setFiltersPop(open) {
  if (open) setGroupPop(false);
  $("#filtersPop").hidden = !open;
  $("#filtersBtn").setAttribute("aria-expanded", String(open));
  if (open) renderFiltersPop();
}
function setupFilters() {
  $("#filtersBtn").addEventListener("click", () => setFiltersPop($("#filtersPop").hidden));
  $("#filtersPop").addEventListener("change", (e) => {
    const t = e.target;
    if (t.dataset.fstatus) {
      if (t.checked) state.filter.add(t.dataset.fstatus); else state.filter.delete(t.dataset.fstatus);
      if (FILTERS.every((f) => state.filter.has(f[0]))) for (const f of FILTERS) state.filter.delete(f[0]);   // every status = any
    } else if (t.dataset.loc) {
      if (t.checked) state.locs.add(t.dataset.loc); else state.locs.delete(t.dataset.loc);
      if (state.locs.size === locItems().length) state.locs.clear();                                       // every location = any
    } else if (t.dataset.group) {
      if (t.checked) state.groups.add(t.dataset.group); else state.groups.delete(t.dataset.group);
    } else return;
    saveFilter(); renderSummary();
  });
  $("#filtersPop").addEventListener("click", (e) => {
    if (e.target.closest("[data-filters-clear]")) clearFilters();
    if (e.target.closest("[data-manage-locs]")) { setFiltersPop(false); openLayoutDlg(); }
  });
  $("#filtersPop").addEventListener("keydown", (e) => { if (e.key === "Escape") { setFiltersPop(false); $("#filtersBtn").focus(); } });
  $("#filterChips").addEventListener("click", (e) => {
    if (e.target.closest("[data-filters-clear]")) { clearFilters(); return; }
    const b = e.target.closest("[data-unfilter]");
    if (!b) return;
    unfilter(b.dataset.unfilter);
  });
  $("#statusChips").addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    if (b.dataset.unfilter) { unfilter(b.dataset.unfilter); return; }
    if ("chipWall" in b.dataset) { setWall(false); return; }
    const k = b.dataset.chip, only = state.filter.size === 1 && state.filter.has(k);
    state.filter.clear();
    if (k && !only) state.filter.add(k);
    saveFilter(); renderSummary();
  });
  // Small windows: everything else about the page is behind one button. The filters are open when it opens.
  pfMore($("#foldBtn"), [$(".size-seg"), $(".ln-size"), $("#wallBtn"), $(".sort"), $("#groupBtn").parentNode, $("#filtersBtn").parentNode, $("#historyBtn")],
    { title: "Filter and view", media: "(max-width: 899px)", opened: () => setFiltersPop(true) });
  $("#noMatch").addEventListener("click", (e) => { if (e.target.closest("[data-filter-all]")) clearFilters(); });
  document.addEventListener("click", (e) => {
    if (!e.target.closest("#filtersPop, #filtersBtn")) setFiltersPop(false);
    if (!e.target.closest("#groupPop, #groupBtn")) setGroupPop(false);
  });
  // Click a sort: ascending. Click the same one again: reversed. Switching to another sort starts ascending again.
  $("#sortSeg").addEventListener("click", (e) => { const b = e.target.closest("[data-sort]"); if (b) setSort(b.dataset.sort); });
  $("#grid").addEventListener("click", (e) => { const b = e.target.closest("[data-col-sort]"); if (b) setSort(b.dataset.colSort); });
  renderSortSeg();
  document.body.dataset.sort = state.sort;
}

// ---------------------------------------------------------------- fold the toolbar (remembered in this browser)
function setBar(min) {
  document.body.dataset.bar = min ? "min" : "";
  const b = $("#barToggle");
  b.setAttribute("aria-expanded", String(!min));
  const side = matchMedia("(min-width: 900px)").matches;     // desktop: the toolbar is the sidebar
  b.title = side ? (min ? "Expand the sidebar" : "Collapse the sidebar") : (min ? "Show the toolbar" : "Hide the toolbar");
  b.setAttribute("aria-label", b.title);
  if (!matchMedia("(min-width: 900px)").matches) try { localStorage.setItem("bar", min ? "min" : ""); } catch { /* ignore */ }
  renderBarSum();
}
function renderBarSum() {          // folded: say what's still in effect, so a filtered screen isn't a surprise
  const n = activeFilters().length;
  const g = GROUP_BYS.find((x) => x[0] === gb());
  $("#barSum").textContent = [n ? `Filters (${n})` : "", grouped() ? `Group: ${g[1]}` : ""].filter(Boolean).join(" · ");
}
let sideCtl = null;
function setupBar() {
  // phone / narrow: the toolbar folds with its button (remembered). Desktop: the sidebar folds by itself unless locked (sideAuto).
  const narrowMin = () => document.documentElement.dataset.look !== "b" && (() => { try { return localStorage.getItem("bar") === "min"; } catch { return false; } })();   // new look: two lines, nothing to fold
  $("#barToggle").addEventListener("click", () => setBar(document.body.dataset.bar !== "min"));
  $("#barSum").addEventListener("click", () => setBar(false));
  // new look: no sidebar on wide screens, a top bar instead (never folds)
  const newTop = () => document.documentElement.dataset.look === "b" && matchMedia("(min-width: 900px)").matches;
  sideCtl = sideAuto({ side: $(".top"), lock: $("#sideLock"), key: "sideLock", attr: "bar", active: () => !newTop(),
    whenOff: () => setBar(newTop() ? false : narrowMin()) });
}
// ---------------------------------------------------------------- sidebar: folds to the rail when not in use; hovering opens it
// over the page; the lock keeps it open (remembered in this browser). Desktop (≥900px) only.
function sideAuto({ side, lock, key, attr, active = () => true, whenOff = () => { document.body.dataset[attr] = ""; } }) {
  const b = document.body, wide = matchMedia("(min-width: 900px)");
  let locked = false; try { locked = localStorage.getItem(key) === "1"; } catch (_) { /* private mode */ }
  let peek = false, timer = 0;
  const on = () => wide.matches && active();
  const render = () => {
    b.dataset.peek = on() && peek && !locked ? "1" : "";
    if (!on()) whenOff(); else b.dataset[attr] = locked || peek ? "" : "min";
    const t = locked ? "Unlock: fold the sidebar away when not in use" : "Lock the sidebar open";
    lock.setAttribute("aria-pressed", String(locked)); lock.title = t; lock.setAttribute("aria-label", t);
  };
  // stay open while something in the sidebar is in use: pointer over it, typing in it, a menu of it open, a dialog open
  const busy = () => {
    const a = document.activeElement;
    return side.matches(":hover") || (a && side.contains(a) && a.matches("input, select, textarea")) ||
      !!side.querySelector('[aria-expanded="true"]:not(.bar-toggle)') || !!document.querySelector("dialog[open]");
  };
  const fold = (soon = 300) => {
    clearTimeout(timer);
    timer = setTimeout(() => { if (!peek) return; if (busy()) return fold(400); peek = false; render(); }, soon);
  };
  const open = () => { clearTimeout(timer); if (!peek && on() && !locked) { peek = true; render(); } };
  side.addEventListener("pointerenter", (e) => { if (e.pointerType === "mouse") open(); });
  side.addEventListener("pointerleave", (e) => { if (e.pointerType === "mouse" && peek) fold(); });
  side.addEventListener("pointerdown", (e) => { if (e.pointerType !== "mouse") open(); });       // touch: tap the rail
  document.addEventListener("pointerdown", (e) => { if (peek && e.pointerType !== "mouse" && !side.contains(e.target)) fold(0); });
  side.addEventListener("focusin", open);                                                          // keyboard
  side.addEventListener("focusout", () => { if (peek) fold(); });
  lock.addEventListener("click", () => {
    locked = !locked; peek = !locked;            // unlocking with the pointer on it: stays open until the pointer leaves
    try { localStorage.setItem(key, locked ? "1" : ""); } catch (_) { /* private mode */ }
    render();
  });
  wide.addEventListener("change", render);
  render();
  return { render };
}


// what the search over everything (find.js) knows about the printers, and how it opens one
window.pfPrinters = () => state.printers.map((p) => ({ id: p.id, name: p.name, model: p.model || "", maker: p.maker || "",
  location: locItems().find((l) => l.id === locOf(p))?.name || "", state: p.status?.state || "", job: p.status?.job?.name || "" }));
window.pfOpenPrinter = (id) => openDetails(id);

// ---------------------------------------------------------------- Group: one lane per status / maker / model / location
function renderGroupBtn() {
  const g = GROUP_BYS.find((x) => x[0] === gb());
  $("#groupBtn").textContent = grouped() ? `Group: ${g[1]}` : "Group";
  if (!$("#groupPop").hidden) renderGroupPop();
}
function renderGroupPop() {
  let html = `<div class="pop-sec" role="radiogroup" aria-label="Group printers by">` + GROUP_BYS.map(([k, label]) =>
    `<label class="check radio"><input type="radio" name="groupBy" value="${k}" ${state.groupBy === k ? "checked" : ""}><span>${label}</span></label>`).join("")
    + `</div>`;
  if (grouped()) {
    const ls = lanes(), last = ls.length - 1;
    const custom = Array.isArray(state.laneOrder[state.groupBy]) && state.laneOrder[state.groupBy].length;
    html += `<div class="pop-sec lane-order"><h4>Order</h4>` + ls.map((l, i) =>
      `<div class="lane-row" data-lane="${esc(l.id)}">${l.color ? `<i class="lane-dot" style="background:${l.color}" aria-hidden="true"></i>` : ""}<span>${esc(l.name)}</span>
        <button type="button" class="icon-btn mini" data-lane-move="-1" aria-label="Move ${esc(l.name)} up"${i === 0 ? " disabled" : ""}>▲</button>
        <button type="button" class="icon-btn mini" data-lane-move="1" aria-label="Move ${esc(l.name)} down"${i === last ? " disabled" : ""}>▼</button></div>`).join("")
      + (custom ? `<div class="pop-foot"><button type="button" class="link-btn" data-lane-reset>Reset order</button></div>` : "")
      + `</div>`;
  }
  const pop = $("#groupPop");
  if (pop.childNodes.length) morph(pop, html); else pop.innerHTML = html;
  syncChecks(pop);
}
function setGroupPop(open) {
  if (open) setFiltersPop(false);
  $("#groupPop").hidden = !open;
  $("#groupBtn").setAttribute("aria-expanded", String(open));
  if (open) renderGroupPop();
}
function regroup() { saveFilter(); applyOrder(); renderSummary(); if (state.detailsId) renderDetails(); }
function setupGroup() {
  $("#groupBtn").addEventListener("click", () => setGroupPop($("#groupPop").hidden));
  $("#groupPop").addEventListener("change", (e) => {
    if (e.target.name !== "groupBy") return;
    state.groupBy = e.target.value;
    regroup();
  });
  $("#groupPop").addEventListener("keydown", (e) => { if (e.key === "Escape") { setGroupPop(false); $("#groupBtn").focus(); } });
  $("#groupPop").addEventListener("click", (e) => {
    if (e.target.closest("[data-lane-reset]")) {
      delete state.laneOrder[state.groupBy];
      regroup(); renderGroupPop(); return;
    }
    const b = e.target.closest("[data-lane-move]");
    if (!b) return;
    const id = b.closest("[data-lane]").dataset.lane, dir = Number(b.dataset.laneMove);
    const ids = lanes().map((l) => l.id), i = ids.indexOf(id), j = i + dir;
    if (i < 0 || j < 0 || j >= ids.length) return;
    [ids[i], ids[j]] = [ids[j], ids[i]];
    state.laneOrder[state.groupBy] = ids;
    regroup(); renderGroupPop();
    const again = $(`#groupPop [data-lane="${CSS.escape(id)}"] [data-lane-move="${dir}"]`);   // keep moving with Enter
    (again && !again.disabled ? again : $(`#groupPop [data-lane="${CSS.escape(id)}"] [data-lane-move="${-dir}"]`))?.focus();
  });
  for (const box of [$("#grid"), $("#wallGrid")]) box.addEventListener("click", (e) => {      // fold a lane
    const t = e.target.closest("[data-lane-toggle]");
    if (!t) return;
    const key = t.closest(".loc-head").dataset.laneHead;
    if (state.collapsed.has(key)) state.collapsed.delete(key); else state.collapsed.add(key);
    regroup();
  });
}

// Dashboard name banner (Settings) + browser tab title
function applyLayout() {
  const d = state.layout.dashboard;
  $("#dashName").textContent = d.name;
  $("#dashName").hidden = !d.banner;
  document.title = d.name;
}

// ---------------------------------------------------------------- Settings: dashboard name + locations
const lay = { draft: [], def: null, armed: null, n: 0 };
function openLayoutDlg() {
  const L = state.layout.locations;
  lay.draft = locItems().map((l) => ({ id: l.id, key: l.id, name: l.name }));
  lay.def = L.default; lay.armed = null;
  $("#layName").value = state.layout.dashboard.name;
  $("#layBanner").checked = state.layout.dashboard.banner;
  $("#layError").textContent = "";
  renderLayoutDlg();
  $("#layoutDlg").showModal();
}
function renderLayoutDlg() {
  const counts = {};
  for (const p of state.printers) counts[locOf(p)] = (counts[locOf(p)] || 0) + 1;
  const defName = lay.draft.find((x) => x.key === lay.def)?.name || "the default";
  const n = lay.draft.length;
  $("#layLocs").innerHTML = lay.draft.map((x, i) => {
    const c = x.id ? counts[x.id] || 0 : 0;
    const armed = lay.armed === x.key;
    const isDef = lay.def === x.key;
    return `<li data-key="${esc(x.key)}" draggable="false">
      <button type="button" class="grip" data-loc-grip aria-label="Drag to reorder ${esc(x.name)}" title="Drag to reorder">${GRIP.match(/<svg[\s\S]*<\/svg>/)[0]}</button>
      <input value="${esc(x.name)}" maxlength="40" aria-label="Location name" placeholder="e.g. Garage">
      <label class="def" title="New printers go here"><input type="radio" name="layDef" ${isDef ? "checked" : ""}> Default</label>
      <span class="muted">${c} printer${c === 1 ? "" : "s"}</span>
      <span class="mv"><button type="button" class="icon-btn" data-up ${i === 0 ? "disabled" : ""} aria-label="Move up">↑</button><button type="button" class="icon-btn" data-down ${i === n - 1 ? "disabled" : ""} aria-label="Move down">↓</button></span>
      <button type="button" class="btn danger${armed ? " armed" : ""}" data-del ${n === 1 ? "disabled title=\"Keep at least one location\"" : ""}>${armed ? "Click again" : "Delete"}</button>
      ${armed && c ? `<small class="del-note">${c} printer${c === 1 ? "" : "s"} will move to ${esc(isDef ? lay.draft.find((y) => y.key !== x.key)?.name : defName)}.</small>` : ""}
    </li>`;
  }).join("");
}
function setupLayoutDlg() {
  $("#layoutBtn").addEventListener("click", openLayoutDlg);
  const list = $("#layLocs");
  const at = (e) => lay.draft.findIndex((x) => x.key === e.target.closest("li")?.dataset.key);
  list.addEventListener("input", (e) => { const i = at(e); if (i >= 0 && e.target.matches("input:not([type])")) lay.draft[i].name = e.target.value; });
  list.addEventListener("change", (e) => { const i = at(e); if (i >= 0 && e.target.type === "radio") lay.def = lay.draft[i].key; });
  list.addEventListener("click", (e) => {
    const i = at(e);
    if (i < 0) return;
    const swap = (j) => { [lay.draft[i], lay.draft[j]] = [lay.draft[j], lay.draft[i]]; renderLayoutDlg(); list.querySelector(`li[data-key="${CSS.escape(lay.draft[j].key)}"] ${e.target.closest("[data-up]") ? "[data-up]" : "[data-down]"}`)?.focus(); };
    if (e.target.closest("[data-up]") && i > 0) swap(i - 1);
    else if (e.target.closest("[data-down]") && i < lay.draft.length - 1) swap(i + 1);
    else if (e.target.closest("[data-del]")) {
      const x = lay.draft[i];
      if (lay.armed !== x.key) { lay.armed = x.key; renderLayoutDlg(); return; }
      lay.draft.splice(i, 1); lay.armed = null;
      if (lay.def === x.key) lay.def = lay.draft[0].key;
      renderLayoutDlg();
    }
  });
  // drag to reorder (grip)
  let dragKey = null;
  list.addEventListener("pointerdown", (e) => { const li = e.target.closest("li"); if (li) li.draggable = !!e.target.closest("[data-loc-grip]"); });
  list.addEventListener("dragstart", (e) => { dragKey = e.target.closest("li")?.dataset.key; e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", dragKey || ""); });
  list.addEventListener("dragover", (e) => { if (dragKey && e.target.closest("li")) e.preventDefault(); });
  list.addEventListener("drop", (e) => {
    const li = e.target.closest("li");
    if (!dragKey || !li) return;
    e.preventDefault();
    const from = lay.draft.findIndex((x) => x.key === dragKey);
    const [item] = lay.draft.splice(from, 1);
    let to = lay.draft.findIndex((x) => x.key === li.dataset.key);
    const r = li.getBoundingClientRect();
    if (e.clientY > r.top + r.height / 2) to += 1;
    lay.draft.splice(to, 0, item);
    dragKey = null; renderLayoutDlg();
  });
  list.addEventListener("dragend", () => { dragKey = null; });
  $("#layAdd").addEventListener("click", () => {
    const key = `new${++lay.n}`;
    lay.draft.push({ id: null, key, name: "" });
    renderLayoutDlg();
    list.querySelector(`li[data-key="${key}"] input`).focus();
  });
  $("#layoutForm").addEventListener("submit", async (e) => {
    e.preventDefault();
    const err = $("#layError");
    if (lay.draft.some((x) => !x.name.trim())) { err.textContent = "Every location needs a name (or delete the empty one)."; return; }
    try {
      // apply what the server saved right away; don't wait for the live update stream
      state.layout.dashboard = await api("PUT", "/api/dashboard", { name: $("#layName").value.trim() || null, banner: $("#layBanner").checked });
      state.layout.locations = await api("PUT", "/api/locations", { items: lay.draft.map((x) => (x.id ? { id: x.id, name: x.name } : { ref: x.key, name: x.name })), default: lay.def });
      applyLayout(); renderAll();
      $("#layoutDlg").close();
    } catch (ex) { err.textContent = ex.message; }
  });
}

state.tagList = [];   // from /api/tags: [{name, count, printers: [ids]}], includes tags no printer has yet
state.tagOpen = new Set();

async function loadTags() {
  try { state.tagList = await api("GET", "/api/tags"); } catch { /* keep what we had */ }
  const typing = document.activeElement?.matches?.("#tagsBody input:not([type=checkbox])");
  if ($("#tagsDlg").open && !typing) renderTagsDlg();
}

function allTags() {
  const seen = new Map();
  for (const t of state.tagList) seen.set(t.name.toLowerCase(), t.name);
  for (const p of state.printers) for (const t of p.tags || []) if (!seen.has(t.toLowerCase())) seen.set(t.toLowerCase(), t);
  return [...seen.values()].sort((a, b) => a.localeCompare(b, undefined, { numeric: true }));
}

// ---------------------------------------------------------------- notifications
// Who gets what: defaults -> each person's "All printers" row -> each printer row. A box only stores a value when it
// was changed; otherwise it follows the layer above (shown faint). Clicking a box back to what it would follow anyway
// makes it follow again.
state.notify = null;
state.notifyOpen = new Set();
state.notifyMsg = {};          // person id (or "_") -> message under that person
state.notifyArmed = null;

const NOTIFY_GUIDE = "https://github.com/pomeroyfamily/pf-printfloor/blob/main/docs/notifications.md";
const NOTIFY_SHORT = { finished: "Finished", paused: "Paused", failed: "Failed", offline: "Offline", started: "Started" };

async function loadNotify() {
  try { state.notify = await api("GET", "/api/notify"); } catch (e) { state.notifyMsg._ = nErr(e.message); }
  renderNotifyDlg();
}
function notifyPerson(id) { return state.notify.people.find((p) => p.id === id); }
function nInheritAll(e) { return !!state.notify.defaults[e]; }
function nAllEff(p, e) { return p.all[e] ?? nInheritAll(e); }
function nCellEff(p, pid, e) { return p.printers[pid]?.[e] ?? nAllEff(p, e); }

function nCell(p, row, e) {
  const explicit = row === "*" ? p.all[e] : p.printers[row]?.[e];
  const eff = row === "*" ? nAllEff(p, e) : nCellEff(p, row, e);
  return `<td data-label="${esc(NOTIFY_SHORT[e])}"><input type="checkbox" class="${explicit == null ? "follow" : "set"}"
    data-ncell="${esc(row)}" data-event="${esc(e)}"${eff ? " checked" : ""}
    title="${explicit == null ? "Follows the row above" : "Changed for this row"}"
    aria-label="${esc(NOTIFY_SHORT[e])}${row === "*" ? " on all printers" : ""}"></td>`;
}

function nGrid(p) {
  const ev = state.notify.events;
  const printers = [...state.printers].sort((a, b) => (a.name || "").localeCompare(b.name || "", undefined, { numeric: true }));
  const rowTools = (row, changed) => `<td class="nrow-tools">
      <button type="button" class="link-btn" data-nrow="${esc(row)}" data-set="all">All</button>
      <button type="button" class="link-btn" data-nrow="${esc(row)}" data-set="none">None</button>
      <button type="button" class="link-btn${changed ? "" : " invisible"}" data-nrow="${esc(row)}" data-set="reset"${changed ? "" : ' tabindex="-1" aria-hidden="true"'}>Reset</button></td>`;
  // fixed column widths, and Reset always takes its space: ticking a box never shifts the other columns
  return `<table class="ngrid"><colgroup><col class="ngrid-name">${ev.map(() => '<col class="ngrid-ev">').join("")}<col class="ngrid-tools"></colgroup>
    <thead><tr><th></th>${ev.map((e) => `<th>${esc(NOTIFY_SHORT[e])}</th>`).join("")}<th></th></tr></thead>
    <tbody>
      <tr class="nall"><th scope="row">All printers</th>${ev.map((e) => nCell(p, "*", e)).join("")}${rowTools("*", Object.keys(p.all).length > 0)}</tr>
      ${printers.map((pr) => `<tr><th scope="row">${esc(pr.name)}</th>${ev.map((e) => nCell(p, pr.id, e)).join("")}${rowTools(pr.id, !!p.printers[pr.id])}</tr>`).join("")}
    </tbody></table>`;
}

function nMsg(key) {
  const m = state.notifyMsg[key];
  return m?.text ? `<p class="nmsg ${m.ok ? "ok" : "bad"}" role="${m.ok ? "status" : "alert"}">${esc(m.text)}</p>` : "";
}
const nOk = (text) => ({ text, ok: true });
const nErr = (text) => ({ text, ok: false });

function renderNotifyDlg() {
  const n = state.notify;
  const body = $("#notifyBody");
  if (!n) { body.innerHTML = `<p class="note">${esc(state.notifyMsg._?.text || "Loading…")}</p>`; return; }
  const ev = n.events;
  body.innerHTML = `
    <p class="note">Alerts go to each person's own app: ntfy, Telegram, Discord, email, Pushover and more. Each person
      gets an address from their service and pastes it here.</p>
    <section class="nsec">
      <h3>Defaults</h3>
      <p class="note">What a new person starts with. People follow these unless a box was changed for them.</p>
      <div class="ndefaults">${ev.map((e) => `<label class="check"><input type="checkbox" data-ndef="${esc(e)}"${n.defaults[e] ? " checked" : ""}> ${esc(n.titles[e])}</label>`).join("")}</div>
    </section>
    <section class="nsec">
      <h3>Link in alerts</h3>
      <p class="note">Each alert ends with a link that opens the dashboard on that printer. Use the address you open the
        dashboard at from your phone (not the home-network one, if you also reach it from outside). Leave it empty for no link.</p>
      <form class="nrow" data-nlink><input name="link" value="${esc(n.link)}" autocomplete="off" spellcheck="false" inputmode="url"
          placeholder="https://printfloor.example.com" aria-label="Dashboard address for links in alerts">
        <button type="submit" class="btn">Save</button>
        ${n.link !== location.origin ? `<button type="button" class="btn" data-nlink-here title="${esc(location.origin)}">Use this address</button>` : ""}</form>
      ${nMsg("link")}
    </section>
    <section class="nsec">
      <h3>People</h3>
      ${n.people.map((p) => {
        const open = state.notifyOpen.has(p.id);
        const armed = state.notifyArmed === p.id;
        return `<div class="nperson" data-person="${esc(p.id)}">
          <button type="button" class="nperson-head" data-ntoggle aria-expanded="${open}">
            <b>${esc(p.name)}</b>
            <span class="muted">${p.urls.length ? p.urls.map((u) => esc(u.label)).join(", ") : "no address yet"}</span>
            <span aria-hidden="true">${open ? "▴" : "▾"}</span>
          </button>
          ${open ? `<div class="nperson-body">
            <div class="nrow"><input data-nname value="${esc(p.name)}" maxlength="40" aria-label="Name">
              <button type="button" class="btn" data-nrename>Rename</button></div>
            <div class="naddrs">${p.urls.map((u) => `<div class="naddr"><span>${esc(u.label)}</span>
                <button type="button" class="btn" data-ntest="${esc(u.id)}">Send test</button>
                <button type="button" class="btn" data-nremove="${esc(u.id)}">Remove</button></div>`).join("")}
              <form class="nrow" data-naddurl><input name="url" autocomplete="off" spellcheck="false"
                placeholder="Address, e.g. ntfy://my-long-random-topic" aria-label="New notification address">
                <button type="submit" class="btn">Add address</button></form></div>
            <p class="note">Faint boxes follow the row above; click to change one. Click it back to follow again.</p>
            <div class="ngrid-wrap">${nGrid(p)}</div>
            <div class="nrow"><button type="button" class="btn danger${armed ? " armed" : ""}" data-ndelete>${armed ? `Click again to remove ${esc(p.name)}` : `Remove ${esc(p.name)}`}</button></div>
          </div>` : ""}
          ${nMsg(p.id)}
        </div>`;
      }).join("")}
      <form class="nrow" data-naddperson><input name="name" maxlength="40" placeholder="Name, e.g. Sam" aria-label="New person's name">
        <button type="submit" class="btn primary">Add person</button></form>
      ${nMsg("_")}
    </section>
    ${n.recent.length ? `<section class="nsec"><h3>Recently sent</h3><ul class="nrecent">${n.recent.slice(0, 8).map((r) =>
      `<li><span class="${r.ok ? "" : "bad"}">${r.ok ? "✓" : "✕"}</span> ${esc(fmtWhen(r.at))} · ${esc(r.title)}${r.error ? ` <span class="muted">(${esc(r.error)})</span>` : ""}</li>`).join("")}</ul></section>` : ""}
    <p class="note help-foot">Setting up ntfy, Telegram, Discord, email and others:
      <a href="${NOTIFY_GUIDE}" target="_blank" rel="noopener">Notifications guide</a></p>`;
}

async function savePerson(p, urls) {
  state.notify = await api("PUT", `/api/notify/people/${encodeURIComponent(p.id)}`, {
    name: p.name, urls: urls || p.urls.map((u) => ({ id: u.id })), all: p.all, printers: p.printers,
  });
}

function setupNotify() {
  $("#notifyBtn").addEventListener("click", () => {
    state.notifyMsg = {}; state.notifyArmed = null;
    renderNotifyDlg(); $("#notifyDlg").showModal(); loadNotify();
  });
  const body = $("#notifyBody");
  body.addEventListener("change", async (e) => {
    const t = e.target;
    try {
      if (t.dataset.ndef) {
        state.notify = await api("PUT", "/api/notify/defaults", { defaults: { ...state.notify.defaults, [t.dataset.ndef]: t.checked } });
      } else if (t.dataset.ncell) {
        const p = notifyPerson(t.closest("[data-person]").dataset.person);
        const row = t.dataset.ncell, ev = t.dataset.event;
        const inherited = row === "*" ? nInheritAll(ev) : nAllEff(p, ev);
        const target = row === "*" ? p.all : (p.printers[row] ||= {});
        if (t.checked === inherited) delete target[ev]; else target[ev] = t.checked;   // back to what it follows
        if (row !== "*" && !Object.keys(target).length) delete p.printers[row];
        await savePerson(p);
      } else return;
      renderNotifyDlg();
    } catch (err) { state.notifyMsg._ = nErr(err.message); await loadNotify(); }
  });
  body.addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = e.target;
    try {
      if (f.matches("[data-naddperson]")) {
        const name = f.name.value.trim();
        if (!name) return;
        const before = new Set(state.notify.people.map((p) => p.id));
        state.notify = await api("POST", "/api/notify/people", { name, urls: [] });
        const added = state.notify.people.find((p) => !before.has(p.id));
        if (added) state.notifyOpen.add(added.id);
        state.notifyMsg._ = null;
      } else if (f.matches("[data-nlink]")) {
        state.notify = await api("PUT", "/api/notify/link", { link: f.link.value.trim() });
        state.notifyMsg.link = nOk(state.notify.link ? "Saved. Alerts will link to the printer." : "Saved. Alerts won't have a link.");
      } else if (f.matches("[data-naddurl]")) {
        const p = notifyPerson(f.closest("[data-person]").dataset.person);
        const url = f.url.value.trim();
        if (!url) return;
        await savePerson(p, [...p.urls.map((u) => ({ id: u.id })), { url }]);
        state.notifyMsg[p.id] = nOk("Address saved. Use Send test to check it.");
      }
      renderNotifyDlg();
    } catch (err) {
      const pid = f.closest("[data-person]")?.dataset.person || (f.matches("[data-nlink]") ? "link" : "_");
      const typed = f.matches("[data-nlink]") ? f.link.value : null;
      state.notifyMsg[pid] = nErr(err.message); renderNotifyDlg();
      if (typed !== null) $("#notifyBody [data-nlink]").link.value = typed;      // keep what was typed, to fix it
    }
  });
  body.addEventListener("click", (e) => {
    const b = e.target.closest("[data-nlink-here]");
    if (!b) return;
    const f = b.closest("form");
    f.link.value = location.origin;
    f.requestSubmit();
  });
  body.addEventListener("click", async (e) => {
    const el = e.target.closest("button");
    const box = e.target.closest("[data-person]");
    if (!el || !box || el.type === "submit") return;
    const p = notifyPerson(box.dataset.person);
    try {
      if (el.matches("[data-ntoggle]")) {
        state.notifyOpen.has(p.id) ? state.notifyOpen.delete(p.id) : state.notifyOpen.add(p.id);
      } else if (el.matches("[data-nrename]")) {
        p.name = box.querySelector("[data-nname]").value.trim() || p.name;
        await savePerson(p);
      } else if (el.dataset.nremove) {
        await savePerson(p, p.urls.filter((u) => u.id !== el.dataset.nremove).map((u) => ({ id: u.id })));
        state.notifyMsg[p.id] = null;
      } else if (el.dataset.ntest) {
        el.disabled = true; el.textContent = "Sending…";
        const r = await api("POST", `/api/notify/people/${encodeURIComponent(p.id)}/test`, { url_id: el.dataset.ntest });
        state.notifyMsg[p.id] = r.ok ? nOk("Test sent. Check the phone or app.") : nErr(`Not sent: ${r.error}`);
      } else if (el.dataset.nrow) {
        const row = el.dataset.nrow, how = el.dataset.set;
        if (row === "*") {
          p.all = how === "reset" ? {} : Object.fromEntries(state.notify.events.map((ev) => [ev, how === "all"])
            .filter(([ev, v]) => v !== nInheritAll(ev)));
        } else if (how === "reset") {
          delete p.printers[row];
        } else {
          const r = Object.fromEntries(state.notify.events.map((ev) => [ev, how === "all"]).filter(([ev, v]) => v !== nAllEff(p, ev)));
          if (Object.keys(r).length) p.printers[row] = r; else delete p.printers[row];
        }
        await savePerson(p);
      } else if (el.matches("[data-ndelete]")) {
        if (state.notifyArmed !== p.id) { state.notifyArmed = p.id; renderNotifyDlg(); return; }
        state.notifyArmed = null;
        state.notify = await api("DELETE", `/api/notify/people/${encodeURIComponent(p.id)}`);
      } else return;
      renderNotifyDlg();
    } catch (err) { state.notifyMsg[p.id] = nErr(err.message); await loadNotify(); }
  });
}

// ---------------------------------------------------------------- manage tags (add / rename / delete / which printers)
function renderTagsDlg(msg = "") {
  const has = (p, t) => (p.tags || []).some((x) => x.toLowerCase() === t.toLowerCase());
  const tags = allTags();
  const printers = [...state.printers].sort((a, b) => (a.name || "").localeCompare(b.name || "", undefined, { numeric: true }));
  $("#tagsBody").innerHTML = `
    <form class="tag-new" data-newtag>
      <input name="tag" maxlength="30" placeholder='New tag, e.g. "0.6 nozzle"' aria-label="New tag">
      <button type="submit" class="btn primary">Add tag</button>
    </form>
    ${tags.length ? `
    <p class="note">Click <b>Printers</b> to choose which printers have a tag. Renaming or deleting changes it on every
      printer. You can also add tags to one printer in its Details.</p>
    <ul class="tag-admin">${tags.map((t) => {
      const n = printers.filter((p) => has(p, t)).length;
      const open = state.tagOpen.has(t.toLowerCase());
      return `
      <li data-tag="${esc(t)}">
        <input value="${esc(t)}" maxlength="30" aria-label="Rename ${esc(t)}">
        <button type="button" class="btn" data-tagprinters aria-expanded="${open}">${n} printer${n === 1 ? "" : "s"} ${open ? "▴" : "▾"}</button>
        <button type="button" class="btn" data-rename>Rename</button>
        <button type="button" class="btn danger${state.tagArmed === t ? " armed" : ""}" data-deltag>${state.tagArmed === t ? "Click again" : "Delete"}</button>
        ${open ? `<div class="tag-printers">${printers.length ? printers.map((p) => `
          <label class="check"><input type="checkbox" data-tagpid="${esc(p.id)}"${has(p, t) ? " checked" : ""}> ${esc(p.name || p.model || p.host)}</label>`).join("")
          : `<span class="muted">No printers yet.</span>`}</div>` : ""}
      </li>`;
    }).join("")}</ul>` : `<p class="note">No tags yet. Add one above, then choose which printers have it.</p>`}
    <p class="form-error" role="alert">${esc(msg)}</p>`;
}

async function setTagPrinters(name, ids) {
  state.tagList = state.tagList.filter((t) => t.name.toLowerCase() !== name.toLowerCase());
  state.tagList.push(await api("PUT", "/api/tags", { name, printers: ids }));
}

function setupTags() {
  $("#tagsBtn").addEventListener("click", () => {
    state.tagArmed = null; state.tagOpen.clear(); renderTagsDlg(); $("#tagsDlg").showModal(); loadTags();
  });
  $("#tagsBody").addEventListener("submit", async (e) => {
    if (!e.target.closest("[data-newtag]")) return;
    e.preventDefault();
    const name = e.target.tag.value.trim().replace(/\s+/g, " ");
    if (!name) return;
    const known = allTags().find((t) => t.toLowerCase() === name.toLowerCase());
    if (known) { state.tagOpen.add(known.toLowerCase()); renderTagsDlg(`"${known}" already exists.`); return; }
    try {
      await setTagPrinters(name, []);
      state.tagOpen.add(name.toLowerCase());
      renderTagsDlg();
    } catch (err) { renderTagsDlg(err.message); }
  });
  $("#tagsBody").addEventListener("change", async (e) => {
    const box = e.target.closest("[data-tagpid]");
    if (!box) return;
    const t = box.closest("li[data-tag]").dataset.tag;
    const ids = [...box.closest(".tag-printers").querySelectorAll("[data-tagpid]:checked")].map((x) => x.dataset.tagpid);
    try { await setTagPrinters(t, ids); renderTagsDlg(); } catch (err) { renderTagsDlg(err.message); }
    $(`#tagsBody li[data-tag="${CSS.escape(t)}"] [data-tagpid="${CSS.escape(box.dataset.tagpid)}"]`)?.focus();
  });
  $("#tagsBody").addEventListener("click", async (e) => {
    const li = e.target.closest("li[data-tag]");
    if (!li) return;
    const old = li.dataset.tag;
    if (e.target.closest("[data-tagprinters]")) {
      const k = old.toLowerCase();
      state.tagOpen.has(k) ? state.tagOpen.delete(k) : state.tagOpen.add(k);
      renderTagsDlg();
    }
    if (e.target.closest("[data-rename]")) {
      const nw = li.querySelector("input").value.trim();
      if (!nw || nw === old) return;
      try {
        await api("POST", "/api/tags/retag", { old, new: nw });
        if (state.tagOpen.delete(old.toLowerCase())) state.tagOpen.add(nw.toLowerCase());
        await loadTags(); renderTagsDlg();
      } catch (err) { renderTagsDlg(err.message); }
    }
    if (e.target.closest("[data-deltag]")) {
      if (state.tagArmed !== old) { state.tagArmed = old; renderTagsDlg(); return; }
      state.tagArmed = null;
      try { await api("POST", "/api/tags/retag", { old, new: null }); await loadTags(); renderTagsDlg(); }
      catch (err) { renderTagsDlg(err.message); }
    }
  });
  $("#tagsBody").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && e.target.closest("li[data-tag] > input")) { e.preventDefault(); e.target.closest("li").querySelector("[data-rename]").click(); }
  });
}

// ---------------------------------------------------------------- usage (Details) + job history
state.usage = {};
const fmtH = (s) => s == null ? "" : `${(s / 3600).toLocaleString(undefined, { minimumFractionDigits: 1, maximumFractionDigits: 1 })} h`;
const fmtAvg = (s) => s < 3600 ? `${Math.round(s / 60)} min` : fmtH(s);   // short jobs read better in minutes
const fmtN = (n) => n == null ? "" : n.toLocaleString();
const jobsN = (n) => `${fmtN(n)} job${n === 1 ? "" : "s"}`;
const NO_RATE = `<span class="sub">No ended jobs yet</span>`;
const fmtDate = (iso) => iso ? new Date(iso).toLocaleDateString([], { month: "short", day: "numeric", year: "numeric" }) : "";
const fmtWhen = (iso) => iso ? new Date(iso).toLocaleString([], { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }) : "";
const RESULT = { finished: ["Finished", "var(--done)"], failed: ["Failed", "var(--fail)"], cancelled: ["Cancelled", "var(--fail)"],
  unknown: ["Ended (result unknown)", "var(--idle)"], running: ["In progress", "var(--printing)"] };

async function loadUsage(id) {
  try { state.usage[id] = await api("GET", `/api/printers/${id}/usage`); } catch (_) { return; }
  if (state.detailsId === id && !typingInDetails()) renderDetails();
}

function jobRow(j, withPrinter = false) {
  const [label, color] = RESULT[j.result] || RESULT.unknown;
  return `<li class="job-row"><i style="background:${color}" title="${esc(label)}"></i>
    <span><b>${esc(j.job || "Unnamed job")}</b><br><span class="sub">${esc([withPrinter ? j.printer_name : "", fmtWhen(j.started_at), label,
      j.source === "printer" ? "from the printer's history" : ""].filter(Boolean).join(", "))}</span></span>
    <span class="sub">${esc(fmtH(j.print_seconds))}</span></li>`;
}

function usageHTML(p) {
  const u = p && state.usage[p.id];
  if (!u) return `<p class="muted">Loading…</p>`;
  const src = { printer: "from the printer", manual: "entered by you" }[u.baseline_source] || "not set";
  const a = u.audit;
  const auditHTML = !a ? "" : `
    ${a.last_reset_at ? `<p class="note">The printer's own counter was reset on ${esc(fmtDate(a.last_reset_at))}. Totals were kept, and the check below adds back what the reset cleared.</p>` : ""}
    ${a.basis === "finished" ? `<p class="note">This printer's counter only adds successfully finished prints (Bambu), so the check leaves out failed and cancelled jobs.</p>` : ""}
    ${a.flagged ? `<div class="note warn">Doesn't match the printer: it says <b>${esc(fmtH(a.printer_seconds))}</b>${a.printer_jobs != null ? ` and ${esc(fmtN(a.printer_jobs))} jobs` : ""}, the dashboard says <b>${esc(fmtH(a.dashboard_seconds))}</b>${a.printer_jobs != null ? ` and ${esc(fmtN(a.dashboard_jobs))} jobs` : ""}.
       <div class="row-actions" style="margin-top:8px"><button type="button" class="btn" data-usage="accept">Use the printer's numbers</button></div></div>`
      : `<p class="note">Matches the printer's own counter (${esc(fmtH(a.printer_seconds))}), checked ${esc(fmtWhen(a.checked_at))}.</p>`}`;
  const edit = state.usageEdit ? `
    <form class="usage-form" data-usage-form>
      <label class="field"><span>Hours before tracking</span><input name="hours" type="number" min="0" step="0.1" value="${(u.baseline_seconds / 3600).toFixed(1)}"></label>
      <label class="field"><span>Jobs before tracking</span><input name="jobs" type="number" min="0" step="1" value="${u.baseline_jobs}"></label>
      <div class="row-actions"><button class="btn primary" type="submit">Save</button><button class="btn" type="button" data-usage="cancel">Cancel</button></div>
      <p class="note">Changes are logged with the date and the old values.</p>
    </form>` : "";
  const link = u.linkable.length ? `
    <details class="link-hist"><summary>Link to previous history</summary>
      <p class="note">For a replaced mainboard or a rebuilt printer: move an old printer's hours and jobs onto this one.</p>
      <div class="row-actions"><select data-link-key>${u.linkable.map((o) => `<option value="${esc(o.key)}">${esc(o.last_name || o.key)}: ${esc(fmtH(o.total_seconds))}, ${esc(jobsN(o.jobs))}</option>`).join("")}</select>
      <button type="button" class="btn" data-usage="link">Link</button></div>
    </details>` : "";
  return `${kv([
      ["Total print time", `<b>${esc(fmtH(u.total_seconds))}</b>`],
      ["Total jobs", esc(fmtN(u.total_jobs))],
      ["Success rate", u.success_rate == null ? NO_RATE : `${u.success_rate}% <span class="sub">(${u.finished} finished, ${u.failed} failed since tracking began)</span>`],
      ["Before tracking", `${esc(fmtH(u.baseline_seconds))}, ${esc(jobsN(u.baseline_jobs))} <span class="sub">(${src})</span> ${state.usageEdit ? "" : `<button type="button" class="link-btn" data-usage="edit">Edit</button>`}`],
      ["Tracked here", `${esc(fmtH(u.tracked_seconds))}, ${esc(jobsN(u.tracked_jobs))} <span class="sub">since ${esc(fmtDate([u.first_job_at, u.tracking_since].filter(Boolean).sort()[0]))}</span>`],
      ["Average per job", u.avg_job_seconds == null ? `<span class="sub">No ended jobs yet</span>`
        : `${esc(fmtAvg(u.avg_job_seconds))} <span class="sub">(${esc(jobsN(u.avg_jobs))} tracked here${u.avg_jobs < u.tracked_jobs ? ", not counting the one printing" : ""})</span>`],
    ])}
    ${edit}${auditHTML}
    ${u.recent.length ? `<h4 class="minor">Recent jobs</h4><ul class="job-list">${u.recent.map((j) => jobRow(j)).join("")}</ul>` : `<p class="muted">No jobs recorded yet.</p>`}
    <div class="row-actions"><button type="button" class="btn" data-usage="history">All jobs for this printer</button></div>
    ${link}`;
}

function setupUsage() {
  const body = $("#detailsBody");
  body.addEventListener("click", async (e) => {
    const b = e.target.closest("[data-usage]");
    if (!b) return;
    const id = state.detailsId;
    const act = b.dataset.usage;
    try {
      if (act === "edit") { state.usageEdit = true; }
      else if (act === "cancel") { state.usageEdit = false; }
      else if (act === "accept") { state.usage[id] = await api("POST", `/api/printers/${id}/usage/accept-reported`); }
      else if (act === "link") {
        const key = body.querySelector("[data-link-key]").value;
        state.usage[id] = await api("POST", `/api/printers/${id}/usage/link`, { key });
      } else if (act === "history") { $("#detailsDlg").close(); openHistory(id); return; }
    } catch (err) { alertInline(err.message); }
    morph($("#usageSec"), usageHTML(state.printers.find((x) => x.id === id)));
  });
  body.addEventListener("submit", async (e) => {
    if (!e.target.matches("[data-usage-form]")) return;
    e.preventDefault();
    const id = state.detailsId, fd = new FormData(e.target);
    try {
      state.usage[id] = await api("PUT", `/api/printers/${id}/usage`, { hours: Number(fd.get("hours")), jobs: Number(fd.get("jobs")) });
      state.usageEdit = false;
    } catch (err) { alertInline(err.message); return; }
    $("#usageSec").innerHTML = usageHTML(state.printers.find((x) => x.id === id));
  });
}
function alertInline(msg) { const el = $("#detError"); if (el) { el.textContent = msg; el.scrollIntoView({ block: "nearest" }); } }

// Job history (Settings -> Job history)
const hist = { printer: "", result: "", rows: [], more: false };
async function loadHistory(reset = false) {
  if (reset) hist.rows = [];
  const before = hist.rows.length ? hist.rows[hist.rows.length - 1].id : "";
  const q = new URLSearchParams({ limit: "50", ...(hist.printer && { printer_id: hist.printer }), ...(hist.result && { result: hist.result }), ...(before && { before }) });
  const [rows, sum] = await Promise.all([api("GET", `/api/history?${q}`), reset ? api("GET", "/api/history/summary") : null]);
  hist.rows = hist.rows.concat(rows);
  hist.more = rows.length === 50;
  if (sum) hist.summary = sum;
  renderHistory();
}
function renderHistory() {
  const s = hist.summary;
  const f = s?.fleet;
  $("#historyBody").innerHTML = `
    ${s ? `<section class="sec"><h3>All printers</h3>${kv([["Print time", `<b>${esc(fmtH(f.total_seconds))}</b>`], ["Jobs", esc(fmtN(f.total_jobs))],
      ["Success rate", f.success_rate == null ? NO_RATE : `${f.success_rate}% <span class="sub">(tracked jobs)</span>`]])}
      <table class="usage-table"><thead><tr><th>Printer</th><th>Hours</th><th>Jobs</th><th>Success</th></tr></thead><tbody>
      ${s.printers.map((r) => `<tr><td>${esc(r.name)}${r.audit_flagged ? ` <span class="flag" title="Doesn't match the printer's own counter. See the printer's Details">check</span>` : ""}</td>
        <td>${esc(fmtH(r.total_seconds))}</td><td>${esc(fmtN(r.total_jobs))}</td><td>${r.success_rate == null ? "" : r.success_rate + "%"}</td></tr>`).join("")}
      </tbody></table></section>` : ""}
    <section class="sec"><h3>Jobs</h3>
      <div class="row-actions">
        <select data-hist="printer" aria-label="Printer"><option value="">All printers</option>${state.printers.map((p) => `<option value="${esc(p.id)}" ${hist.printer === p.id ? "selected" : ""}>${esc(p.name)}</option>`).join("")}</select>
        <select data-hist="result" aria-label="Result"><option value="">Any result</option>${["finished", "failed", "cancelled", "unknown", "running"].map((r) => `<option value="${r}" ${hist.result === r ? "selected" : ""}>${esc(RESULT[r][0])}</option>`).join("")}</select>
        <a class="btn" href="/api/history.csv" download>Export CSV</a>
      </div>
      ${hist.rows.length ? `<ul class="job-list">${hist.rows.map((j) => jobRow(j, true)).join("")}</ul>` : `<p class="muted">No jobs recorded yet. Jobs are recorded from now on as printers run.</p>`}
      ${hist.more ? `<button type="button" class="btn" data-hist-more>Show more</button>` : ""}
    </section>`;
}
function openHistory(printerId = "") {
  hist.printer = printerId; hist.result = "";
  $("#historyBody").innerHTML = `<p class="muted">Loading…</p>`;
  $("#historyDlg").showModal();
  loadHistory(true);
}
function setupHistory() {
  $("#historyBtn").addEventListener("click", () => openHistory(""));
  $("#historyBody").addEventListener("change", (e) => {
    const sel = e.target.closest("[data-hist]");
    if (!sel) return;
    hist[sel.dataset.hist] = sel.value;
    loadHistory(true);
  });
  $("#historyBody").addEventListener("click", (e) => { if (e.target.closest("[data-hist-more]")) loadHistory(false); });
}

// ---------------------------------------------------------------- Govee plugs (power)
state.govee = null;            // {linked, error, plugs:[{sku, device, name, on, online, printer_id}], suggestions}
state.powerLog = {};
state.powerConfirm = null;     // {id, reason, type} when turning off needs the typed name
state.powerArm = null;         // printer id armed for a plain (safe) turn-off
async function loadGovee(fresh = false) {
  try { state.govee = await api("GET", `/api/govee${fresh ? "?fresh=1" : ""}`); } catch (_) { state.govee = null; }
  if ($("#plugsDlg").open) renderPlugsDlg();
  if (state.detailsId) renderDetails();
}
async function loadPowerLog(id) {
  try { state.powerLog[id] = (await api("GET", `/api/printers/${id}/power`)).log; } catch (_) { return; }
  rerenderPower();
}
const plugPick = (p, sel) => {
  const g = state.govee, opts = `<option value="">No plug</option>` + g.plugs.map((x) => {
    const other = x.printer_id && x.printer_id !== p.id ? state.printers.find((q) => q.id === x.printer_id)?.name : null;
    return `<option value="${esc(x.device)}" ${sel === x.device ? "selected" : ""} ${other ? "disabled" : ""}>${esc(x.name)}${other ? ` (used by ${esc(other)})` : ""}</option>`;
  }).join("");
  return `<div class="row-actions"><select data-plug-pick aria-label="Plug">${opts}</select><button class="btn" type="button" data-plug-save>Save</button></div>
    <p class="form-error" data-plug-error role="alert"></p>`;
};
/** The plug's switch: on or off, and turning it. */
function powerSwitchHTML(p) {
  const pw = p.power;
  if (!state.govee?.linked || !pw) return "";
  const c = state.powerConfirm && state.powerConfirm.id === p.id ? state.powerConfirm : null;
  const stateTxt = pw.on === true ? "On" : pw.on === false ? "Off" : "Unknown";
  const checked = pw.from_printer ? "the printer is online" : pw.checked_at ? `checked ${fmtWhen(pw.checked_at)}` : "";
  return `<p class="pw-now">Power <b>${stateTxt}</b>${pw.online === false ? ` <span class="sub">(plug offline)</span>` : ""}${checked ? ` <span class="sub">${esc(checked)}</span>` : ""}</p>
    ${c ? `<div class="power-warn" role="alertdialog" aria-labelledby="pwTitle">
        <p id="pwTitle"><b>Emergency stop: cut power to ${esc(p.name)}?</b></p>
        <p>${esc(c.reason)}</p>
        <label class="field"><span>Type <b>${esc(c.type)}</b> to confirm</span><input data-power-type autocomplete="off" spellcheck="false"></label>
        <div class="row-actions"><button class="btn danger" type="button" data-power-agree disabled>${state.powerBusy?.id === p.id ? "Turning off…" : "I understand, turn it off"}</button><button class="btn" type="button" data-power-cancel>Cancel</button></div>
      </div>` : `<div class="row-actions">
        ${(() => { const busy = state.powerBusy && state.powerBusy.id === p.id ? state.powerBusy : null; return `
        <button class="btn" type="button" data-power="on" ${busy || pw.on === true || pw.on_wait_s > 0 ? "disabled" : ""}>${busy?.on === true ? "Turning on…" : pw.on_wait_s > 0 ? `Turn on in ${pw.on_wait_s} s` : "Turn on"}</button>
        <button class="btn danger${state.powerArm === p.id ? " armed" : ""}" type="button" data-power="off" ${busy || pw.on === false ? "disabled" : ""}>${busy?.on === false ? "Turning off…" : state.powerArm === p.id ? "Click again to turn off" : "Turn off"}</button>`; })()}
      </div>`}
    <p class="form-error" id="powerError" role="alert"></p>`;
}
/** The rest about the plug: which one, what was switched, the daily power cycle. */
function plugHTML(p) {
  const g = state.govee, pw = p.power;
  if (!g?.linked) return "";
  if (!pw) {
    const sug = g.suggestions?.[p.id] || "";
    return `<p class="note">Pick the Govee plug this printer is plugged into${sug ? " (suggested from the plug names)" : ""}.</p>${plugPick(p, sug)}`;
  }
  const log = (state.powerLog[p.id] || []).map((l) => `<li>${esc(fmtWhen(l.at))}: turned <b>${esc(l.action)}</b>${l.ok ? "" : " - <span class=\"fail-text\">failed</span>"}${l.note ? ` <span class="sub">(${esc(l.note)})</span>` : ""}</li>`).join("");
  return `${cycleSettingsHTML(p)}
    ${kv([["Plug", esc(pw.name)]])}
    ${log ? `<h4 class="minor">Recent</h4><ul class="power-log">${log}</ul>` : ""}
    <details class="link-hist"><summary>Change plug</summary>${plugPick(p, pw.device || "")}</details>`;
}
/** Everything about power, in its own window. */
const powerHTML = (p) => `<section class="sec" id="powerSec"><h3>Power</h3>${powerSwitchHTML(p)}${plugHTML(p)}</section>`;
function cycleSettingsHTML(p) {
  const a = p.autocycle || { enabled: false, time: "06:00", idle_min: 30 };
  const c = cycleInfo(p);
  return `<form class="cycle-form" data-cycle-form>
    <h4 class="minor">Automatic power cycle</h4>
    <label class="check toggle-row"><input type="checkbox" class="toggle" name="enabled" ${a.enabled ? "checked" : ""}><span>Power cycle once a day</span></label>
    <div class="cycle-fields">
      <label class="field"><span>Daily at</span><input type="time" name="time" value="${esc(a.time)}" required></label>
      <label class="field"><span>After idle for (minutes)</span><input type="number" name="idle_min" min="1" max="1440" step="1" value="${esc(a.idle_min)}" required></label>
    </div>
    <p class="note">Plug off, 15 seconds, plug on. Only when the printer is Finished or Idle with a print since the last power cycle, the nozzle is cool and nothing else is running. Skipped that day if it was power cycled from the dashboard less than 12 hours before; more than 24 hours since the last one and it runs once the current print is done.${a.last_cycle ? ` Last power cycle: ${esc(fmtWhen(a.last_cycle))}.` : ""}${c ? ` Now: ${esc(c.text)}${c.tip ? ` (${esc(c.tip)})` : ""}.` : ""} <a href="https://github.com/pomeroyfamily/pf-printfloor/blob/main/docs/govee.md#5-optional-daily-power-cycle" target="_blank" rel="noopener">How it works</a></p>
    <div class="row-actions"><button class="btn" type="submit">Save</button></div>
    <p class="form-error" data-cycle-error role="alert"></p>
  </form>`;
}
document.addEventListener("submit", async (e) => {
  const f = e.target.closest("[data-cycle-form]");
  if (!f) return;
  e.preventDefault();
  const id = state.detailsId || state.powerDlgId;
  const fd = new FormData(f);
  let tz = null;
  try { tz = Intl.DateTimeFormat().resolvedOptions().timeZone; } catch (_) { /* old browser */ }
  try {
    await api("PUT", `/api/printers/${id}/autocycle`, { enabled: fd.get("enabled") === "on", time: fd.get("time"), idle_min: Number(fd.get("idle_min")), tz });
    f.querySelector("[data-cycle-error]").textContent = "Saved.";
  } catch (err) { f.querySelector("[data-cycle-error]").textContent = err.message; }
});
async function powerAction(id, on, confirm) {
  const err = () => powerRoot().querySelector("#powerError");
  state.powerBusy = { id, on }; rerenderPower();
  try {
    const r = await api("POST", `/api/printers/${id}/power`, { on, ...(confirm ? { confirm } : {}) }).finally(() => { state.powerBusy = null; });
    if (r.wait_s) { if (err()) err().textContent = `Wait ${r.wait_s} s before turning it back on.`; return; }
    if (r.needs_confirm) { state.powerConfirm = { id, reason: r.reason, type: r.type }; state.powerArm = null; rerenderPower(); powerRoot().querySelector("[data-power-type]")?.focus(); return; }
    state.powerConfirm = null; state.powerArm = null;
    if (!on) startOnCountdown(id);
    if (r.unconfirmed && powerRoot().querySelector("#powerError")) setTimeout(() => {
      const el = powerRoot().querySelector("#powerError");
      if (el) el.textContent = "Sent, but Govee wouldn't let the dashboard read the plug back to confirm. Check the plug or the Govee app.";
    }, 300);
    await loadPowerLog(id);
  } catch (e) { state.powerArm = null; rerenderPower(); if (err()) err().textContent = e.message; loadPowerLog(id); }
}
// After turning off, count the "Turn on in N s" button down locally (the server enforces the same wait).
function startOnCountdown(id) {
  const t = setInterval(() => {
    const p = state.printers.find((x) => x.id === id);
    if (!p?.power || !(p.power.on_wait_s > 0)) { clearInterval(t); rerenderPower(); return; }
    p.power.on_wait_s -= 1;
    rerenderPower();
  }, 1000);
}
function setupPower() {
  for (const root of [$("#detailsBody"), $("#powerBody")]) {
    const idOf = () => (root.id === "powerBody" ? state.powerDlgId : state.detailsId);
    root.addEventListener("click", async (e) => {
      const id = idOf();
      const b = e.target.closest("[data-power]");
      if (b) {
        if (b.dataset.power === "on") { powerAction(id, true); return; }
        if (state.powerArm !== id) { state.powerArm = id; rerenderPower(); setTimeout(() => { if (state.powerArm === id) { state.powerArm = null; rerenderPower(); } }, 6000); return; }
        powerAction(id, false); return;
      }
      if (e.target.closest("[data-power-cancel]")) { state.powerConfirm = null; rerenderPower(); return; }
      if (e.target.closest("[data-power-agree]")) { powerAction(id, false, root.querySelector("[data-power-type]").value); return; }
      if (e.target.closest("[data-plug-save]")) {
        const dev = e.target.closest(".row-actions").querySelector("[data-plug-pick]").value || null;
        try { await api("PUT", `/api/printers/${id}/plug`, { device: dev }); await loadGovee(); }
        catch (err) { const el = root.querySelector("[data-plug-error]"); if (el) el.textContent = err.message; }
      }
    });
    root.addEventListener("input", (e) => {
      if (!e.target.matches("[data-power-type]") || !state.powerConfirm) return;
      root.querySelector("[data-power-agree]").disabled = e.target.value.trim().toLowerCase() !== state.powerConfirm.type.trim().toLowerCase();
    });
  }
}
// Power window (card power button): same controls as Details > Power.
state.powerDlgId = null;
function powerRoot() { return $("#powerDlg").open ? $("#powerBody") : $("#detailsBody"); }
function rerenderPower() { if ($("#powerDlg").open) renderPowerDlg(); if (state.detailsId) renderDetails(); }
function renderPowerDlg() {
  const p = state.printers.find((x) => x.id === state.powerDlgId);
  if (!p || !p.power) { $("#powerDlg").close(); return; }
  $("#powerTitle").textContent = `Power: ${p.name}`;
  const body = $("#powerBody");
  const html = powerHTML(p);
  if (body.dataset.for === p.id && body.childNodes.length) morph(body, html); else { body.innerHTML = html; body.dataset.for = p.id; }
}
function openPower(id) {
  state.powerDlgId = id; state.powerConfirm = null; state.powerArm = null;
  $("#powerBody").innerHTML = ""; $("#powerBody").dataset.for = "";
  renderPowerDlg();
  if (!$("#powerDlg").open) $("#powerDlg").showModal();
  loadPowerLog(id);
}
function renderPlugsDlg() {
  const g = state.govee;
  const box = $("#plugsBody");
  if (!g?.linked) {
    box.innerHTML = `<p class="note">Lets you turn printers on and off from the dashboard, including an emergency stop. Get an API key in the Govee Home app (person tab, gear icon, Apply for API Key); Govee emails it to you.</p>
      <form id="goveeForm" novalidate><label class="field"><span>Govee API key</span><input name="key" type="password" autocomplete="off" required></label>
      <p class="form-error" id="goveeError" role="alert"></p>
      <div class="row-actions"><button class="btn primary" type="submit">Link Govee account</button></div></form>
      <p class="note">The key is stored on the dashboard server only and never shown again.</p>
      ${goveeHelp("Step-by-step setup guide")}`;
    return;
  }
  const u = g.usage || {};
  // Pick the printer for each plug right here. Unassigned plugs are pre-filled when the plug's name matches a
  // printer (suggestion); nothing is saved until "Save".
  const sugByDev = Object.fromEntries(Object.entries(g.suggestions || {}).map(([pid, dev]) => [dev, pid]));
  const draft = state.plugDraft || (state.plugDraft = {});
  const cyc = state.cycleDraft || (state.cycleDraft = {});
  const chosen = (x) => x.device in draft ? draft[x.device] : (x.printer_id || sugByDev[x.device] || "");
  const cycleNow = (pid) => !!state.printers.find((q) => q.id === pid)?.autocycle?.enabled;
  const cycleOn = (x) => { const pid = chosen(x); return !!pid && (x.device in cyc ? cyc[x.device] : cycleNow(pid)); };
  const changed = g.plugs.filter((x) => chosen(x) !== (x.printer_id || "") || (chosen(x) && cycleOn(x) !== cycleNow(chosen(x))));
  const picks = g.plugs.map(chosen).filter(Boolean);
  const dup = picks.find((pid, i) => picks.indexOf(pid) !== i);
  const printers = [...state.printers].sort((a, b) => a.name.localeCompare(b.name));
  const sel = (x) => `<select data-assign-plug="${esc(x.device)}" aria-label="Printer on plug ${esc(x.name)}">
      <option value="">Not used</option>${printers.map((q) => `<option value="${esc(q.id)}" ${chosen(x) === q.id ? "selected" : ""}>${esc(q.name)}</option>`).join("")}</select>`;
  box.innerHTML = `<p class="note">Linked. ${g.plugs.length} plug${g.plugs.length === 1 ? "" : "s"} on the account. Pick the printer each plug powers, then <b>Save</b>. Plugs named like a printer are filled in for you.</p>
    ${g.error ? `<p class="note warn">${esc(g.error)}</p>` : ""}
    <table class="usage-table plug-assign"><thead><tr><th>Plug</th><th>Power</th><th>Printer</th><th title="Optional: power cycle the printer once a day">Daily power cycle</th></tr></thead><tbody>
    ${g.plugs.map((x) => {
      const isSug = !x.printer_id && !(x.device in draft) && sugByDev[x.device];
      const dirty = chosen(x) !== (x.printer_id || "");
      const pid = chosen(x);
      return `<tr class="${dirty || (pid && cycleOn(x) !== cycleNow(pid)) ? "dirty" : ""}"><td>${esc(x.name)}</td><td>${x.online === false ? `<span class="plug-offline" title="Govee says this plug is offline: unplugged, or not on Wi-Fi">Offline</span>` : x.on === true ? "On" : x.on === false ? "Off" : ""}</td>
        <td>${sel(x)}${isSug ? ` <span class="sub">suggested</span>` : ""}</td>
        <td><input type="checkbox" class="toggle" data-cycle-plug="${esc(x.device)}" ${cycleOn(x) ? "checked" : ""} ${pid ? "" : "disabled"} aria-label="Daily power cycle for the printer on ${esc(x.name)}"></td></tr>`;
    }).join("")}
    </tbody></table>
    <p class="note">Daily power cycle (optional): the plug turns off for 15 seconds, then back on, once a day. New ones start at <b>6:00 AM</b>, only after the printer has been finished or idle for <b>30 minutes</b>, is cool and has printed since the last cycle. Change the time and the idle minutes for each printer in its <b>Details → Power</b>. <a href="https://github.com/pomeroyfamily/pf-printfloor/blob/main/docs/govee.md#5-optional-daily-power-cycle" target="_blank" rel="noopener">How it works</a></p>
    <p class="form-error" id="plugAssignError" role="alert">${dup ? `${esc(state.printers.find((q) => q.id === dup)?.name || "A printer")} is picked for two plugs.` : ""}</p>
    <div class="row-actions"><button class="btn primary" type="button" data-assign-save ${changed.length && !dup ? "" : "disabled"}>${changed.length ? `Save ${changed.length} change${changed.length === 1 ? "" : "s"}` : "Saved"}</button></div>
    <p class="note">Govee requests today: ${u.sent_today ?? 0}${u.remaining != null ? ` (Govee says ${u.remaining.toLocaleString()} left of ${u.daily_limit.toLocaleString()})` : ` of about ${(u.daily_limit || 10000).toLocaleString()} allowed per day`}. A plug is checked every 5 minutes while its printer is offline, every 30 minutes while it's online, and when you open this window${u.polling ? "" : ". <b>Checking is paused for today to keep requests free for turning plugs on and off.</b>"}</p>
    <div class="row-actions" style="margin-top:12px"><button class="btn danger${state.govArm ? " armed" : ""}" type="button" data-govee-unlink>${state.govArm ? "Click again to unlink" : "Unlink Govee"}</button></div>
    ${goveeHelp("Govee plug guide")}`;
}
function goveeHelp(text) {
  return `<p class="note help-foot">Setup, daily power cycle and troubleshooting:
    <a href="https://github.com/pomeroyfamily/pf-printfloor/blob/main/docs/govee.md" target="_blank" rel="noopener">${esc(text)}</a></p>`;
}
async function savePlugAssignments() {
  const g = state.govee, draft = state.plugDraft || {};
  const sugByDev = Object.fromEntries(Object.entries(g.suggestions || {}).map(([pid, dev]) => [dev, pid]));
  const want = Object.fromEntries(g.plugs.map((x) => [x.device, x.device in draft ? draft[x.device] : (x.printer_id || sugByDev[x.device] || "")]));
  const err = $("#plugAssignError");
  try {
    // 1) clear printers that lose their plug or get a different one (so no "already set for" conflicts), 2) set
    const clear = new Set(), set = [];
    for (const x of g.plugs) {
      const to = want[x.device];
      if (to === (x.printer_id || "")) continue;
      if (x.printer_id) clear.add(x.printer_id);
      if (to) { clear.add(to); set.push([to, x.device]); }
    }
    for (const pid of clear) await api("PUT", `/api/printers/${pid}/plug`, { device: null });
    for (const [pid, dev] of set) await api("PUT", `/api/printers/${pid}/plug`, { device: dev });
    // daily power cycle toggles: keep each printer's own time / idle minutes (defaults 6:00 AM, 30 min)
    let tz = null;
    try { tz = Intl.DateTimeFormat().resolvedOptions().timeZone; } catch (_) { /* old browser */ }
    const cyc = state.cycleDraft || {};
    for (const x of g.plugs) {
      const pid = want[x.device];
      if (!pid || !(x.device in cyc)) continue;
      const a = state.printers.find((q) => q.id === pid)?.autocycle || {};
      if (!!a.enabled === cyc[x.device]) continue;
      await api("PUT", `/api/printers/${pid}/autocycle`, { enabled: cyc[x.device], time: a.time || "06:00", idle_min: a.idle_min || 30, tz });
    }
    state.plugDraft = {}; state.cycleDraft = {};
    await loadGovee();
    renderPlugsDlg();
  } catch (e) { if (err) err.textContent = e.message; await loadGovee(); }
}
function setupPlugsDlg() {
  $("#plugsBtn").addEventListener("click", async () => { state.govArm = false; state.plugDraft = {}; state.cycleDraft = {}; renderPlugsDlg(); $("#plugsDlg").showModal(); await loadGovee(); await loadGovee(true); });
  $("#plugsBody").addEventListener("change", (e) => {
    const cdev = e.target.dataset?.cyclePlug;
    if (cdev != null) {
      state.cycleDraft = { ...(state.cycleDraft || {}), [cdev]: e.target.checked };
      renderPlugsDlg();
      $(`[data-cycle-plug="${CSS.escape(cdev)}"]`)?.focus();
      return;
    }
    const dev = e.target.dataset?.assignPlug;
    if (dev == null) return;
    state.plugDraft = { ...(state.plugDraft || {}), [dev]: e.target.value };
    renderPlugsDlg();
    $(`[data-assign-plug="${CSS.escape(dev)}"]`)?.focus();
  });
  $("#plugsBody").addEventListener("submit", async (e) => {
    if (e.target.id !== "goveeForm") return;
    e.preventDefault();
    const key = new FormData(e.target).get("key").trim();
    try { state.govee = await api("PUT", "/api/govee", { key }); renderPlugsDlg(); }
    catch (err) { $("#goveeError").textContent = err.message; }
  });
  $("#plugsBody").addEventListener("click", async (e) => {
    const save = e.target.closest("[data-assign-save]");
    if (save) { save.disabled = true; save.textContent = "Saving…"; await savePlugAssignments(); return; }
    if (!e.target.closest("[data-govee-unlink]")) return;
    if (!state.govArm) { state.govArm = true; renderPlugsDlg(); return; }
    state.govArm = false;
    await api("DELETE", "/api/govee"); await loadGovee();
  });
}

// ---------------------------------------------------------------- cameras
// Popup: one live MJPEG stream from the server. Wall: each tile asks for the next frame (short requests, so many
// tiles don't run into the browser's ~6-connections-per-site limit). Nothing streams unless one of these is open.
// Job preview, bigger: same kind of popup as the camera
function openThumb(id) {
  const p = state.printers.find((x) => x.id === id);
  const url = p?.status?.job?.thumbnail_url;
  if (!url) return;
  $("#thumbTitle").textContent = p.name;
  $("#thumbSub").textContent = p.status.job.name || "Current job";
  $("#thumbImg").src = url;
  $("#thumbImg").alt = `Preview of ${p.status.job.name || "the current job"}`;
  $("#thumbDlg").showModal();
}
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-thumb-open]");
  if (b) { e.stopPropagation(); openThumb(b.dataset.thumbOpen); }
}, true);

function openCamera(id) {
  const p = state.printers.find((x) => x.id === id);
  if (!p) return;
  const dlg = $("#camDlg"), img = $("#camImg"), msg = $("#camMsg");
  $("#camTitle").textContent = p.name;
  $("#camSub").textContent = p.camera?.kind === "external" ? "External camera" : "Built-in camera";
  msg.textContent = "Connecting to the camera…"; msg.hidden = false; img.hidden = true;
  img.onload = () => { msg.hidden = true; img.hidden = false; };
  img.onerror = async () => {
    if (!dlg.open) return;
    let why = "";
    try { why = (await api("GET", `/api/printers/${id}/camera`)).error || ""; } catch (_) { /* ignore */ }
    msg.textContent = `The camera isn't sending a picture.${why ? " " + why : ""} Retrying…`; msg.hidden = false; img.hidden = true;
    setTimeout(() => { if (dlg.open && dlg.dataset.for === id) img.src = `/api/printers/${id}/camera.mjpg?r=${Date.now()}`; }, 4000);
  };
  dlg.dataset.for = id;
  morph($("#camCtl"), ctlHTML(p, "cam"));
  $("#camFrame").hidden = true; $("#camFrame").removeAttribute("src");
  $("#camSmooth").hidden = true; $("#camSmooth").setAttribute("aria-pressed", "false");
  img.src = `/api/printers/${id}/camera.mjpg?r=${Date.now()}`;
  if (!dlg.open) dlg.showModal();
  setTimeout(async () => {                      // Paxx U1: offer its own WebRTC player (smooth, home network only)
    if (!dlg.open || dlg.dataset.for !== id) return;
    try {
      const info = await api("GET", `/api/printers/${id}/camera`);
      if (info.player_url) { $("#camSmooth").hidden = false; $("#camSmooth").dataset.url = info.player_url; }
    } catch (_) { /* ignore */ }
  }, 2500);
}
// new look: step through the cameras (same order as the dashboard) without closing the popup
function camStep(dir) {
  const list = sortedPrinters().filter((p) => p.camera?.kind && shown(p) && !(viaCloud(p) && p.camera.kind === "builtin"));
  const i = list.findIndex((p) => p.id === $("#camDlg").dataset.for);
  if (list.length < 2 || i < 0) return;
  closeCameraStream();
  openCamera(list[(i + dir + list.length) % list.length].id);
}
$("#camDlg").addEventListener("click", (e) => { const b = e.target.closest("[data-cam-step]"); if (b) camStep(Number(b.dataset.camStep)); });
$("#camDlg").addEventListener("keydown", (e) => {
  if (newLook() && (e.key === "ArrowLeft" || e.key === "ArrowRight")) { e.preventDefault(); camStep(e.key === "ArrowLeft" ? -1 : 1); }
});
function setSmooth(on) {
  const id = $("#camDlg").dataset.for, img = $("#camImg"), fr = $("#camFrame");
  $("#camSmooth").setAttribute("aria-pressed", String(on));
  $("#camSmooth").textContent = on ? "Back to normal view" : "Smooth video (home network only)";
  if (on) {
    img.onerror = null; img.removeAttribute("src"); img.hidden = true;         // free the server stream
    fr.src = $("#camSmooth").dataset.url; fr.hidden = false; $("#camMsg").hidden = true;
  } else {
    fr.removeAttribute("src"); fr.hidden = true;
    openCamera(id);
  }
}
function closeCameraStream() {
  const img = $("#camImg"); img.onerror = null; img.removeAttribute("src");
  $("#camFrame").removeAttribute("src"); $("#camDlg").dataset.for = "";
}

var wall = { on: false, loops: new Map() };   // var: renderSummary may run before this line
function camPrinters() { return sortedPrinters().filter((p) => shown(p)); }
function renderWall() {
  const box = $("#wall");
  const ps = wall.fit ? sortedPrinters() : camPrinters();
  let withCam = ps.filter((p) => p.camera?.kind);
  const without = ps.filter((p) => !p.camera?.kind);
  if (wall.fit) withCam = withCam.filter((p) => fitChosen(p.id));
  const ids = withCam.map((p) => p.id);
  for (const el of [...box.querySelectorAll(".cam-tile")]) if (!ids.includes(el.dataset.id)) stopTile(el.dataset.id);
  const grid = $("#wallGrid");
  const nodes = [];
  for (const [l, list] of (wall.fit ? [[null, withCam]] : sections(withCam))) {
    if (l) nodes.push(laneHeadEl(grid, l));
    for (const p of list) {
      let el = grid.querySelector(`:scope > [data-id="${CSS.escape(p.id)}"]`);
      if (!el) {
        el = document.createElement("figure");
        el.className = "cam-tile"; el.dataset.id = p.id;
        el.innerHTML = `<button type="button" class="cam-open" data-cam-open aria-label="Open ${esc(p.name)} camera"><img alt="${esc(p.name)} camera" hidden><span class="cam-msg">Connecting…</span></button><figcaption></figcaption>`;
      }
      nodes.push(el);
    }
  }
  placeNodes(grid, nodes);
  updateHeads(grid);
  withCam.forEach((p) => {
    const el = grid.querySelector(`:scope > [data-id="${CSS.escape(p.id)}"]`);
    if (!wall.fit && folded(p)) { el.hidden = true; stopTile(p.id); return; }   // folded section: no frames pulled
    el.hidden = false;
    const st = p.status || {}, job = st.job || {};
    const live = ACTIVE.has(st.state);
    const extra = [live && job.progress_pct != null ? `${Math.round(job.progress_pct)}%` : "",
      live && job.remaining_s ? `${fmtDur(job.remaining_s)} left` : ""].filter(Boolean).join(" · ");
    morph(el.querySelector("figcaption"), `<b>${esc(p.name)}</b><span class="pill" title="${esc(pillTitle(st, p))}">${esc(pillText(st, false, p))}</span><span class="muted">${esc(extra)}</span>`);
    if (wall.on && !wall.loops.has(p.id)) startTile(p.id);
  });
  box.querySelector(".cam-none").innerHTML = without.length ? `No camera yet: ${without.map((p) => esc(p.name)).join(", ")}. Add an external camera in a printer's Details.` : "";
  box.querySelector(".cam-empty").hidden = withCam.length > 0;
  if (wall.fit) fitLayout();
}

// ---------------------------------------------------------------- fit to screen (show mode)
// The chosen cameras fill the whole screen in the best rows x columns for their count (2x5, 3x4, ...). For a TV or
// monitor at a show. The choice is remembered in this browser.
const FIT_KEY = "pf-fit-cams";
function fitSaved() { try { return JSON.parse(localStorage.getItem(FIT_KEY) || "null"); } catch (_) { return null; } }
function fitChosen(id) { const s = fitSaved(); return !s || s.includes(id); }     // nothing chosen yet: all cameras
function fitLayout() {
  const grid = $("#wallGrid");
  const tiles = [...grid.querySelectorAll(":scope > .cam-tile:not([hidden])")];
  const n = tiles.length;
  if (!n) return;
  const W = window.innerWidth, H = window.innerHeight, gap = 4, ar = 16 / 9;
  let best = { w: 0, cols: 1, rows: n };
  for (let cols = 1; cols <= n; cols++) {
    const rows = Math.ceil(n / cols);
    const w = Math.min((W - gap * (cols - 1)) / cols, ((H - gap * (rows - 1)) / rows) * ar);
    if (w > best.w + 0.5) best = { w, cols, rows };
  }
  const w = Math.floor(best.w), h = Math.floor(best.w / ar);
  grid.style.gridTemplateColumns = `repeat(${best.cols}, ${w}px)`;
  grid.style.gridAutoRows = `${h}px`;
  grid.dataset.cols = best.cols;
}
function setFit(on) {
  wall.fit = on;
  document.body.classList.toggle("fit", on);
  $("#fitBar").hidden = !on;
  const grid = $("#wallGrid");
  if (!on) { grid.style.gridTemplateColumns = ""; grid.style.gridAutoRows = ""; }
  const fsEl = document.fullscreenElement || document.webkitFullscreenElement;
  if (on && !fsEl && !ownFullscreen()) {
    const el = document.documentElement, req = el.requestFullscreen || el.webkitRequestFullscreen;
    try { req?.call(el)?.catch?.(() => {}); } catch (_) { /* fills the window instead */ }
  } else if (!on && fsEl && !$("#camDlg").open) {
    (document.exitFullscreen || document.webkitExitFullscreen)?.call(document)?.catch?.(() => {});
  }
  stopWall();
  renderWall();
  fitBarPeek();
}
let fitBarTimer = 0;
function fitBarPeek() {                       // controls show on mouse move / tap, then hide so only cameras remain
  if (!wall.fit) return;
  $("#fitBar").classList.add("show"); document.body.classList.remove("fit-idle");
  clearTimeout(fitBarTimer);
  fitBarTimer = setTimeout(() => { $("#fitBar").classList.remove("show"); document.body.classList.add("fit-idle"); }, 3000);
}
function renderFitDlg() {
  const cams = sortedPrinters().filter((p) => p.camera?.kind);
  const n = cams.filter((p) => fitChosen(p.id)).length;
  $("#fitBody").innerHTML = cams.length ? `
    <p class="note">Pick the cameras for the screen. They fill it in the best rows and columns for how many you pick.
      Remembered in this browser.</p>
    <div class="fit-pick">${cams.map((p) => `<label class="check"><input type="checkbox" data-fit-id="${esc(p.id)}"${fitChosen(p.id) ? " checked" : ""}> ${esc(p.name)}</label>`).join("")}</div>
    <p class="fit-actions"><button type="button" class="link-btn" data-fit-all>All</button> · <button type="button" class="link-btn" data-fit-none>None</button>
      <span class="muted">${n} of ${cams.length} chosen</span></p>`
    : `<p class="note">No printer has a camera the dashboard can show yet.</p>`;
}
function saveFitChoice(ids) {
  try { localStorage.setItem(FIT_KEY, JSON.stringify(ids)); } catch (_) { /* private mode: lasts until reload */ }
  renderFitDlg();
  if (wall.fit) { stopWall(); renderWall(); }
}
function startTile(id) {
  const loop = { seq: 0, stop: false, url: null };
  wall.loops.set(id, loop);
  (async () => {
    while (!loop.stop) {
      const el = $(`#wall [data-id="${CSS.escape(id)}"]`);
      if (!el) break;
      try {
        const r = await fetch(`/api/printers/${id}/camera.jpg?after=${loop.seq}&wait=1.5`, { cache: "no-store" });
        if (loop.stop) break;
        if (r.status === 200) {
          loop.seq = Number(r.headers.get("X-Frame-Seq")) || loop.seq + 1;
          const url = URL.createObjectURL(await r.blob());
          const img = el.querySelector("img");
          img.onload = () => { if (loop.url && loop.url !== url) URL.revokeObjectURL(loop.url); loop.url = url; };
          img.src = url; img.hidden = false; el.querySelector(".cam-msg").hidden = true;
        } else if (r.status !== 204) {
          const why = await r.json().then((j) => j.detail).catch(() => "");
          el.querySelector(".cam-msg").textContent = why || "Camera not available";
          el.querySelector(".cam-msg").hidden = false;
          await new Promise((res) => setTimeout(res, 5000));
        }
      } catch (_) { await new Promise((res) => setTimeout(res, 3000)); }
    }
  })();
}
function stopTile(id) { const l = wall.loops.get(id); if (l) { l.stop = true; if (l.url) URL.revokeObjectURL(l.url); } wall.loops.delete(id); }
function stopWall() { for (const id of [...wall.loops.keys()]) stopTile(id); }
function setWall(on) {
  wall.on = on;
  document.body.dataset.wall = on ? "1" : "";
  $("#wall").hidden = !on;
  $("#grid").hidden = on || !!document.body.dataset.app;
  syncMode();
  if (on) { renderWall(); } else { if (wall.fit) setFit(false); stopWall(); }
}
// PrintFloor and your own apps (PF_APPS, shell.js): one switch, one button per app. The camera wall is part of PrintFloor: its own Cameras
// button next to Full / Compact / List. Those PrintFloor tools stay in place (just hidden) in the other apps so
// nothing in the header moves.
function curMode() {
  if (document.body.dataset.app) return "app:" + document.body.dataset.app;      // one of your own apps (shell.js)
  return "floor";
}
function syncMode() {
  const m = curMode();
  document.querySelectorAll("#modeSeg [data-mode]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.mode === m)));
  const strip = $("#modeSeg"), on = strip.querySelector('[aria-pressed="true"]');       // phones: the strip scrolls; keep the app you're in in view
  if (on && strip.scrollWidth > strip.clientWidth) strip.scrollLeft = on.offsetLeft - strip.offsetLeft - (strip.clientWidth - on.offsetWidth) / 2;
  $("#modePick").value = m;
  $("#wallBtn").setAttribute("aria-pressed", String(!!wall.on && m === "floor"));
  if (state.printers.length) renderStatusChips();
  // on the camera wall no card size is "on"
  document.querySelectorAll(".size-seg [data-view]").forEach((b) =>
    b.setAttribute("aria-pressed", String(!wall.on && b.dataset.view === state.view)));
}
$("#modeSeg").addEventListener("click", (e) => {
  const b = e.target.closest("[data-mode]");
  if (!b) return;
  if (b.dataset.mode.startsWith("app:")) { window.pfShell?.open(b.dataset.mode.slice(4)); return; }
  window.pfShell?.hide();
  syncMode();
});
$("#modePick").addEventListener("change", (e) => {
  const m = e.target.value;
  if (m.startsWith("app:")) window.pfShell?.open(m.slice(4)); else { window.pfShell?.hide(); syncMode(); }
});
$("#wallBtn").addEventListener("click", () => {
  if (document.body.dataset.app) return;
  setWall(!wall.on);
});
document.addEventListener("visibilitychange", () => {          // background tab: stop pulling camera frames
  if (!wall.on) return;
  if (document.hidden) stopWall(); else renderWall();
});

// ---------------------------------------------------------------- details sheet
function kv(rows) {
  return `<dl class="kv">${rows.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${v ?? ""}</dd>`).join("")}</dl>`;
}

function renderDetails() {
  const p = state.printers.find((x) => x.id === state.detailsId);
  const dlg = $("#detailsDlg");
  if (!p) { if (dlg.open) dlg.close(); return; }
  const st = p.status || {};
  const job = st.job || {};
  $("#detailsTitle").textContent = p.name;
  $("#detailsSub").textContent = `${p.maker} ${p.model}`;
  $("#detailsIp").hidden = !p.host;
  if ($("#detailsIp").dataset.ip !== (p.host || "")) { $("#detailsIp").dataset.ip = p.host || ""; $("#detailsIp b").textContent = p.host || ""; }
  const active = ACTIVE.has(st.state);
  const account = state.account;
  const bambuThumbNote = p.family === "bambu" && !(account && account.linked && account.state === "linked")
    ? `<p class="note">Without a linked Bambu account the preview is read from the printer itself. Best effort, no promises.</p>` : "";

  const units = (st.filament || []).map((u) => `
    <div class="unit">
      <div class="unit-head">${esc(u.kind)}<span>${[u.humidity_pct != null ? `Humidity ${u.humidity_pct}%` : "", u.temperature != null ? `${Math.round(u.temperature)}°` : ""].filter(Boolean).join(", ")}</span></div>
      <ul class="slot-list">${u.slots.map((s) => `
        <li>${spoolEl(s)}
          <span>${s.source === "external" || s.index == null ? "" : `${s.index + 1} · `}${esc(slotName(s))}${s.active ? " (in use)" : ""}<br><span class="sub">${esc([s.brand, s.color_hex].filter(Boolean).join(", ") || (s.present ? "" : "Nothing loaded"))}</span></span>
          <span class="sub">${s.remaining_pct != null ? `${s.remaining_pct}% left` : ""}</span>
        </li>`).join("")}</ul>
    </div>`).join("");

  const peers = samePeers(p);                                       // Move earlier/later stays inside the lane
  const idx = peers.indexOf(p);
  const secretFields = (p.fields || []).filter((f) => f.kind === "secret");

  const armed = state.removeArmed === p.id;
  const problem = p.power?.on === false ? "" : st.reason && ["paused", "failed", "error"].includes(st.state) ? withState(st.state, st.reason) : "";
  const temps = tempsFor(st).concat((st.temps || []).slice(3)), errors = st.errors || [], usage = state.usage[p.id], cyc = p.autocycle;
  // Every part is always there, hidden when it has nothing: updating in place then never mixes one part's fields with another's
  const html = `
    <section class="sec det-problem" data-sec="problem" data-kind="${esc(st.state || "")}" ${problem ? "" : "hidden"}><b>${esc(problem)}</b><span class="muted">${esc(job.name || "")}${job.layer != null && job.total_layers ? ` · stopped at layer ${job.layer} of ${job.total_layers}` : ""}</span></section>
    <p class="form-error" id="detError" role="alert"></p>
    <section class="sec" id="ctlSec" data-sec="control">${controlsHTML(p)}</section>
    <section class="sec" data-sec="filament">
      <h3>Filament</h3>
      ${units || `<p class="muted">${p.family === "sdcp" ? "Canvas filament is read while the printer is idle, then kept until the next idle moment." : "No filament data."}</p>`}
    </section>
    <div class="folds">
    ${fold("errors", "Errors", errors.length ? String(errors.length) : "", `<ul class="err-list">${errors.map((e) => `<li><b>${esc(e.message || "No description for this code")}</b><br><span class="sub">${esc(e.code)}</span></li>`).join("")}</ul>`, !errors.length)}
    ${fold("job", "Job details", esc(job.total_layers ? `Layer ${job.layer ?? 0} of ${job.total_layers}` : ""), `
      <div class="det-jobrow">${thumbEl(p, true)}<div>${kv([
        ["Job", esc(st.state !== "idle" ? job.name : "")],
        ["File", esc(job.file_name)],
        ["Progress", job.progress_pct != null ? `${Math.round(job.progress_pct)}%` : ""],
        ["Time left", active ? esc(fmtDur(job.remaining_s)) : ""],
        ["Done at", active ? esc(fmtEta(job.eta)) : ""],
        ["Elapsed", esc(fmtDur(job.elapsed_s))],
        ["Layer", job.total_layers ? `${job.layer ?? 0} of ${job.total_layers}` : ""],
        ["Plate", job.plate ? `${job.plate}${job.plate_count ? ` of ${job.plate_count}` : ""}` : ""],
        ["Preview from", esc(job.thumbnail_source === "cloud" ? "Bambu cloud" : job.thumbnail_source === "printer" ? "The printer" : "")],
      ])}</div></div>${bambuThumbNote}`)}
    ${fold("temps", "Temperatures and fans", temps.filter((t) => t.current != null).slice(0, 2).map((t) => `${esc(t.label)} ${Math.round(t.current)}°`).join(", "), `
      ${kv(temps.map((t) => [t.label, fmtTemp(t)]))}
      ${(st.fans || []).length ? `<h4 class="minor">Fans</h4>${kv(st.fans.map((f) => [f.label, f.percent != null ? `${f.percent}%` : ""]))}` : ""}`)}
    ${fold("usage", "Usage and history", usage ? `${esc(fmtH(usage.total_seconds))}, ${esc(jobsN(usage.total_jobs))}` : "", `<div id="usageSec">${usageHTML(p)}</div>`)}
    ${fold("plug", "Plug and daily power cycle", !p.power ? "No plug" : cyc?.enabled ? `Daily at ${esc(fmtClock(cyc.time))}` : "No daily cycle", `<div id="powerSec">${plugHTML(p)}</div>`, !state.govee?.linked)}
    ${fold("edit", "Name, IP address and access", esc(p.host || ""), `<form id="editForm" class="modal-body" style="padding:0" novalidate>
        <label class="field"><span>Name on the dashboard</span><input name="name" value="${esc(p.name)}" maxlength="60" required ${p.follow_name ? "readonly" : ""}></label>
        <label class="follow-check"><input type="checkbox" id="followName" ${p.follow_name ? "checked" : ""}> Use the printer's name
          <small class="sub">${p.reported_name ? `(it reports “${esc(p.reported_name)}”)` : "(it hasn't reported one yet)"}. Follows renames made on the printer.</small></label>
        <label class="field"><span>IP address</span><input name="host" value="${esc(p.host)}" required></label>
        ${secretFields.map((f) => `<label class="field"><span>${esc(f.label)}</span><input name="secret:${esc(f.key)}" type="password" autocomplete="off" placeholder="${p.secrets_set?.[f.key] ? "Saved. Type a new one to replace it" : "Not set"}"></label>`).join("")}
        <p class="form-error" id="editError" role="alert"></p>
        <div class="row-actions"><button class="btn" type="submit">Save changes</button></div>
      </form>`)}
    ${fold("conn", "Connection and firmware", `${st.firmware ? `Firmware ${esc(st.firmware)}` : ""}${st.update_available ? ` <span class="upd-note">Update available</span>` : ""}`, `
      ${kv([
        ["State", esc(st.connection ? (CONN_LABEL[st.connection] || "Online") : "")],
        ["Detail", esc(st.connection_detail)],
        ["Address", `${esc(p.host || "")}${p.settings?.address_changed ? ` <small class="sub">(changed from ${esc(p.settings.address_changed.from)} on ${esc(fmtWhen(p.settings.address_changed.at))}: the printer announced its new address)</small>` : ""}`],
        ["Serial", esc(p.serial)],
        ["Firmware", `${esc(st.firmware)}${st.update_available ? ` <span class="upd-note">Update available: ${esc(st.update_available)}</span>` : ""}`],
        ["Last update", esc(st.updated_at ? new Date(st.updated_at).toLocaleString() : "")],
        ["Up", st.booted_at && st.connection === "online" ? `${esc(fmtUp(st.booted_at))} <span class="sub">(since ${esc(fmtWhen(st.booted_at))})</span>` : ""],
      ])}
      ${p.family === "bambu" ? `<label class="field"><span>How the dashboard reaches this printer</span>
        <select id="connSelect">${[["auto", "Automatic: this network, Bambu cloud when away"], ["local", "This network only"], ["cloud", "Bambu cloud only"]]
          .map(([v, l]) => `<option value="${v}" ${(p.connection || "auto") === v ? "selected" : ""}>${l}</option>`).join("")}</select></label>
      <p class="note">${st.connection === "online" ? (st.link === "cloud" ? "Now: through the Bambu cloud (no camera or file previews from the printer this way)." : "Now: on this network.") : ""}
        Cloud needs the printer on the linked Bambu account (Settings → Bambu account).</p>` : ""}`)}
    ${fold("camera", "Camera setup", p.camera?.kind === "external" ? "External camera" : p.camera?.kind === "builtin" ? "Built in" : "None", `
      <p class="note">${p.camera?.kind === "external" ? "Using the external camera below." : p.camera?.kind === "builtin" ? "Using the printer's built-in camera." : "No built-in camera the dashboard can show yet. Add an external camera below."}</p>
      <form id="camForm" class="modal-body" style="padding:0" novalidate>
        <label class="field"><span>External camera URL (optional)</span>
          <input name="camera_url" value="${esc(p.camera?.url || "")}" placeholder="http://10.0.0.50:8080/stream.mjpg" inputmode="url" autocomplete="off">
          <small>An MJPEG stream or a JPEG snapshot address, e.g. from a webcam on a Raspberry Pi. Replaces the built-in camera. Leave blank to use the built-in one.${(p.camera?.url || "").includes("***") ? " Parts shown as *** (password, keys) are hidden but kept; to change the address, paste the whole new one." : ""}</small></label>
        <label class="field"><span>URL type</span>
          <select name="camera_kind">${[["auto", "Detect automatically"], ["mjpeg", "MJPEG stream"], ["snapshot", "Snapshot (refreshed)"]].map(([v, l]) => `<option value="${v}" ${(p.camera?.url_kind || "auto") === v ? "selected" : ""}>${l}</option>`).join("")}</select></label>
        <p class="form-error" id="camError" role="alert"></p>
        <div class="row-actions"><button class="btn" type="submit">Save camera</button></div>
      </form>`)}
    ${fold("place", "Location, tags and card position", esc([locItems().length > 1 ? locItems().find((l) => l.id === locOf(p))?.name : "", ...(p.tags || [])].filter(Boolean).join(", ")), `
      <label class="field"><span>Where this printer is</span>
        <select id="locSelect">${locItems().map((l) => `<option value="${esc(l.id)}" ${l.id === locOf(p) ? "selected" : ""}>${esc(l.name)}</option>`).join("")}</select></label>
      <p class="note">Changes right away. Add or rename locations under Settings → Dashboard &amp; locations.</p>
      <h4 class="minor">Tags</h4>
      <div class="tag-edit">
        ${(p.tags || []).map((t) => `<span class="tag-pill">${esc(t)}<button type="button" data-untag="${esc(t)}" aria-label="Remove tag ${esc(t)}">✕</button></span>`).join("")}
        <input id="tagInput" list="tagList" maxlength="30" placeholder="${(p.tags || []).length ? "Add another tag" : "Add a tag, e.g. hardened steel"}" aria-label="Add a tag">
        <datalist id="tagList">${allTags().filter((t) => !(p.tags || []).some((x) => x.toLowerCase() === t.toLowerCase())).map((t) => `<option value="${esc(t)}">`).join("")}</datalist>
      </div>
      <p class="note">Press Enter to add. Tags show up under Groups at the top.</p>
      <h4 class="minor">Card position</h4>
      ${state.sort !== "manual" ? `<p class="note">Cards are sorted by ${esc(SORT_LABEL[state.sort])}. Switch Sort to My order to move cards.</p>` : ""}
      <div class="row-actions">
        <button class="btn" type="button" data-move="-1" ${idx <= 0 || state.sort !== "manual" ? "disabled" : ""}>Move earlier</button>
        <button class="btn" type="button" data-move="1" ${idx >= peers.length - 1 || state.sort !== "manual" ? "disabled" : ""}>Move later</button>
      </div>`)}
    ${fold("remove", "Remove printer", "", `
      <p class="note" style="margin-bottom:8px">Stops watching this printer and removes its card. Nothing on the printer changes.</p>
      <button class="btn danger${armed ? " armed" : ""}" type="button" id="removeBtn">${armed ? `Click again to remove ${esc(p.name)}` : `Remove ${esc(p.name)}`}</button>`)}
    </div>
    ${printerDocs(p.driver) ? `<p class="note help-foot">Camera, quirks and what this printer can report:
      <a href="${esc(printerDocs(p.driver))}" target="_blank" rel="noopener">${esc(p.maker)} notes</a></p>` : ""}`;
  const body = $("#detailsBody");
  if (body.dataset.for === p.id && body.childNodes.length) morph(body, html);
  else { body.innerHTML = html; body.dataset.for = p.id; body.scrollTop = 0; }
}
/** One closed row in Details: its name, the thing you'd open it for, and the rest inside. Open ones stay open, for every printer. */
function fold(key, title, now, inside, none = false) {
  return `<details class="fold" data-sec="${key}" ${detOpen.has(key) ? "open" : ""} ${none ? "hidden" : ""}><summary><b>${title}</b><span class="sub">${now || ""}</span></summary><div class="fold-in">${inside}</div></details>`;
}
const detOpen = new Set((() => { try { return JSON.parse(localStorage.getItem("detailsOpen") || "[]"); } catch (_) { return []; } })());
const typingInDetails = () => !!$("#detailsBody").querySelector("input:not([type=checkbox]):focus, select:focus, textarea:focus");
const fmtClock = (hm) => { const [h, m] = String(hm || "").split(":").map(Number); return Number.isFinite(h) ? new Date(2000, 0, 1, h, m || 0).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }) : ""; };

function setupDetailsActions() {
  const body = $("#detailsBody");
  const current = () => state.printers.find((x) => x.id === state.detailsId);
  body.addEventListener("submit", async (e) => {
    if (e.target.id !== "editForm") return;
    e.preventDefault();
    const p = current();
    if (!p) return;
    const fd = new FormData(e.target);
    const req = { host: fd.get("host").trim(), secrets: {} };
    if (!p.follow_name) req.name = fd.get("name").trim();      // following: the printer decides the name
    for (const [k, v] of fd.entries()) if (k.startsWith("secret:") && v) req.secrets[k.slice(7)] = v;
    try {
      await api("PATCH", `/api/printers/${p.id}`, req);
      $("#editError").textContent = "";
      e.target.querySelectorAll("input[type=password]").forEach((i) => { i.value = ""; });
    } catch (err) { $("#editError").textContent = err.message; }
  });
  body.addEventListener("submit", async (e) => {
    if (e.target.id !== "camForm") return;
    e.preventDefault();
    const p = current();
    if (!p) return;
    const fd = new FormData(e.target);
    try {
      await api("PATCH", `/api/printers/${p.id}`, { camera_url: fd.get("camera_url").trim(), camera_kind: fd.get("camera_kind") });
      $("#camError").textContent = "";
    } catch (err) { $("#camError").textContent = err.message; }
  });
  body.addEventListener("click", (e) => {
    if (e.target.closest("[data-camera-open]")) openCamera(state.detailsId);
    if (e.target.closest("[data-screen-open]")) openScreen(state.detailsId);
  });
  body.addEventListener("toggle", (e) => {                         // toggle doesn't bubble: caught on the way down
    if (!e.target.matches(".fold")) return;
    if (e.target.open) detOpen.add(e.target.dataset.sec); else detOpen.delete(e.target.dataset.sec);
    localStorage.setItem("detailsOpen", JSON.stringify([...detOpen]));
  }, true);
  $("#detailsIp").addEventListener("click", () => copyIp($("#detailsIp")));
  body.addEventListener("change", async (e) => {
    if (e.target.id !== "followName") return;
    const p = current();
    if (!p) return;
    try { await api("PATCH", `/api/printers/${p.id}`, { follow_name: e.target.checked }); $("#editError").textContent = ""; }
    catch (err) { e.target.checked = !e.target.checked; $("#editError").textContent = err.message; }
  });
  body.addEventListener("change", async (e) => {
    if (e.target.id !== "connSelect") return;
    const p = current();
    if (!p) return;
    try { await api("PATCH", `/api/printers/${p.id}`, { connection: e.target.value }); }
    catch (err) { alertInline(err.message); }
  });
  body.addEventListener("change", async (e) => {
    if (e.target.id !== "locSelect") return;
    const p = current();
    if (!p) return;
    try { await api("PATCH", `/api/printers/${p.id}`, { location: e.target.value }); }
    catch (err) { alertInline(err.message); }
  });
  const saveTags = async (p, tags) => {
    try { await api("PATCH", `/api/printers/${p.id}`, { tags }); }
    catch (err) { alertInline(err.message); }
  };
  body.addEventListener("keydown", async (e) => {
    if (e.target.id !== "tagInput" || (e.key !== "Enter" && e.key !== ",")) return;
    e.preventDefault();
    const p = current();
    const v = e.target.value.replace(/,/g, " ").trim();
    if (!p || !v) return;
    e.target.value = "";
    const known = allTags().find((t) => t.toLowerCase() === v.toLowerCase());   // reuse existing spelling
    await saveTags(p, [...(p.tags || []), known || v]);
    $("#tagInput")?.focus();
  });
  body.addEventListener("click", async (e) => {
    const p = current();
    if (!p) return;
    const un = e.target.closest("[data-untag]");
    if (un) { await saveTags(p, (p.tags || []).filter((t) => t !== un.dataset.untag)); return; }
    const mv = e.target.closest("[data-move]");
    if (mv) {
      const ids = state.printers.map((x) => x.id);
      const peers = samePeers(p).map((x) => x.id);
      const k = peers.indexOf(p.id), other = peers[k + Number(mv.dataset.move)];
      if (!other) return;
      const i = ids.indexOf(p.id), j = ids.indexOf(other);
      [ids[i], ids[j]] = [ids[j], ids[i]];
      saveOrder(ids);
      return;
    }
    const rm = e.target.closest("#removeBtn");
    if (!rm) return;
    if (state.removeArmed !== p.id) {
      state.removeArmed = p.id;
      renderDetails();
      setTimeout(() => { if (state.removeArmed === p.id) { state.removeArmed = null; renderDetails(); } }, 4000);
      return;
    }
    rm.disabled = true;
    try { await api("DELETE", `/api/printers/${p.id}`); state.removeArmed = null; state.detailsId = null; $("#detailsDlg").close(); }
    catch (err) { rm.disabled = false; rm.textContent = err.message; }
  });
}

/** Copies the printer's address. On a plain-http page the browser has no clipboard for us: then through a selection. */
async function copyIp(btn) {
  const ip = btn.dataset.ip, say = btn.querySelector("span");
  let ok = false;
  try { await navigator.clipboard.writeText(ip); ok = true; } catch (_) {
    const t = Object.assign(document.createElement("textarea"), { value: ip, readOnly: true, className: "copy-src" });
    btn.after(t); t.select();
    try { ok = document.execCommand("copy"); } catch (_) { /* told below */ }
    t.remove(); btn.focus();
  }
  say.textContent = ok ? "Copied" : "Couldn't copy";
  clearTimeout(copyIp.t); copyIp.t = setTimeout(() => { say.textContent = "Copy"; }, 1500);
}

function openDetails(id) {
  state.detailsId = id;
  state.usageEdit = false;
  state.powerConfirm = null; state.powerArm = null;
  renderDetails();
  loadUsage(id);
  if (state.govee?.linked) loadPowerLog(id);
  const dlg = $("#detailsDlg");
  if (!dlg.open) dlg.showModal();
}

// ---------------------------------------------------------------- reorder (drag + buttons)
async function saveOrder(ids) {
  const byId = Object.fromEntries(state.printers.map((p) => [p.id, p]));
  state.printers = ids.map((i) => byId[i]);
  renderAll();
  try { await api("PUT", "/api/printers/order", { ids }); } catch (err) { console.warn(err); }
}

function setupDrag() {
  const grid = $("#grid");
  let dragId = null;
  grid.addEventListener("pointerdown", (e) => {
    const grip = state.sort === "manual" && e.target.closest("[data-grip]");
    const card = e.target.closest(".card");
    if (card) card.draggable = !!grip;
  });
  grid.addEventListener("dragstart", (e) => {
    const card = e.target.closest(".card");
    if (!card) return;
    dragId = card.dataset.id;
    card.classList.add("dragging");
    e.dataTransfer.effectAllowed = "move";
    e.dataTransfer.setData("text/plain", dragId);
  });
  const clear = () => grid.querySelectorAll(".drop-before,.drop-after").forEach((c) => c.classList.remove("drop-before", "drop-after"));
  const byId = (id) => state.printers.find((x) => x.id === id);
  const sameSection = (card) => !grouped() || (byId(card.dataset.id) && byId(dragId) && laneOf(byId(card.dataset.id)) === laneOf(byId(dragId)));
  grid.addEventListener("dragover", (e) => {
    const card = e.target.closest(".card");
    if (!dragId || !card || card.dataset.id === dragId || !sameSection(card)) return;   // drag only within a lane
    e.preventDefault();
    const r = card.getBoundingClientRect();
    const after = state.view === "list" ? e.clientY > r.top + r.height / 2 : e.clientX > r.left + r.width / 2;
    clear();
    card.classList.add(after ? "drop-after" : "drop-before");
  });
  grid.addEventListener("dragleave", (e) => { if (!grid.contains(e.relatedTarget)) clear(); });
  grid.addEventListener("drop", (e) => {
    const card = e.target.closest(".card");
    if (!dragId || !card || !sameSection(card)) return;
    e.preventDefault();
    const after = card.classList.contains("drop-after");
    clear();
    const ids = state.printers.map((p) => p.id).filter((i) => i !== dragId);
    let at = ids.indexOf(card.dataset.id);
    if (at < 0) return;
    if (after) at += 1;
    ids.splice(at, 0, dragId);
    saveOrder(ids);
  });
  grid.addEventListener("dragend", () => {
    grid.querySelectorAll(".dragging").forEach((c) => { c.classList.remove("dragging"); c.draggable = false; });
    clear();
    dragId = null;
  });
}

// ---------------------------------------------------------------- add printer
const HOW = {
  "Bambu Lab": [
    ["account", "From my Bambu account", "Sign in and pick from your printers. Names and access codes are filled in."],
    ["manual", "Enter it myself", "Type the printer's IP address and LAN access code."]],
  "Snapmaker": [
    ["network", "Find on my network", "Lists the U1s on your network with their names. No sign-in needed."],
    ["manual", "Enter it myself", "Type the printer's IP address."]],
  "Elegoo": [
    ["network", "Find on my network", "Lists the Elegoo printers on your network. No sign-in needed."],
    ["manual", "Enter it myself", "Type the printer's IP address."]],
  "Sovol": [
    ["network", "Find on my network", "Lists the M1Ds on your network. No sign-in needed."],
    ["manual", "Enter it myself", "Type the printer's IP address."]],
  "Klipper (generic)": [
    ["network", "Find on my network", "Lists Klipper printers (Moonraker) on your network."],
    ["manual", "Enter it myself", "Type the printer's IP address."]],
  "Anycubic": [
    ["network", "Find on my network", "Lists Kobra printers and says how each one can connect: LAN Mode on or off, or Rinkhals."],
    ["manual", "Enter it myself", "Type the printer's IP address."],
    ["cloud", "From my Anycubic cloud (unofficial)", "Read-only, for LAN Mode off. Needs your own Anycubic Slicer Next login and certificates. Read the risks first."]],
};

function renderHow() {
  const opts = HOW[$("#addMaker").value];
  const box = $("#addHow");
  box.hidden = !opts;
  if (!opts) { box.innerHTML = ""; return; }
  box.innerHTML = `<legend>How do you want to add it?</legend>` + opts.map(([v, title, help], i) =>
    `<label><input type="radio" name="how" value="${v}" ${i === 0 ? "checked" : ""}><span><b>${esc(title)}</b><small>${esc(help)}</small></span></label>`).join("");
}

function addMode() {
  return $("#addHow").querySelector("input:checked")?.value || "manual";
}

function applyAddMode() {
  const mode = addMode();
  $("#addManual").hidden = mode !== "manual";
  $("#addAccount").hidden = mode !== "account";
  $("#addNetwork").hidden = mode !== "network";
  $("#addCloud").hidden = mode !== "cloud";
  $("#addError").textContent = "";
  if (mode === "account") renderAccountPicker();
  else if (mode === "network") renderNetworkPicker();
  else if (mode === "cloud") renderCloudPicker();
  else { $("#addSubmit").textContent = "Add printer"; $("#addSubmit").disabled = !currentModel()?.available; }
}

// Network search (U1 / Klipper): starts only when the user clicks, shows real progress from the
// server (addresses checked), lists printers as they are found, and can be stopped.
const net = { phase: "idle", snap: null, timer: null, unchecked: new Set() };

const NET = {
  "Snapmaker": { what: "U1s", match: (p) => p.driver === "snapmaker.u1" },
  "Elegoo": { what: "Elegoo printers", match: (p) => (p.driver || "").startsWith("elegoo.") },
  "Sovol": { what: "Sovol M1Ds", match: (p) => p.driver === "sovol.m1d" },
  "Klipper (generic)": { what: "Klipper printers", match: (p) => p.driver === "klipper.generic" },
  "Anycubic": { what: "Anycubic printers", match: (p) => (p.driver || "").startsWith("anycubic.") },
};
function netWhat() { return (NET[$("#addMaker").value] || NET["Klipper (generic)"]).what; }
function netMatch(p) { return (NET[$("#addMaker").value] || NET["Klipper (generic)"]).match(p); }

function renderNetworkPicker() {
  const box = $("#addNetwork");
  const sub = $("#addSubmit");
  const snap = net.snap;
  const list = (snap?.found || []).filter(netMatch);
  const what = netWhat();
  let head;
  if (net.phase === "idle") {
    head = `<p class="note">Looks for ${esc(what)} on your network: it checks each address once and reads the printer's name. Takes about 10 seconds.</p>
      <div class="row-actions"><button type="button" class="btn" data-net="start">Search my network</button></div>`;
  } else if (net.phase === "running") {
    const pct = snap && snap.total ? Math.round(100 * snap.checked / snap.total) : 0;
    head = `<div class="scan">
        <div class="scan-bar" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${pct}"><span style="width:${pct}%"></span></div>
        <p class="note">Searching… checked ${snap ? snap.checked : 0} of ${snap ? snap.total : 254} addresses${list.length ? `, found ${list.length}` : ""}. <button type="button" class="link-btn" data-net="stop">Stop</button></p>
      </div>`;
  } else {
    const how = snap?.cancelled ? "Search stopped" : "Search finished";
    head = snap?.error ? `<p class="form-error">Search failed: ${esc(snap.error)}</p>`
      : `<p class="note">${how}: ${list.length ? `found ${list.length} ${esc(what)}` : `no ${esc(what)} found. Check the printer is on and on the same network, or enter it yourself`}.
         <button type="button" class="link-btn" data-net="start">Search again</button></p>`;
  }
  const rows = list.map((p) => {
    const supported = p.driver !== "elegoo.unsupported";
    const can = !p.added_id && supported;
    const name = p.name || `${p.model || "Printer"} at ${p.host}`;
    const checked = can && !net.unchecked.has(p.host);
    return `<li class="${can ? "" : "off"}" data-host="${esc(p.host)}">
      <input type="checkbox" data-pick="${esc(p.host)}" ${checked ? "checked" : ""} ${can ? "" : "disabled"} aria-label="Add ${esc(name)}">
      <span><b>${esc(name)}</b><br><span class="meta">${esc([p.model, p.host, p.firmware ? `firmware ${p.firmware}` : ""].filter(Boolean).join(", "))}</span>${p.note ? `<br><span class="meta ${p.lan_mode === false && !p.rinkhals ? "warn" : ""}">${esc(p.note)}</span>` : ""}</span>
      <span class="tag ${p.added_id ? "added" : ""}">${p.added_id ? "Added" : supported ? "Not added" : "Not supported yet"}</span>
    </li>`;
  }).join("");
  const html = head + (rows ? `<ul class="pick-list">${rows}</ul>` : "");
  if (box.childNodes.length) morph(box, html); else box.innerHTML = html;
  const n = box.querySelectorAll("[data-pick]:checked").length;
  sub.disabled = n === 0;
  sub.textContent = n === 0 ? "Add selected printers" : n === 1 ? "Add 1 printer" : `Add ${n} printers`;
}

async function netPoll() {
  clearTimeout(net.timer);
  if (net.phase !== "running") return;
  try { net.snap = await api("GET", "/api/discover/network"); }
  catch (err) { net.phase = "done"; net.snap = { error: err.message, found: [] }; }
  if (net.snap?.done) net.phase = "done";
  if (addMode() === "network") renderNetworkPicker();
  if (net.phase === "running") net.timer = setTimeout(netPoll, 400);
}

async function netStart() {
  net.phase = "running"; net.snap = null; net.unchecked.clear();
  renderNetworkPicker();
  try { await api("POST", "/api/discover/network"); }
  catch (err) { net.phase = "done"; net.snap = { error: err.message, found: [] }; renderNetworkPicker(); return; }
  netPoll();
}

function netReset() {
  clearTimeout(net.timer);
  if (net.phase === "running") api("DELETE", "/api/discover/network").catch(() => {});
  net.phase = "idle"; net.snap = null; net.unchecked.clear();
  $("#addNetwork").innerHTML = "";
}

function setupNetworkPicker() {
  const box = $("#addNetwork");
  box.addEventListener("click", (e) => {
    const b = e.target.closest("[data-net]");
    if (!b) return;
    if (b.dataset.net === "start") netStart();
    if (b.dataset.net === "stop") api("DELETE", "/api/discover/network").catch(() => {});
  });
  box.addEventListener("change", (e) => {
    const c = e.target.closest("[data-pick]");
    if (!c) return;
    if (c.checked) net.unchecked.delete(c.dataset.pick); else net.unchecked.add(c.dataset.pick);
    renderNetworkPicker();
  });
}

async function submitNetworkAdd() {
  const box = $("#addNetwork");
  const byHost = Object.fromEntries((net.snap?.found || []).map((p) => [p.host, p]));
  const picks = [...box.querySelectorAll("[data-pick]:checked")].map((c) => byHost[c.dataset.pick]).filter(Boolean);
  if (!picks.length) return;
  $("#addSubmit").disabled = true;
  const failed = [];
  for (const p of picks) {
    try {
      await api("POST", "/api/printers", { driver: p.driver, name: p.name || null, host: p.host, serial: p.serial || null,
        settings: p.port && p.port !== 80 ? { port: p.port } : {}, secrets: {}, location: $("#addLoc").value || null });
    } catch (err) { failed.push([p, err.message]); }
  }
  if (!failed.length) { $("#addDlg").close(); return; }
  try { const snap = await api("GET", "/api/discover/network"); if (snap.started) net.snap = snap; } catch (_) { /* keep old */ }
  renderNetworkPicker();
  for (const [p, msg] of failed) {
    const li = box.querySelector(`li[data-host="${CSS.escape(p.host)}"]`);
    if (li) li.insertAdjacentHTML("beforeend", `<span class="err">${esc(msg)}</span>`);
  }
  $("#addError").textContent = `${picks.length - failed.length} added, ${failed.length} not added`;
}

async function renderAccountPicker() {
  const box = $("#addAccount");
  const sub = $("#addSubmit");
  sub.textContent = "Add selected printers";
  sub.disabled = true;
  const a = state.account;
  if (!a || !a.linked || a.state !== "linked") { renderAccount(undefined, undefined, box, renderAccountPicker); return; }
  box.innerHTML = `<p class="note">Loading the printers on ${esc(a.email)}…</p>`;
  let list;
  try { list = await api("GET", "/api/bambu-account/printers"); }
  catch (err) {
    box.innerHTML = `<p class="form-error">${esc(err.message)}</p>`;
    await loadAccount();
    if (state.account?.state !== "linked") renderAccount(undefined, err.message, box, renderAccountPicker);
    return;
  }
  state.accountPrinters = list;
  const rows = list.map((p) => {
    const can = p.supported && !p.added_id;
    const tag = p.added_id ? `<span class="tag added">Added</span>` : !p.supported ? `<span class="tag">Not supported yet</span>` : `<span class="tag">Not added</span>`;
    const ip = p.host ? esc(p.host) : can ? `<input data-ip="${esc(p.serial)}" placeholder="IP address" aria-label="IP address for ${esc(p.name)}">` : "";
    return `<li class="${can ? "" : "off"}" data-serial="${esc(p.serial)}">
      <input type="checkbox" data-pick="${esc(p.serial)}" ${can ? "checked" : "disabled"} aria-label="Add ${esc(p.name)}">
      <span><b>${esc(p.name)}</b><br><span class="meta">${[esc(p.model || ""), can && !p.host ? `IP not heard on the network yet ${ip}` : ip, p.online === false ? "offline" : ""].filter(Boolean).join(", ")}</span></span>
      ${tag}
    </li>`;
  }).join("");
  box.innerHTML = list.length ? `
    <p class="note">Printers on ${esc(a.email)}. Names and access codes come from the account; IP addresses from the printers' own network announcements.</p>
    <ul class="pick-list">${rows}</ul>
    <button type="button" class="link-btn" data-refresh>Look again</button>`
    : `<p class="note">No printers are bound to ${esc(a.email)}.</p>`;
  box.querySelector("[data-refresh]")?.addEventListener("click", renderAccountPicker);
  const update = () => {
    const n = box.querySelectorAll("[data-pick]:checked").length;
    sub.disabled = n === 0;
    sub.textContent = n === 1 ? "Add 1 printer" : `Add ${n} printers`;
  };
  box.querySelectorAll("[data-pick]").forEach((c) => c.addEventListener("change", update));
  update();
}

async function submitAccountImport() {
  const box = $("#addAccount");
  const picks = [...box.querySelectorAll("[data-pick]:checked")].map((c) => {
    const ip = box.querySelector(`[data-ip="${CSS.escape(c.dataset.pick)}"]`);
    return { serial: c.dataset.pick, host: ip ? ip.value.trim() || null : null };
  });
  if (!picks.length) return;
  $("#addSubmit").disabled = true;
  try {
    const res = await api("POST", "/api/bambu-account/printers", { printers: picks, location: $("#addLoc").value || null });
    const failed = res.filter((r) => r.error);
    if (!failed.length) { $("#addDlg").close(); return; }
    await renderAccountPicker();
    for (const f of failed) {
      const li = box.querySelector(`li[data-serial="${CSS.escape(f.serial)}"]`);
      if (li) li.insertAdjacentHTML("beforeend", `<span class="err">${esc(f.error)}</span>`);
    }
    $("#addError").textContent = `${res.length - failed.length} added, ${failed.length} not added`;
  } catch (err) {
    $("#addError").textContent = err.message;
    $("#addSubmit").disabled = false;
  }
}

// Printer notes page per driver family (cameras, quirks, what each printer can report)
const DOCS = "https://github.com/pomeroyfamily/pf-printfloor/blob/main/docs/printers/";
const PRINTER_DOCS = { bambu: "bambu-lab.md", snapmaker: "snapmaker-u1.md", elegoo: "elegoo-centauri-carbon.md",
                       klipper: "klipper.md", sovol: "sovol-m1d.md" };
function printerDocs(driver) {
  const f = PRINTER_DOCS[(driver || "").split(".")[0]];
  return f ? DOCS + f : null;
}
function renderAddHelp() {
  const url = printerDocs($("#addModel").value);
  $("#addHelp").hidden = !url;
  if (url) $("#addHelp").innerHTML = `Setup tips, camera and what this printer can report:
    <a href="${esc(url)}" target="_blank" rel="noopener">${esc($("#addMaker").value)} notes</a>`;
}

function fillModels() {
  const maker = state.catalog.find((m) => m.maker === $("#addMaker").value);
  $("#addModel").innerHTML = (maker?.models || []).map((m) =>
    `<option value="${esc(m.driver)}" ${m.available ? "" : "disabled"}>${esc(m.model)}${m.available ? "" : " (coming soon)"}</option>`).join("");
  const first = maker?.models.find((m) => m.available);
  if (first) $("#addModel").value = first.driver;
  renderAddHelp();
  fillFields();
  renderHow();
  applyAddMode();
}

function currentModel() {
  for (const m of state.catalog) for (const mo of m.models) if (mo.driver === $("#addModel").value) return mo;
  return null;
}

function fillFields() {
  const mo = currentModel();
  $("#addFields").innerHTML = (mo?.fields || []).map((f) => `
    <label class="field">
      <span>${esc(f.label)}${f.required ? "" : " (optional)"}</span>
      <input name="${esc(f.key)}" data-kind="${esc(f.kind)}" ${f.kind === "secret" ? 'type="password" autocomplete="off"' : f.kind === "int" ? 'type="number"' : ""}
             ${f.required ? "required" : ""} value="${f.default != null ? esc(f.default) : ""}">
      ${f.help ? `<small>${esc(f.help)}</small>` : ""}
    </label>`).join("");
  if (addMode() === "manual") $("#addSubmit").disabled = !mo || !mo.available;
}

function fillLocSelect() {
  const sel = $("#addLoc");
  sel.innerHTML = locItems().map((l) => `<option value="${esc(l.id)}">${esc(l.name)}</option>`).join("");
  sel.value = state.layout.locations.default || "";
  $("#addLocField").hidden = !locItems().length;
}
async function openAdd() {
  fillLocSelect();
  if (!state.catalog.length) state.catalog = await api("GET", "/api/catalog");
  const makers = state.catalog.filter((m) => m.models.some((x) => x.available)).concat(state.catalog.filter((m) => !m.models.some((x) => x.available)));
  $("#addMaker").innerHTML = makers.map((m) => `<option ${m.models.some((x) => x.available) ? "" : "disabled"}>${esc(m.maker)}</option>`).join("");
  // Open on the last maker used here, else Bambu Lab (the most common), never on an experimental one by accident
  const ok = (name) => makers.some((m) => m.maker === name && m.models.some((x) => x.available));
  let last = null; try { last = localStorage.getItem("addMaker"); } catch { /* storage off */ }
  $("#addMaker").value = ok(last) ? last : ok("Bambu Lab") ? "Bambu Lab" : makers[0]?.maker;
  fillModels();
  $("#addName").value = "";
  $("#addError").textContent = "";
  $("#addDlg").showModal();
}

// ---------------------------------------------------------------- Anycubic cloud (unofficial, bring your own)
// The cloud only accepts Anycubic Slicer Next's own app values, TLS certificate and an account token. PrintFloor ships
// none of them: the person pastes their own after reading the risks. Secrets go to the server and never come back.
const AC_FIELDS = [
  ["email", "Anycubic account email", "text"], ["token", "Slicer Next token", "secret"],
  ["app_id", "App ID", "text"], ["app_version", "App version", "text"], ["app_secret", "App secret", "secret"],
  ["ca_pem", "CA certificate (PEM)", "pem"], ["cert_pem", "Client certificate (PEM)", "pem"],
  ["key_pem", "Client private key (PEM)", "pempriv"]];
const AC_RISKS = `<div class="note warn"><b>Unofficial, at your own risk.</b><ul class="risk-list">
  <li>Anycubic has no public API. This uses the same requests as Anycubic Slicer Next, with <b>your own</b> copy of its values and certificate. Copying them out of Slicer Next may be against Anycubic's terms.</li>
  <li>Anycubic can change or revoke them at any time; then this stops working.</li>
  <li>Your account token is stored on this PrintFloor server (never shown again). Anyone with access to the server's data could use it.</li>
  <li>Read-only: status only. No pause, stop or camera this way. For control, use LAN Mode or Rinkhals.</li>
  <li>Not yet tested on a real printer.</li></ul>
  <a href="https://github.com/pomeroyfamily/pf-printfloor/blob/main/docs/printers/anycubic.md#anycubic-cloud" target="_blank" rel="noopener">Read more</a></div>`;

async function renderCloudPicker(err) {
  const box = $("#addCloud");
  const sub = $("#addSubmit");
  sub.textContent = "Add selected printers";
  sub.disabled = true;
  let v;
  try { v = await api("GET", "/api/anycubic/cloud"); } catch (e) { box.innerHTML = `<p class="form-error">${esc(e.message)}</p>`; return; }
  if (!v.configured || err === "edit") {
    box.innerHTML = AC_RISKS + `<div id="acForm">
      ${AC_FIELDS.map(([k, label, kind]) => kind.startsWith("pem")
        ? `<label class="field"><span>${esc(label)}</span><textarea name="${k}" rows="3" spellcheck="false" autocomplete="off" placeholder="${v.set?.[k] ? "Saved. Paste a new one to replace it." : "-----BEGIN ..."}"></textarea></label>`
        : `<label class="field"><span>${esc(label)}</span><input name="${k}" type="${kind === "secret" ? "password" : "text"}" autocomplete="off" spellcheck="false" value="${kind === "text" && k === "email" ? esc(v.email || "") : ""}" placeholder="${v.set?.[k] && kind !== "text" ? "Saved. Type a new one to replace it." : ""}"></label>`).join("")}
      <label class="chk-cb"><input type="checkbox" name="accepted_risks" ${v.accepted_risks ? "checked" : ""}> I've read the risks above</label>
      <p class="form-error" id="acError" role="alert">${err && err !== "edit" ? esc(err) : ""}</p>
      <div class="row-actions"><button class="btn primary" type="button" data-ac="save">Save</button>
        ${v.configured ? `<button class="btn" type="button" data-ac="cancel">Cancel</button>` : ""}</div></div>`;
    box.querySelector("[data-ac=cancel]")?.addEventListener("click", () => renderCloudPicker());
    box.querySelector("[data-ac=save]").addEventListener("click", async () => {      // inside Add printer's own form
      const f = box.querySelector("#acForm");
      const val = (k) => f.querySelector(`[name="${k}"]`);
      const body = { accepted_risks: val("accepted_risks").checked };
      for (const [k] of AC_FIELDS) body[k] = val(k).value;
      try { await api("PUT", "/api/anycubic/cloud", body); renderCloudPicker(); }
      catch (e2) { $("#acError").textContent = e2.message; }
    });
    return;
  }
  box.innerHTML = `<p class="note">Loading the printers on ${esc(v.email)}…</p>`;
  let list;
  try { list = await api("GET", "/api/anycubic/cloud/printers"); }
  catch (e) {
    box.innerHTML = `<p class="form-error">${esc(e.message)}</p>
      <div class="row-actions"><button type="button" class="btn" data-ac="edit">Change the cloud login</button>
      <button type="button" class="btn" data-ac="forget">Remove it</button></div>`;
    wireCloudButtons(box);
    return;
  }
  state.cloudPrinters = list;
  const rows = list.map((p) => {
    const can = !p.added_id;
    return `<li class="${can ? "" : "off"}"><input type="checkbox" data-ac-pick="${esc(p.key)}" ${can ? "checked" : "disabled"} aria-label="Add ${esc(p.name)}">
      <span><b>${esc(p.name)}</b><br><span class="meta">${esc(p.model || "")}, read-only through the cloud</span></span>
      <span class="tag ${p.added_id ? "added" : ""}">${p.added_id ? "Added" : "Not added"}</span></li>`;
  }).join("");
  box.innerHTML = (list.length ? `<p class="note">Printers on ${esc(v.email)} (Anycubic cloud, read-only).</p><ul class="pick-list">${rows}</ul>`
    : `<p class="note">No printers on ${esc(v.email)}.</p>`) +
    `<div class="row-actions"><button type="button" class="link-btn" data-ac="edit">Change the cloud login</button>
     <button type="button" class="link-btn" data-ac="forget">Remove the cloud login</button></div>`;
  wireCloudButtons(box);
  const update = () => {
    const n = box.querySelectorAll("[data-ac-pick]:checked").length;
    sub.disabled = n === 0;
    sub.textContent = n === 1 ? "Add 1 printer" : `Add ${n} printers`;
  };
  box.querySelectorAll("[data-ac-pick]").forEach((c) => c.addEventListener("change", update));
  update();
}
function wireCloudButtons(box) {
  box.querySelector("[data-ac=edit]")?.addEventListener("click", () => renderCloudPicker("edit"));
  box.querySelector("[data-ac=forget]")?.addEventListener("click", async () => {
    try { await api("DELETE", "/api/anycubic/cloud"); } catch (_) { /* shown on the next render */ }
    renderCloudPicker();
  });
}
async function submitCloudAdd() {
  const byKey = Object.fromEntries((state.cloudPrinters || []).map((p) => [p.key, p]));
  const picks = [...$("#addCloud").querySelectorAll("[data-ac-pick]:checked")].map((c) => byKey[c.dataset.acPick]).filter(Boolean);
  if (!picks.length) return;
  $("#addSubmit").disabled = true;
  const failed = [];
  for (const p of picks) {
    try {
      await api("POST", "/api/printers", { driver: p.driver, name: p.name || null, host: "cloud", serial: null,
        settings: { connection: "cloud", cloud_key: p.key, cloud_model: p.model_id }, secrets: {}, location: $("#addLoc").value || null });
    } catch (err) { failed.push(`${p.name}: ${err.message}`); }
  }
  if (!failed.length) { $("#addDlg").close(); return; }
  $("#addError").textContent = failed.join("; ");
  renderCloudPicker();
}

async function submitAdd(e) {
  e.preventDefault();
  if (addMode() === "cloud") { submitCloudAdd(); return; }
  if (addMode() === "account") { submitAccountImport(); return; }
  if (addMode() === "network") { submitNetworkAdd(); return; }
  const mo = currentModel();
  const body = { driver: mo.driver, name: $("#addName").value.trim() || null, host: "", serial: null, settings: {}, secrets: {},
    location: $("#addLoc").value || null };
  const missing = [];
  for (const inp of $("#addFields").querySelectorAll("input")) {
    const v = inp.value.trim();
    const f = mo.fields.find((x) => x.key === inp.name);
    if (f.required && !v) missing.push(f.label);
    if (!v) continue;
    if (f.key === "host") body.host = v;
    else if (f.key === "serial") body.serial = v;
    else if (f.kind === "secret") body.secrets[f.key] = v;
    else body.settings[f.key] = f.kind === "int" ? Number(v) : v;
  }
  if (missing.length) { $("#addError").textContent = `Fill in: ${missing.join(", ")}`; return; }
  $("#addSubmit").disabled = true;
  try {
    await api("POST", "/api/printers", body);
    $("#addDlg").close();
  } catch (err) {
    $("#addError").textContent = err.message;
  } finally {
    $("#addSubmit").disabled = false;
  }
}

// ---------------------------------------------------------------- Bambu account
async function loadAccount() {
  try { state.account = await api("GET", "/api/bambu-account"); } catch (_) { state.account = null; }
  const a = state.account;
  const color = !a?.linked ? "var(--idle)" : a.state === "linked" ? "var(--done)" : "var(--paused)";
  const note = !a?.linked ? "Not linked" : a.state === "linked" ? "Linked" : "Sign in again";
  $("#accountNote").innerHTML = `<span class="dot" style="background:${color}"></span> ${esc(note)}`;
  $("#settingsDot").hidden = !(a?.linked && a.state !== "linked");      // needs attention
  $("#railDot").hidden = $("#settingsDot").hidden;
  $("#settingsBtn").title = $("#settingsDot").hidden ? "Settings" : "Settings: Bambu account needs you to sign in again";
  if ($("#accountDlg").open && !$("#accountBody").querySelector("[data-codeform]")) renderAccount();
  if (state.detailsId) renderDetails();
}

function renderAccount(step, msg, box = $("#accountBody"), onDone = null) {
  const a = state.account || {};
  const intro = box.id === "accountBody"
    ? `<p class="note">Optional. With your Bambu account linked, each card shows the job's cover image for prints sent through Bambu cloud, and you can add printers from the account. Without it, the preview is read from the printer. Best effort, no promises.</p>`
    : `<p class="note">Sign in to list the printers on your Bambu account. Your password is used once and not saved.</p>`;
  const done = async () => { await loadAccount(); if (onDone) onDone(); else renderAccount(undefined, undefined, box); };
  if (step === "email_code" || step === "tfa") {
    box.innerHTML = `
      <p>${step === "tfa" ? "Enter the 6-digit code from your authenticator app." : "Bambu emailed you a 6-digit code. Enter it here."}</p>
      <div class="modal-body" style="padding:0" data-codeform>
        <label class="field"><span>Code</span><input name="code" inputmode="numeric" autocomplete="one-time-code" maxlength="8"></label>
        <p class="form-error" role="alert">${esc(msg || "")}</p>
        <div class="row-actions"><button class="btn primary" type="button" data-go>Sign in</button></div>
      </div>`;
    const inp = box.querySelector("input[name=code]");
    inp.focus();
    const go = async () => {
      try { await api("POST", "/api/bambu-account/code", { code: inp.value.trim() }); await done(); }
      catch (err) { renderAccount(step, err.message, box, onDone); }
    };
    box.querySelector("[data-go]").addEventListener("click", go);
    inp.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); go(); } });
    return;
  }
  if (box.id === "accountBody" && a.linked && a.state === "linked") {
    box.innerHTML = `${intro}${kv([["Linked account", esc(a.email)]])}
      <div class="modal-foot" style="padding:4px 0 16px"><button class="btn danger" type="button" id="unlinkBtn">Unlink account</button></div>`;
    $("#unlinkBtn").addEventListener("click", async () => { await api("DELETE", "/api/bambu-account"); await loadAccount(); renderAccount(); });
    return;
  }
  box.innerHTML = `${intro}
    ${a.linked && a.state !== "linked" ? `<p class="note warn">Bambu stopped accepting the saved sign-in for ${esc(a.email)}. Sign in again.</p>` : ""}
    <div class="modal-body" style="padding:0">
      <label class="field"><span>Email</span><input name="email" type="email" autocomplete="username" value="${esc(a.email || "")}"></label>
      <label class="field"><span>Password</span><input name="password" type="password" autocomplete="current-password"><small>Used once to sign in. Not saved.</small></label>
      <label class="field"><span>Region</span><select name="region"><option value="global">Global</option><option value="china">China</option></select></label>
      <p class="form-error" role="alert">${esc(msg || "")}</p>
      <div class="row-actions"><button class="btn primary" type="button" data-go>Sign in</button></div>
    </div>`;
  const q = (n) => box.querySelector(`[name=${n}]`);
  const btn = box.querySelector("[data-go]");
  const go = async () => {
    if (!q("email").value.trim() || !q("password").value) { renderAccount(undefined, "Enter your email and password", box, onDone); return; }
    btn.disabled = true;
    try {
      const r = await api("POST", "/api/bambu-account/login", { email: q("email").value.trim(), password: q("password").value, region: q("region").value });
      if (r.step === "done") await done(); else renderAccount(r.step, undefined, box, onDone);
    } catch (err) { renderAccount(undefined, err.message, box, onDone); }
  };
  btn.addEventListener("click", go);
  for (const n of ["email", "password"]) q(n).addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); go(); } });
}

// ---------------------------------------------------------------- AI connector (read-only MCP)
const CONNECTOR_GUIDE = "https://github.com/pomeroyfamily/pf-printfloor/blob/main/docs/ai-connector.md";
const conn = { view: null, token: null, armed: null, msg: "" };
function copyField(label, value, id) {
  return `<div class="field"><span id="${id}L">${esc(label)}</span>
    <div class="copy-row"><input id="${id}" aria-labelledby="${id}L" readonly value="${esc(value)}" spellcheck="false">
    <button type="button" class="btn" data-copy="${id}">Copy</button></div></div>`;
}
function renderConnector() {
  const v = conn.view, box = $("#connectorBody");
  const base = `${location.origin}/mcp`;
  const foot = `<p class="note help-foot">Adding it to Claude, ChatGPT and other AI apps, and letting it past Cloudflare Access:
    <a href="${CONNECTOR_GUIDE}" target="_blank" rel="noopener">AI connector guide</a></p>`;
  const intro = `<p class="note">Lets an AI assistant that supports MCP connectors (Claude, ChatGPT and others) look at this dashboard: printer status, job history, print stats and camera snapshots. Read-only: it can't switch plugs, change settings or control printers.</p>`;
  const err = conn.msg ? `<p class="form-error" role="alert">${esc(conn.msg)}</p>` : "";
  if (!v) { box.innerHTML = `${intro}<p class="note">Loading…</p>`; return; }
  if (!v.enabled) {
    box.innerHTML = `${intro}
      <div class="row-actions"><button type="button" class="btn primary" data-conn="on">Turn on</button></div>${err}${foot}`;
    return;
  }
  const arm = (k, label, armedLabel, cls = "") =>
    `<button type="button" class="btn ${cls}${conn.armed === k ? " armed" : ""}" data-conn="${k}">${conn.armed === k ? armedLabel : label}</button>`;
  const main = conn.token
    ? `${copyField("Connector URL", `${base}/${conn.token}`, "connUrl")}
       <p class="note warn">Copy it now: the token in it isn't shown again. Lost it? Make a new token.</p>
       <p class="note">Add it as a custom connector (MCP server) in your AI app; the guide below has the steps for Claude, ChatGPT and others. Anyone with the URL can see your printers, so treat it like a password.</p>
       <details class="conn-alt"><summary>Using a request header instead</summary>
         <p class="note">If your AI app lets you set <b>request headers</b> for the connector, you can keep the token out of the URL: use <code>${esc(base)}</code> as the URL and add the header <code>Authorization</code> with the value <code>Bearer</code> followed by a space and the token.</p>
         ${copyField("Token", conn.token, "connToken")}
       </details>`
    : kv([["Connector URL", `<code>${esc(base)}/…${esc(v.hint)}</code>`],
          ["Created", esc(fmtWhen(v.created_at && v.created_at * 1000))],
          ["Last used", v.last_used_at ? esc(fmtWhen(v.last_used_at * 1000)) : "never"]]);
  box.innerHTML = `${intro}${main}
    <div class="row-actions">
      ${arm("rotate", "New token", "Old one stops working. Make a new one?")}
      ${arm("off", "Turn off", "Turn off and delete the token?", "danger")}
    </div>${err}${foot}`;
}
async function loadConnector() {
  try { conn.view = await api("GET", "/api/connector"); conn.msg = ""; }
  catch (err) { conn.msg = err.message; }
  renderConnector();
}
function setupConnector() {
  $("#connectorBtn").addEventListener("click", () => {
    Object.assign(conn, { token: null, armed: null, msg: "" });
    renderConnector(); $("#connectorDlg").showModal(); loadConnector();
  });
  $("#connectorDlg").addEventListener("close", () => { conn.token = null; conn.armed = null; });
  $("#connectorBody").addEventListener("click", async (e) => {
    const cp = e.target.closest("[data-copy]");
    if (cp) {
      const inp = $("#" + cp.dataset.copy);
      inp.select();
      try { await navigator.clipboard.writeText(inp.value); cp.textContent = "Copied"; }
      catch { document.execCommand?.("copy"); cp.textContent = "Copied"; }
      setTimeout(() => { cp.textContent = "Copy"; }, 1500);
      return;
    }
    const b = e.target.closest("[data-conn]");
    if (!b) return;
    const k = b.dataset.conn;
    if ((k === "rotate" || k === "off") && conn.armed !== k) { conn.armed = k; renderConnector(); return; }
    conn.armed = null; conn.msg = "";
    try {
      if (k === "off") { await api("DELETE", "/api/connector"); conn.token = null; conn.view = { enabled: false }; }
      else { const r = await api("POST", "/api/connector"); conn.token = r.token; conn.view = r; }
    } catch (err) { conn.msg = err.message; }
    renderConnector();
  });
}

// ---------------------------------------------------------------- live updates
const LIVE_SILENT_MS = 35000;   // the server sends at least a ping every 15 s
let liveES = null, liveLast = 0, liveDataAt = 0, liveOk = true;
// Not connected to the dashboard server: everything on screen is old. Grey it out and say since when, so it's never
// mistaken for live status.
function setLive(ok) {
  liveOk = ok;
  renderLiveRead();
  document.body.classList.toggle("stale", !ok);
  $("#liveBanner").hidden = ok;
  if (!ok) {
    $("#liveBanner").textContent = liveDataAt
      ? `Not connected to the dashboard server. Showing status from ${new Date(liveDataAt).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}. Reconnecting…`
      : "Not connected to the dashboard server. Reconnecting…";
  }
}
function reconnect() { if (liveES) liveES.close(); connect(); }
setInterval(() => {               // a stream that went quiet (sleep, Wi-Fi drop, dropped by the server): start over
  if (liveES && Date.now() - liveLast > LIVE_SILENT_MS) { setLive(false); reconnect(); }
  renderLiveRead();
}, 5000);
// Top-right readout: "Live" while connected, otherwise how old the screen is.
function agoText(ms) {
  const s = Math.round(ms / 1000);
  if (s < 60) return "just now";
  const m = Math.round(s / 60);
  return m < 60 ? `${m}m ago` : `${Math.round(m / 60)}h ago`;
}
function renderLiveRead() {
  const el = $("#liveRead");
  el.classList.toggle("on", liveOk && !!liveDataAt);
  el.classList.toggle("off", !liveOk);
  $("#liveText").textContent = liveOk ? (liveDataAt ? "Live" : "Connecting…") : (liveDataAt ? `Updated ${agoText(Date.now() - liveDataAt)}` : "Not connected");
}
$("#liveRead").addEventListener("dblclick", () => location.reload());
$("#liveRead").addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); location.reload(); } });
// Back after a while: the stream may be dead. Fetch the current status now rather than waiting for the reconnect,
// so the screen is right within one request. Grey out only if the server can't be reached.
let catchingUp = false;
async function catchUp() {
  if (catchingUp) return;
  catchingUp = true;
  reconnect();
  try {
    const [printers, layout] = await Promise.all([api("GET", "/api/printers"), api("GET", "/api/layout")]);
    applyPrinters(printers, layout);
    liveDataAt = Date.now();
    if (!liveOk) setLive(true);
  } catch { setLive(false); }
  finally { catchingUp = false; renderLiveRead(); }
}
addEventListener("offline", () => setLive(false));
addEventListener("online", catchUp);
addEventListener("pageshow", (e) => { if (e.persisted) catchUp(); });   // back/forward cache
document.addEventListener("visibilitychange", () => {   // woke up / tab shown again after a while: check right away
  if (document.visibilityState === "visible" && Date.now() - liveLast > 20000) catchUp();
});
function applyPrinters(printers, layout) {
  if (layout) { state.layout = layout; applyLayout(); }
  state.printers = printers; renderAll();
  if (!$("#addDlg").open) fillLocSelect();
  loadTags();
  openLinkedPrinter();
}
// A link from an alert (/?printer=<id>) opens that printer's Details, once, and tidies the address bar.
let linkedPrinter = new URLSearchParams(location.search).get("printer");
function openLinkedPrinter() {
  if (!linkedPrinter) return;
  const id = linkedPrinter;
  linkedPrinter = null;
  const u = new URL(location.href);
  u.searchParams.delete("printer");
  history.replaceState(null, "", u.pathname + u.search + u.hash);
  if (state.printers.some((p) => p.id === id)) openDetails(id);
}
function connect() {
  const es = pfLive("/api/events");
  liveES = es; liveLast = Date.now();
  es.onopen = () => { liveLast = Date.now(); };
  es.onerror = () => setLive(false);
  es.onmessage = (m) => {
    const first = !liveDataAt;
    liveLast = liveDataAt = Date.now();
    if (!liveOk) setLive(true); else if (first) renderLiveRead();
    const ev = JSON.parse(m.data);
    if (ev.type === "ping") return;
    if (ev.type === "printers") applyPrinters(ev.printers, ev.layout);
    else if (ev.type === "status") {
      const p = state.printers.find((x) => x.id === ev.id);
      if (!p) return;
      p.status = ev.status;
      const el = $(`#grid [data-id="${CSS.escape(p.id)}"]`);
      if (el && !el.classList.contains("dragging")) renderCard(p, el);
      if (state.sort !== "manual" || gb() === "status") applyOrder();   // grouped by status: may change lane
      renderSummary();
      if (state.overlayId === p.id) overlayCard();
      if (state.detailsId === p.id && !typingInDetails()) renderDetails();
      else renderCtl(p.id);
      if ($("#camDlg").open && $("#camDlg").dataset.for === p.id) renderCtl(p.id);
    } else if (ev.type === "account") loadAccount();
    else if (ev.type === "job") {
      if (state.detailsId === ev.printer_id) loadUsage(ev.printer_id);
      if ($("#historyDlg").open) loadHistory(true);
    }
  };
}

// ---------------------------------------------------------------- wiring
document.addEventListener("click", (e) => {
  if (e.target.closest("[data-close]")) e.target.closest("dialog")?.close();
  const d = e.target.closest("[data-details]");
  if (d) openDetails(d.closest(".card")?.dataset.id || d.closest("dialog")?.dataset.id);
  const wy = e.target.closest("[data-why]");
  if (wy) openWhy(wy.closest(".card").dataset.id);
  const cb = e.target.closest("[data-camera]");
  if (cb) openCamera(cb.closest(".card").dataset.id);
  const pb = e.target.closest("[data-power-open]");
  if (pb) openPower(pb.closest(".card").dataset.id);
  const sb = e.target.closest("[data-screen]");
  if (sb) openScreen(sb.closest(".card").dataset.id);
  if (e.target.closest("[data-open-add]")) openAdd();
});
for (const dlg of document.querySelectorAll("dialog")) {
  // Forms you fill in (New, Edit, Queue settings) close only with Cancel / Save / ✕: not by clicking outside or Esc
  if (dlg.hasAttribute("data-sticky")) {
    dlg.addEventListener("cancel", (e) => e.preventDefault());
    continue;
  }
  dlg.addEventListener("click", (e) => { if (e.target === dlg) dlg.close(); });   // click on backdrop
}
$("#detailsDlg").addEventListener("close", () => { state.detailsId = null; });
$("#addBtn").addEventListener("click", openAdd);
$("#sideAdd").addEventListener("click", openAdd);
$("#railAdd").addEventListener("click", openAdd);
// The rail's gear opens the sidebar (pointer over it / tap) and then its Settings menu
$("#railSettings").addEventListener("click", () => setTimeout(() => $("#settingsBtn").click(), 0));
$("#addMaker").addEventListener("change", () => { try { localStorage.setItem("addMaker", $("#addMaker").value); } catch { /* storage off */ } fillModels(); });
$("#addModel").addEventListener("change", () => { renderAddHelp(); fillFields(); });
$("#addHow").addEventListener("change", applyAddMode);
$("#addForm").addEventListener("submit", submitAdd);
$("#accountBtn").addEventListener("click", () => { renderAccount(); $("#accountDlg").showModal(); });
$("#addDlg").addEventListener("close", () => { $("#addAccount").innerHTML = ""; netReset(); });
setInterval(() => { if (state.printers.some((p) => p.autocycle?.enabled || seenText(p) || p.status?.booted_at)) renderAll(); }, 30000);   // countdowns, "today" -> weekday

function overlayCard() {
  const p = state.printers.find((x) => x.id === state.overlayId);
  const dlg = $("#cardDlg");
  if (!p) { if (dlg.open) dlg.close(); return; }
  const el = $("#overlayCard");
  el.className = "card in-overlay";
  el.dataset.id = p.id;
  el.dataset.state = p.status?.state || "unknown";
  el.dataset.conn = p.status?.connection || "connecting";
  el.setAttribute("aria-label", p.name);
  const html = cardHTML(p, true);
  if (el.childNodes.length && el.dataset.for === p.id) morph(el, html); else { el.innerHTML = html; el.dataset.for = p.id; }
}

function applyView() {
  document.body.dataset.view = state.view;
  document.querySelectorAll(".seg [data-view]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.view === state.view)));
}
document.querySelector(".size-seg").addEventListener("click", (e) => {
  const b = e.target.closest("[data-view]");
  if (!b) return;
  if (wall.on) setWall(false);                     // a card size from the camera wall goes back to the cards
  if (b.dataset.view !== state.view) { state.view = b.dataset.view; saveView(); applyView(); renderAll(); }
  syncMode();
});
$("#grid").addEventListener("click", async (e) => {
  const cb = e.target.closest("[data-cycle]");
  if (!cb) return;
  try { await api("POST", `/api/printers/${cb.closest(".card").dataset.id}/autocycle/${cb.dataset.cycle}`); }
  catch (err) { console.warn(err); }
});
$("#grid").addEventListener("click", (e) => {        // lanes view: a click on the card (not a button) opens Details
  const c = e.target.closest(".card.ln");
  if (c && !e.target.closest("button, a, input, select")) openDetails(c.dataset.id);
});
$("#grid").addEventListener("click", (e) => {
  const b = e.target.closest("[data-size=expand]");
  if (!b) return;
  state.overlayId = b.closest(".card").dataset.id;
  $("#overlayCard").innerHTML = "";
  overlayCard();
  $("#cardDlg").showModal();
});
$("#cardDlg").addEventListener("click", (e) => {
  if (e.target.closest("[data-overlay-close]")) $("#cardDlg").close();   // Details: global handler opens it on top
});
$("#cardDlg").addEventListener("close", () => { state.overlayId = null; });
$("#camDlg").addEventListener("close", () => { setCamFull(false); closeCameraStream(); });
// Full screen: the real thing where the browser allows it (desktop, iPad), otherwise the popup fills the window
// (iPhone Safari only allows full screen for <video>).
function camFullNow() { return $("#camDlg").classList.contains("full"); }
// ---------------------------------------------------------------- U1 Remote Screen (through the dashboard)
// The picture is polled (the printer answers 304 when nothing changed); taps, drags and swipes are sent as
// down / move / up in the screen's own pixels, like the printer's own Remote Screen page does.
const scr = { id: null, timer: null, etag: null, url: null, busy: false, down: false, lastMove: 0, fails: 0 };
const SCREEN_POLL_MS = 500;
function openScreen(id) {
  const p = state.printers.find((x) => x.id === id);
  if (!p?.status?.screen_url) return;
  Object.assign(scr, { id, etag: null, fails: 0, down: false });
  $("#screenTitle").textContent = p.name;
  $("#screenDirect").href = p.status.screen_url;
  $("#screenImg").hidden = true;
  $("#screenMsg").hidden = false;
  $("#screenMsg").textContent = "Connecting to the printer…";
  $("#screenDlg").showModal();
  pollScreen();
}
function stopScreen() {
  clearTimeout(scr.timer);
  scr.timer = null; scr.id = null;
  if (scr.url) { URL.revokeObjectURL(scr.url); scr.url = null; }
}
async function pollScreen() {
  const id = scr.id;
  if (!id || !$("#screenDlg").open) return;
  if (document.visibilityState === "visible" && !scr.busy) {
    scr.busy = true;
    try {
      const r = await fetch(`/api/printers/${encodeURIComponent(id)}/screen.png`,
        { cache: "no-store", headers: scr.etag ? { "If-None-Match": scr.etag } : {} });
      if (id !== scr.id) return;
      if (r.status === 200) {
        const blob = await r.blob();
        scr.etag = r.headers.get("ETag");
        const old = scr.url;
        scr.url = URL.createObjectURL(blob);
        $("#screenImg").src = scr.url;
        if (old) URL.revokeObjectURL(old);
        $("#screenImg").hidden = false; $("#screenMsg").hidden = true; scr.fails = 0;
      } else if (r.status !== 304) {
        let msg = `the dashboard answered ${r.status}`;
        try { msg = (await r.json()).detail || msg; } catch (_) { /* not JSON */ }
        if (++scr.fails >= 3 || $("#screenImg").hidden) {
          $("#screenImg").hidden = true; $("#screenMsg").hidden = false;
          $("#screenMsg").textContent = `Can't show the screen: ${msg}`;
        }
      }
    } catch (_) {
      if (++scr.fails >= 3) { $("#screenMsg").hidden = false; $("#screenMsg").textContent = "Can't reach the dashboard."; }
    } finally { scr.busy = false; }
  }
  if (id === scr.id) scr.timer = setTimeout(pollScreen, SCREEN_POLL_MS);
}
function screenXY(e) {
  const img = $("#screenImg"), r = img.getBoundingClientRect();
  if (!img.naturalWidth || !r.width) return null;
  const x = Math.round((e.clientX - r.left) * img.naturalWidth / r.width);
  const y = Math.round((e.clientY - r.top) * img.naturalHeight / r.height);
  if (x < 0 || y < 0 || x > img.naturalWidth || y > img.naturalHeight) return null;
  return { x, y };
}
function sendScreenTouch(a, pt) {
  if (!scr.id || !pt) return;
  fetch(`/api/printers/${encodeURIComponent(scr.id)}/screen/touch`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ a, x: pt.x, y: pt.y }),
  }).then((r) => { if (r.status === 204) setTimeout(() => { clearTimeout(scr.timer); pollScreen(); }, 120); })   // show the result sooner
    .catch(() => {});
}
function screenRing(e) {
  const ring = $("#screenRing"), v = $("#screenDlg .screen-view").getBoundingClientRect();
  ring.style.left = `${e.clientX - v.left}px`; ring.style.top = `${e.clientY - v.top}px`;
  ring.hidden = false; ring.classList.remove("go"); void ring.offsetWidth; ring.classList.add("go");
}
function setupScreen() {
  const img = $("#screenImg");
  img.addEventListener("pointerdown", (e) => {
    const pt = screenXY(e);
    if (!pt) return;
    e.preventDefault();
    img.setPointerCapture?.(e.pointerId);
    scr.down = true; screenRing(e); sendScreenTouch("down", pt);
  });
  img.addEventListener("pointermove", (e) => {
    if (!scr.down || performance.now() - scr.lastMove < 50) return;          // at most 20 moves a second
    scr.lastMove = performance.now();
    sendScreenTouch("move", screenXY(e));
  });
  const up = (e) => { if (!scr.down) return; scr.down = false; sendScreenTouch("up", screenXY(e) || { x: 0, y: 0 }); };
  img.addEventListener("pointerup", up);
  img.addEventListener("pointercancel", up);
  img.addEventListener("contextmenu", (e) => e.preventDefault());
  $("#screenDlg").addEventListener("close", stopScreen);
}
setupScreen();

// iPhone and iPad: PrintFloor fills the window by itself. Opened from the home screen there's nothing more to gain,
// and the page keeps control of what sits below the status bar.
const ownFullscreen = () => navigator.standalone === true || /iPad|iPhone|iPod/.test(navigator.userAgent)
  || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1);
function setCamFull(on) {
  const dlg = $("#camDlg");
  dlg.classList.toggle("full", on);
  $("#camFull").setAttribute("aria-label", on ? "Exit full screen" : "Full screen");
  const fsEl = document.fullscreenElement || document.webkitFullscreenElement;
  if (on && !fsEl && !ownFullscreen()) {
    const req = dlg.requestFullscreen || dlg.webkitRequestFullscreen;
    try { const r = req?.call(dlg); r?.catch?.(() => {}); } catch (_) { /* not allowed: the CSS version stays */ }
  } else if (!on && fsEl) {
    (document.exitFullscreen || document.webkitExitFullscreen)?.call(document)?.catch?.(() => {});
  }
}
$("#camFull").addEventListener("click", () => setCamFull(!camFullNow()));
$("#camFullExit").addEventListener("click", () => setCamFull(false));
$("#camImg").addEventListener("dblclick", () => setCamFull(!camFullNow()));
for (const ev of ["fullscreenchange", "webkitfullscreenchange"]) {
  document.addEventListener(ev, () => {        // left full screen with Esc or the system gesture
    if (!(document.fullscreenElement || document.webkitFullscreenElement) && camFullNow()) setCamFull(false);
  });
}
$("#camDlg").addEventListener("cancel", (e) => {   // Esc in the window-filling version: leave full screen first
  if (camFullNow()) { e.preventDefault(); setCamFull(false); }
});
$("#powerDlg").addEventListener("close", () => { state.powerDlgId = null; state.powerConfirm = null; state.powerArm = null; });
$("#camSmooth").addEventListener("click", () => setSmooth($("#camSmooth").getAttribute("aria-pressed") !== "true"));
$("#fitBtn").addEventListener("click", () => setFit(true));
$("#fitExit").addEventListener("click", () => setFit(false));
$("#fitPick").addEventListener("click", () => { renderFitDlg(); $("#fitDlg").showModal(); });
$("#fitBody").addEventListener("change", () => {
  saveFitChoice([...$("#fitBody").querySelectorAll("[data-fit-id]:checked")].map((x) => x.dataset.fitId));
});
$("#fitBody").addEventListener("click", (e) => {
  const cams = sortedPrinters().filter((p) => p.camera?.kind).map((p) => p.id);
  if (e.target.closest("[data-fit-all]")) saveFitChoice(cams);
  if (e.target.closest("[data-fit-none]")) saveFitChoice([]);
});
addEventListener("resize", () => { if (wall.fit) fitLayout(); });
for (const ev of ["mousemove", "touchstart", "keydown"]) document.addEventListener(ev, fitBarPeek, { passive: true });
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && wall.fit && !document.querySelector("dialog[open]")) setFit(false);
});
for (const ev of ["fullscreenchange", "webkitfullscreenchange"]) {
  document.addEventListener(ev, () => { if (wall.fit) setTimeout(fitLayout, 50); });
}
$("#wall").addEventListener("click", (e) => {
  const t = e.target.closest("[data-cam-open]");
  if (t && !wall.fit) openCamera(t.closest(".cam-tile").dataset.id);   // show screen: taps don't open popups
});
// Appearance: Auto (follows the system), Light or Dark. Remembered in this browser; applied early in <head>.
function applyTheme(t) {
  if (t === "light" || t === "dark") document.documentElement.dataset.theme = t;
  else delete document.documentElement.dataset.theme;
  document.querySelectorAll("[data-theme-pick]").forEach((b) => {
    const on = b.dataset.themePick === (t || "auto");
    b.setAttribute("aria-checked", String(on)); b.setAttribute("aria-pressed", String(on));
  });
  window.pfShell?.theme();          // apps shown inside PrintFloor follow along
}
let savedTheme = "auto";
try { savedTheme = localStorage.getItem("theme") || "auto"; } catch (_) { /* private mode */ }
applyTheme(savedTheme);
$("#themeSeg").addEventListener("click", (e) => {
  const b = e.target.closest("[data-theme-pick]");
  if (!b) return;
  try { localStorage.setItem("theme", b.dataset.themePick); } catch (_) { /* ignore */ }
  applyTheme(b.dataset.themePick);
});
// The look: design B, always (see below).
function applyLook(on) {
  if (on) document.documentElement.dataset.look = "b"; else delete document.documentElement.dataset.look;
  if (!on && state.view === "lanes") { state.view = "full"; saveView(); applyView(); renderAll(); }   // Lanes is new-look only
  sideCtl?.render();                  // new look: top bar instead of the sidebar
  $("#lookB")?.setAttribute("aria-checked", String(on));
  window.pfShell?.theme();
}
// Lanes: one slider makes the cards, pictures and text bigger together (per browser)
function applyLnSize(v) {
  v = Math.min(1.6, Math.max(1, Number(v) || 1));
  document.documentElement.style.setProperty("--ln", String(v));
  const el = $("#lnSize"); if (el && Number(el.value) !== v) el.value = String(v);
}
try { applyLnSize(localStorage.getItem("lnSize")); } catch (_) { applyLnSize(1); }
$("#lnSize")?.addEventListener("input", (e) => {
  applyLnSize(e.target.value);
  try { localStorage.setItem("lnSize", e.target.value); } catch (_) { /* private mode */ }
});
// The new look (design B) is the only look since 0.24.0 (Danny 2026-12-21: "make this new design the default on them
// all, get rid of the labs toggle"). The old look's CSS is still there underneath; data-look="b" is always on.
try { localStorage.removeItem("look"); } catch (_) { /* private mode */ }
applyLook(true);
loadView();
applyView();
loadFilter();
setupFilters();
setupGroup();
setupBar();
setupLayoutDlg();
setupTags();
setupNotify();
setupConnector();
$("#aboutBtn").addEventListener("click", async () => {
  const body = $("#aboutBody");
  body.innerHTML = `<p class="muted">Loading…</p>`;
  $("#aboutDlg").showModal();
  try {
    const a = await api("GET", "/api/about");
    const gh = (path, text) => `<a href="${esc(a.repo + path)}" target="_blank" rel="noopener">${text}</a>`;
    body.innerHTML = `
      <div class="about">
        <img src="/static/icons/icon-192.png" alt="" width="88" height="88">
        <h3>${esc(a.name)}</h3>
        <p class="about-ver">Version ${esc(a.version)}</p>
        <p>A live, status-only dashboard for your 3D printers.</p>
        <p class="about-links">${gh("", "Project page")} · ${gh("/releases", "Releases")} · ${gh("/issues/new/choose", "Report a problem")}</p>
        <p class="note">${esc(a.copyright)}. ${gh("/blob/main/LICENSE", `${esc(a.license)} License`)}.
          Uses open-source software: ${gh("/blob/main/LICENSES-THIRD-PARTY.md", "licenses")}.</p>
        <p class="note">Not affiliated with or endorsed by Bambu Lab, Elegoo, Snapmaker or Govee.
          Product names are trademarks of their owners.</p>
      </div>`;
  } catch (err) { body.innerHTML = `<p class="form-error">${esc(err.message)}</p>`; }
});
loadTags();
setupUsage();
setupHistory();
setupPower();
setupPlugsDlg();
setupDrag();
setupDetailsActions();
setupNetworkPicker();
loadAccount();
loadGovee();
connect();

// pinned header: things scrolled into view (focus, find) stop below it, not under it
{
  const setTop = () => document.documentElement.style.setProperty("--toph", `${Math.ceil(document.querySelector(".top").getBoundingClientRect().height)}px`);
  try { new ResizeObserver(setTop).observe(document.querySelector(".top")); } catch (_) { addEventListener("resize", setTop); }
  setTop();
}

// List view: two lines per printer whenever the list is narrower than its columns need — the window minus an open
// sidebar, not the window itself (an open sidebar at 1440px pushed the buttons past the right edge).
(() => {
  const grid = document.getElementById("grid");
  if (!grid || !window.ResizeObserver) return;
  // measured: all columns fit from about 1330px of list (old look) / 1190px (new look, no Status column)
  const need = () => document.documentElement.dataset.look === "b" ? 1200 : 1340;
  const fit = () => {
    const narrow = grid.clientWidth < need() ? "1" : "";
    if (document.body.dataset.listNarrow !== narrow) document.body.dataset.listNarrow = narrow;
  };
  new ResizeObserver(fit).observe(grid);
  new MutationObserver(fit).observe(document.body, { attributes: true, attributeFilter: ["data-group-by", "data-view"] });
  new MutationObserver(fit).observe(document.documentElement, { attributes: true, attributeFilter: ["data-look"] });
  fit();
})();

// Keyboard: Tab goes through the top bar in the order you see it — rows top to bottom, each left to right — in
// every layout (sidebar, top bar, phone), then on into the page. The bar's parts sit in a different order in the
// page than on the screen (CSS moves them per layout), so the browser's own Tab order jumped around.
function visualOrder(els) {
  // a strip that scrolls sideways (the statuses on a phone) counts as one place: its buttons keep their own order, also the ones out of sight
  const box = new Map(els.map((e) => [e, (e.closest(".st-chips") || e).getBoundingClientRect()]));
  const rows = [];
  for (const e of [...els].sort((a, b) => box.get(a).top - box.get(b).top)) {
    const r = box.get(e), mid = r.top + r.height / 2;
    const row = rows.find((w) => mid >= w.top && mid <= w.bottom);       // same row: its middle is inside the row
    if (row) { row.els.push(e); row.top = Math.min(row.top, r.top); row.bottom = Math.max(row.bottom, r.bottom); }
    else rows.push({ top: r.top, bottom: r.bottom, els: [e] });
  }
  return rows.flatMap((w) => w.els.sort((a, b) => box.get(a).left - box.get(b).left));
}
function tabbable(root) {
  return [...root.querySelectorAll("a[href], button, input, select, textarea, [tabindex]")].filter((e) =>
    e.tabIndex >= 0 && !e.disabled && !e.closest("[hidden], [inert], dialog:not([open]), .menu, .pop") &&
    e.getClientRects().length && getComputedStyle(e).visibility !== "hidden");
}
document.addEventListener("keydown", (e) => {
  if (e.key !== "Tab" || e.altKey || e.ctrlKey || e.metaKey || document.querySelector("dialog[open]")) return;
  const top = document.querySelector(".top");
  const cur = document.activeElement;
  if (!top || !cur || cur.closest(".menu, .pop")) return;
  const bar = visualOrder(tabbable(top));
  const all = [...bar, ...tabbable(document).filter((x) => !top.contains(x))];
  const i = all.indexOf(cur);
  const j = i < 0 ? (cur === document.body && !e.shiftKey ? 0 : -1) : i + (e.shiftKey ? -1 : 1);
  if (j < 0 || j >= all.length) return;                         // off either end: the browser takes over
  if (!top.contains(all[j]) && !(i >= 0 && top.contains(all[i]))) return;   // nothing to do with the bar
  e.preventDefault();
  all[j].focus();
}, true);


// Closing a popup puts keyboard focus back where it was (the button that opened it), so Tab carries on from there.
// Opened from a menu that has since closed: back to the menu's button.
{
  const opener = new WeakMap();
  let lastFocus = null;                                   // a menu that closed first leaves focus on the page itself
  document.addEventListener("focusin", (e) => { if (!e.target.closest("dialog")) lastFocus = e.target; });
  // how to find the same button again after the cards were redrawn (live updates replace them)
  const findAgain = (el) => {
    if (el.id) return () => document.getElementById(el.id);
    const card = el.closest("[data-id]"), attr = [...el.attributes].find((a) => a.name.startsWith("data-"));
    if (card && attr) return () => document.querySelector(`[data-id="${CSS.escape(card.dataset.id)}"] [${attr.name}]`);
    return () => null;
  };
  const show = HTMLDialogElement.prototype.showModal;
  HTMLDialogElement.prototype.showModal = function (...a) {
    let from = document.activeElement;
    if (!from || from === document.body) from = lastFocus;
    if (from && !this.contains(from)) opener.set(this, { el: from, again: findAgain(from), menu: from.closest(".menu-wrap") });
    return show.apply(this, a);
  };
  const visible = (el) => el && el.isConnected && el.getClientRects().length;
  document.addEventListener("close", (e) => {
    const d = e.target, o = opener.get(d);
    if (!(d instanceof HTMLDialogElement) || !o) return;
    opener.delete(d);
    setTimeout(() => {                                          // after the browser's own attempt
      if (document.querySelector("dialog[open]")) return;        // another popup is open: it keeps focus
      const now = document.activeElement;
      if (now && now !== document.body && !d.contains(now) && visible(now)) return;   // focus landed somewhere real
      const target = [o.el, o.again(), o.menu && o.menu.querySelector(":scope > button")].find(visible);
      if (target) target.focus();
    }, 0);
  }, true);
}

// ---------------------------------------------------------------- offered updates (PrintFloor for Windows)
// Only a version the maintainer offers shows up here (app/updates.py). Update runs the installer; the page waits for
// PrintFloor (and any app updated with it, e.g. one listed in apps.txt) to come back on the new versions, then reloads.
(function updates() {
  const btn = $("#updateBtn"), dlg = $("#updateDlg"), yes = $("#updateYes");
  if (!btn || !dlg) return;
  let offer = null, waiting = false;
  const show = (st) => {
    offer = st && st.available ? st : null;
    btn.hidden = !offer && !waiting;
    if (offer && !waiting) {
      const only = offer.parts?.length === 1 && offer.parts[0].key !== "floor" ? offer.parts[0] : null;
      btn.textContent = only ? `Update ${only.name} to ${only.to}` : `Update to ${offer.version}`;
      btn.disabled = false;
    }
  };
  const look = () => api("GET", "/api/update").then((st) => { if (st.enabled) show(st); }).catch(() => {});
  btn.addEventListener("click", () => {
    if (!offer || waiting) return;
    const parts = offer.parts?.length ? offer.parts : [{ name: "PrintFloor", from: offer.current, to: offer.version }];
    $("#updateText").textContent = parts.map((p) => `${p.name} ${p.to} is ready (you have ${p.from}).`).join(" ");
    const notes = $("#updateNotes");
    notes.hidden = !offer.notes_url;
    if (offer.notes_url) notes.href = offer.notes_url;
    yes.disabled = false;
    yes.textContent = "Update now";
    dlg.showModal();
  });
  yes.addEventListener("click", async () => {
    yes.disabled = true;
    yes.textContent = "Starting…";
    try {
      await api("POST", "/api/update/install");
    } catch (e) {
      yes.disabled = false;
      yes.textContent = "Update now";
      $("#updateText").textContent = `Couldn't update: ${e.message}`;
      return;
    }
    const parts = offer.parts?.length ? offer.parts : [{ key: "floor", to: offer.version }];
    waiting = true;
    dlg.close();
    btn.textContent = "Updating…";
    btn.disabled = true;
    btn.hidden = false;
    const started = Date.now();
    const poll = async () => {
      try {
        let st = await api("GET", "/api/update");
        const done = (x) => parts.every((p) => (p.key === "floor" ? x.current : x.installed?.[p.key]) === p.to);
        if (!done(st) && !st.installing) st = await api("POST", "/api/update/check");   // back up: look again
        if (done(st)) { location.reload(); return; }
      } catch (_) { /* restarting */ }
      if (Date.now() - started > 10 * 60 * 1000) { waiting = false; btn.textContent = "Update didn't finish: try again"; btn.disabled = false; return; }
      setTimeout(poll, 3000);
    };
    setTimeout(poll, 5000);
  });
  look();
  setInterval(look, 30 * 60 * 1000);
})();

