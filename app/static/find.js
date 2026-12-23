// One search over PrintFloor and your own apps (PF_APPS): the magnifier in the top bar, or Ctrl+K (Cmd+K) anywhere.
// An app joins in by answering GET api/find?q=words with {"items": [{"kind", "title", "sub", "to"}]}, where "to" is a
// page of that app ("#/customer/3"). An app that doesn't is left out. Shown only when there are apps to search.
"use strict";
(() => {
  const dlg = document.getElementById("findDlg"), input = document.getElementById("findQ"), out = document.getElementById("findOut");
  const btn = document.getElementById("findBtn"), say = document.getElementById("findSay");
  const without = new Set();                // apps that have no search
  let on = false, run = 0, timer = 0, found = new Map(), abort = null;

  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const sources = () => [{ key: "floor", name: "Floor" }, ...window.pfShell.apps()];

  function printers(words) {
    return window.pfPrinters().filter((p) => words.every((w) => [p.name, p.model, p.maker, p.location, p.job].join(" ").toLowerCase().includes(w)))
      .slice(0, 6).map((p) => ({ kind: "Printer", title: p.name, sub: [p.model, p.state, p.job].filter(Boolean).join(" · "), open: () => { window.pfShell.open("floor"); window.pfOpenPrinter(p.id); } }));
  }
  async function ask(a, q, signal) {
    if (a.key === "floor") return printers(q.toLowerCase().split(/\s+/));
    if (without.has(a.key)) return null;
    const r = await fetch(`/${a.key}/api/find?q=${encodeURIComponent(q)}`, { signal, cache: "no-store" });
    if (r.status === 401) return { note: `Log in to ${a.name} to search it`, open: () => window.pfShell.open(a.key) };
    if (r.status === 404 || r.status === 405 || (r.ok && !(r.headers.get("content-type") || "").includes("json"))) { without.add(a.key); return null; }
    if (!r.ok) return { note: `${a.name} didn't answer` };
    const items = (await r.json()).items;
    return (Array.isArray(items) ? items : []).slice(0, 24).filter((i) => i && i.title)
      .map((i) => ({ kind: String(i.kind || ""), title: String(i.title), sub: String(i.sub || ""), open: () => window.pfShell.open(a.key, /^#\//.test(i.to) ? i.to : "") }));
  }

  function draw(waiting) {
    const keep = out.querySelector('[aria-selected="true"]')?.dataset.at;
    out.replaceChildren();
    let n = 0;
    for (const a of sources()) {
      const got = found.get(a.key);
      if (!got || (Array.isArray(got) && !got.length)) continue;
      const box = el("div", "find-app"); box.setAttribute("role", "group"); box.setAttribute("aria-label", a.name);
      box.append(el("div", "find-name", a.name));
      for (const i of Array.isArray(got) ? got : [{ title: got.note, note: true, open: got.open }]) {
        if (i.note && !i.open) { box.append(el("p", "find-note", i.title)); continue; }
        const b = el("button", "find-row"); b.type = "button"; b.id = `find-${n}`; b.dataset.at = n++; b.tabIndex = -1;
        b.setAttribute("role", "option"); b.setAttribute("aria-selected", "false");
        const words = el("span", "find-words"); words.append(el("b", "", i.title)); if (i.sub) words.append(el("small", "", i.sub));
        b.append(words); if (i.kind) b.append(el("span", "find-kind", i.kind));
        b.addEventListener("click", () => { dlg.close(); i.open(); });
        b.addEventListener("pointermove", () => pick(b));
        box.append(b);
      }
      out.append(box);
    }
    const rows = [...out.querySelectorAll(".find-row")];
    pick(rows[Math.min(Number(keep) || 0, rows.length - 1)]);
    const q = input.value.trim();
    say.textContent = q.length < 2 ? "A customer, order, ticket, model, project or printer" : rows.length ? "" : waiting ? "Looking…" : `Nothing matches "${q}"`;
    say.hidden = !say.textContent;
  }
  function pick(b) {
    out.querySelectorAll('[aria-selected="true"]').forEach((x) => x.setAttribute("aria-selected", "false"));
    if (b) { b.setAttribute("aria-selected", "true"); input.setAttribute("aria-activedescendant", b.id); } else input.removeAttribute("aria-activedescendant");
  }
  function look() {
    const q = input.value.trim(), mine = ++run;
    pick(null);                              // a new search starts at the top again
    abort?.abort(); abort = new AbortController();
    const signal = AbortSignal.any ? AbortSignal.any([abort.signal, AbortSignal.timeout(8000)]) : abort.signal;
    if (q.length < 2) { found = new Map(); draw(false); return; }
    const next = new Map(); let left = sources().length;
    for (const a of sources()) {
      ask(a, q, signal).catch(() => ({ note: `${a.name} didn't answer` })).then((got) => {
        if (mine !== run) return;
        next.set(a.key, got); left--;
        found = left ? new Map([...found, ...next]) : next;         // the last answers stay up until the new ones are in
        draw(left > 0);
      });
    }
  }
  function open() {
    if (!on) return;
    if (dlg.open) { input.select(); return; }
    dlg.showModal(); input.select(); look();
  }
  const keys = (win) => win.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey && e.key.toLowerCase() === "k" && on) { e.preventDefault(); window.focus(); open(); }
  });

  btn.addEventListener("click", open);
  keys(window);
  input.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(look, 180); });
  input.addEventListener("keydown", (e) => {
    const rows = [...out.querySelectorAll(".find-row")], at = rows.findIndex((b) => b.getAttribute("aria-selected") === "true");
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (!rows.length) return;
      const b = rows[(at + (e.key === "ArrowDown" ? 1 : rows.length - 1)) % rows.length]; pick(b); b.scrollIntoView({ block: "nearest" });
    } else if (e.key === "Enter") { e.preventDefault(); rows[at]?.click(); }
  });
  dlg.addEventListener("click", (e) => { if (e.target === dlg || e.target.closest("[data-close]")) dlg.close(); });
  window.pfFind = { start() { on = true; btn.hidden = false; draw(false); }, keys, open };
})();
