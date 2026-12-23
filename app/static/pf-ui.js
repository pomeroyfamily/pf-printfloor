// pf-ui.js -- "are you sure?" in the apps' own popup instead of the browser's. The SAME file in every app
// (change it in pf-printfloor, then copy it). if (!await pfAsk("Delete this ticket?", { text: "…", yes: "Delete", danger: true })) return;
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
