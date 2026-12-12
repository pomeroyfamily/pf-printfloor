"use strict";
/* Browse a mapped folder (PF_PATHS) for a file to print, from the control panel. Uses app.js globals: $, esc, api.
   Like Windows: the drives are the mapped paths as your computers show them (Y:\, Z:\), a clickable trail,
   folders first, then files; List or Icons (a 3MF's own picture). Picking fills the target box. */
const fb = { target: null, loc: null, path: "", data: null, seq: 0, kinds: "models" };
function fbView() { try { return localStorage.getItem("fbBrowseView") || "icons"; } catch (_) { return "icons"; } }
const FB_FOLDER_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true" fill="currentColor"><path d="M3 6.5A2.5 2.5 0 0 1 5.5 4h4l2 2h7A2.5 2.5 0 0 1 21 8.5v9a2.5 2.5 0 0 1-2.5 2.5h-13A2.5 2.5 0 0 1 3 17.5z"/></svg>';
const FB_DRIVE_SVG = '<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8"><rect x="3" y="7" width="18" height="10" rx="2"/><circle cx="17" cy="12" r="1" fill="currentColor"/></svg>';
function fbIcon(e) {
  if (e.kind === "location") return `<span class="fb-ico drive">${FB_DRIVE_SVG}</span>`;
  if (e.kind === "folder") return `<span class="fb-ico folder">${FB_FOLDER_SVG}</span>`;
  return `<span class="fb-ico file">${esc(e.kind.toUpperCase())}</span>`;
}
function fbThumb(e) {
  if (e.kind !== "3mf") return fbIcon(e);
  const url = `/api/files/image?loc=${encodeURIComponent(e.loc)}&path=${encodeURIComponent(e.path)}&v=${encodeURIComponent(e.v || "")}`;
  return `<img src="${url}" alt="" loading="lazy" draggable="false" data-fallback="3MF">`;
}
function openBrowse(targetId, kinds = "models") {
  fb.target = targetId;
  fb.kinds = kinds;                                   // "print": sliced files a printer can print (.3mf, .gcode)
  fbRenderView();
  $("#fbBrowseDlg").showModal();
  fbBrowseGo(fb.loc, fb.path);
}
async function fbBrowseGo(loc, path) {
  const seq = ++fb.seq;
  $("#fbBrowseBody").setAttribute("aria-busy", "true");
  let data;
  try { data = await api("GET", `/api/files/browse?${loc ? `loc=${encodeURIComponent(loc)}&` : ""}path=${encodeURIComponent(path || "")}&kinds=${fb.kinds}`); }
  catch (err) {
    if (seq !== fb.seq) return;
    if (loc) {                                         // folder gone: back to the drives, saying why
      fb.loc = null; fb.path = "";
      await fbBrowseGo(null, "");
      $("#fbBrowseBody").insertAdjacentHTML("afterbegin", `<p class="form-error">${esc(err.message)}</p>`);
    } else $("#fbBrowseBody").innerHTML = `<p class="form-error">${esc(err.message)}</p>`;
    return;
  }
  if (seq !== fb.seq) return;
  fb.loc = data.loc; fb.path = data.path || ""; fb.data = data;
  fbRender();
}
function fbSize() { try { return Number(localStorage.getItem("fbBrowseSize")) || 160; } catch (_) { return 160; } }
function fbApplySize() {
  const n = Math.min(320, Math.max(80, fbSize()));
  $("#fbBrowseBody").style.setProperty("--bsize", `${n}px`);
  $("#fbBrowseSize").value = String(n);
}
$("#fbBrowseSize").addEventListener("input", (e) => {
  try { localStorage.setItem("fbBrowseSize", e.target.value); } catch (_) { /* private mode */ }
  fbApplySize();
});
function fbRenderView() {
  const v = fbView();
  $("#fbBrowseSizeWrap").hidden = v !== "icons";             // size only matters for Icons
  fbApplySize();
  document.querySelectorAll("#fbBrowseView [data-v]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.v === v)));
  $("#fbBrowseBody").dataset.view = v;
}
function fbRender() {
  const d = fb.data;
  $("#fbBrowseBody").removeAttribute("aria-busy");
  const crumbs = [`<button type="button" data-go-loc="" data-go-path="">Drives</button>`];
  if (d.loc) {
    crumbs.push(`<button type="button" data-go-loc="${esc(d.loc)}" data-go-path="">${esc(d.loc_name)}</button>`);
    let acc = "";
    for (const part of (d.path || "").split("/").filter(Boolean)) {
      acc = acc ? `${acc}/${part}` : part;
      crumbs.push(`<button type="button" data-go-loc="${esc(d.loc)}" data-go-path="${esc(acc)}">${esc(part)}</button>`);
    }
  }
  $("#fbCrumbs").innerHTML = crumbs.join(`<span aria-hidden="true">›</span>`);
  $("#fbBrowseDir").hidden = !d.loc || fb.kinds === "print";       // printing needs a file, not a folder
  const icons = fbView() === "icons";
  const items = d.entries.map((e, i) => `<button type="button" class="fb-item" data-bi="${i}" title="${esc(e.shown || e.name)}">
      ${icons ? `<span class="fb-thumb">${fbThumb(e)}</span>` : fbIcon(e)}<span class="fb-name">${esc(e.name)}</span></button>`).join("");
  $("#fbBrowseBody").innerHTML = items
    ? `<div class="fb-items">${items}</div>`
    : `<p class="note">${d.loc ? "No folders or model files here." : "No mapped drives yet. Set PF_PATHS in the compose file (see the README)."}</p>`;
  $("#fbBrowseBody").querySelectorAll("img[data-fallback]").forEach((img) => {
    img.addEventListener("error", () => { img.replaceWith(Object.assign(document.createElement("span"), { className: "fb-ico file", textContent: "3MF" })); }, { once: true });
  });
  $("#fbBrowseBody").scrollTop = 0;
}
function fbPick(shown, loc, path) {
  const input = $("#" + fb.target);
  $("#fbBrowseDlg").close();
  if (!input) return;
  input.value = shown;
  input.dataset.loc = loc || ""; input.dataset.path = path || "";
  input.dispatchEvent(new Event("input", { bubbles: true }));
}
document.addEventListener("click", (e) => {
  const b = e.target.closest("[data-browse]");
  if (b) { e.preventDefault(); openBrowse(b.dataset.browse); }
});
$("#fbCrumbs").addEventListener("click", (e) => {
  const b = e.target.closest("[data-go-loc]");
  if (b) fbBrowseGo(b.dataset.goLoc || null, b.dataset.goPath);
});
$("#fbBrowseBody").addEventListener("click", (e) => {
  const b = e.target.closest("[data-bi]");
  if (!b) return;
  const en = fb.data.entries[Number(b.dataset.bi)];
  if (en.kind === "location" || en.kind === "folder") fbBrowseGo(en.loc, en.path);
  else fbPick(en.shown, en.loc, en.path);
});
$("#fbBrowseDir").addEventListener("click", () => { if (fb.data?.loc) fbPick(fb.data.shown, fb.data.loc, fb.data.path); });
$("#fbBrowseView").addEventListener("click", (e) => {
  const b = e.target.closest("[data-v]");
  if (!b) return;
  try { localStorage.setItem("fbBrowseView", b.dataset.v); } catch (_) { /* private mode */ }
  fbRenderView();
  if (fb.data) fbRender();
});
