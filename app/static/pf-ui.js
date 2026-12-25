// pf-ui.js -- "are you sure?" in the apps' own popup instead of the browser's, and the phones' one tools button.
// The SAME file in every app (change it in pf-printfloor, then copy it). if (!await pfAsk("Delete this ticket?", { text: "…", yes: "Delete", danger: true })) return;
"use strict";
window.pfAsk = (title, { text = "", yes = "Yes", no = "Cancel", danger = false } = {}) => new Promise((done) => {
  const el = (tag, cls, words) => { const e = document.createElement(tag); if (cls) e.className = cls; if (words) e.textContent = words; return e; };
  const d = el("dialog", "modal pf-ask"), head = el("div", "modal-head"), h2 = el("h2", "", title), foot = el("div", "modal-foot");
  h2.id = "pfAskTitle"; d.setAttribute("aria-labelledby", h2.id); d.setAttribute("role", "alertdialog");
  const cancel = el("button", "btn", no), ok = el("button", "btn primary" + (danger ? " danger" : ""), yes);
  cancel.type = ok.type = "button"; ok.dataset.yes = "";
  head.append(h2); foot.append(cancel, ok); d.append(head);
  if (text) { const p = el("p", "", text); p.id = "pfAskText"; d.setAttribute("aria-describedby", p.id); d.append(p); }
  d.append(foot);
  let answer = false;
  ok.addEventListener("click", () => { answer = true; d.close(); });
  cancel.addEventListener("click", () => d.close());
  d.addEventListener("click", (e) => { e.stopPropagation(); if (e.target === d) d.close(); });
  d.addEventListener("close", (e) => { e.stopPropagation(); d.remove(); done(answer); });
  document.body.append(d); d.showModal(); (danger ? cancel : ok).focus();
});

// Phones: an app's tools are one line, and what doesn't fit on it is behind one button at its right end, the same place in
// every app. The tools themselves move into a sheet at the bottom of the screen and back, so they work as they always do.
//   pfMore(button, [elements], { title: "View and filter", media: "(max-width: 760px)", opened: () => … })
window.pfMore = (btn, parts, { title = "More", media = "(max-width: 760px)", opened = null } = {}) => {
  const el = (tag, cls, words) => { const e = document.createElement(tag); if (cls) e.className = cls; if (words) e.textContent = words; return e; };
  const d = el("dialog", "pf-more"), head = el("div", "sheet-head"), h2 = el("h2", "", title), shut = el("button", "btn primary", "Done"), body = el("div", "pf-more-body");
  h2.id = `${btn.id}Title`; d.setAttribute("aria-labelledby", h2.id); shut.type = "button";
  head.append(h2, shut); d.append(head, body); document.body.append(d);
  const homes = parts.filter(Boolean).map((p) => { const mark = document.createComment(""); p.before(mark); return [p, mark]; });
  const small = matchMedia(media);
  const place = () => {
    if (!small.matches && d.open) d.close();
    for (const [p, mark] of homes) if (small.matches) body.append(p); else mark.after(p);
    btn.classList.toggle("on-phone", small.matches);
  };
  small.addEventListener("change", place); place();
  btn.setAttribute("aria-haspopup", "dialog"); btn.setAttribute("aria-expanded", "false");
  btn.addEventListener("click", () => { d.showModal(); shut.focus({ preventScroll: true }); btn.setAttribute("aria-expanded", "true"); if (opened) setTimeout(opened); });
  d.addEventListener("close", () => btn.setAttribute("aria-expanded", "false"));
  shut.addEventListener("click", () => d.close());
  d.addEventListener("click", (e) => {
    if (e.target === d) { d.close(); return; }
    // a tool that opens something of its own, or goes to another page: the sheet makes way
    if (e.target.closest("a[href], [data-leaves]")) d.close();
  });
  new MutationObserver((all) => { if (d.open && all.some((m) => m.target !== d && m.target.open && m.target.matches("dialog"))) d.close(); })
    .observe(document.body, { subtree: true, attributes: true, attributeFilter: ["open"] });
  return { close: () => d.close(), dialog: d };
};
