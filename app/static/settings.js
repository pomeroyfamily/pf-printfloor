// The Settings page (the gear): one place for PrintFloor's settings and those of your own apps, by topic.
// PrintFloor's rows are in index.html (.set-part, data-topic). An app adds its own by answering GET api/settings-pages:
//   {"pages": [{"id": "ink", "topic": "general", "title": "Ink", "words": "color pen", "name": "…", "about": "…", "order": 40}]}
// and showing only that part of its settings when its page is asked for with ?set=<id>. "topic" puts it in with others of
// the same topic; name, about and order describe a topic that isn't there yet. An app that isn't installed adds nothing.
"use strict";
(() => {
  const page = document.getElementById("settingsPage"), nav = document.getElementById("setNav"), pane = document.getElementById("setPane");
  const btn = document.getElementById("settingsBtn"), q = document.getElementById("setQ"), title = document.getElementById("setTitle"), about = document.getElementById("setAbout");
  const own = [...pane.querySelectorAll(".set-part")];
  const TOPICS = [["general", "General", "Name, light or dark, versions", 10], ["printers", "Printers", "Printers, locations, tags, plugs", 20],
    ["people", "Alerts", "Who gets told, and when", 60], ["connections", "Connections", "AI assistants and other apps", 80]];
  let topics = [], at = "", open = false, asked = null;
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
  const wide = matchMedia("(min-width: 761px)");

  // ---------------------------------------------------------------- what there is to set
  function build(found) {
    const by = new Map(TOPICS.map(([id, name, text, order]) => [id, { id, name, about: text, order, parts: own.filter((p) => p.dataset.topic === id).map((node) => ({ node, title: node.dataset.title, words: node.textContent })) }]));
    for (const { app, pages } of found) for (const p of pages) {
      const id = String(p.topic || app.key);
      let t = by.get(id);
      if (!t) { t = { id, name: String(p.name || app.name), about: String(p.about || ""), order: Number(p.order) || 70, parts: [] }; by.set(id, t); }
      else { if (p.name) t.name = String(p.name); if (p.about) t.about = String(p.about); }
      t.parts.push({ app, id: String(p.id), title: String(p.title || app.name), words: `${p.words || ""} ${app.name}` });
    }
    topics = [...by.values()].filter((t) => t.parts.length).sort((a, b) => a.order - b.order);
  }
  async function pagesOf(app) {
    try {
      const r = await fetch(`/${app.key}/api/settings-pages`, { cache: "no-store", signal: AbortSignal.timeout(6000) });
      if (r.ok && (r.headers.get("content-type") || "").includes("json")) {
        const pages = (await r.json()).pages;
        if (Array.isArray(pages)) return { app, pages: pages.filter((p) => p && /^[a-z0-9-]{1,40}$/.test(p.id)).slice(0, 20) };
      }
    } catch (_) { /* not answering: its settings aren't there */ }
    const items = window.pfShell.itemsOf(app.key);            // an app that only knows the older setMenu
    return { app, pages: [], items };
  }
  function ask() {
    asked = Promise.all((window.pfShell?.apps() || []).map(pagesOf)).then((found) => {
      build(found);
      for (const { app, items } of found) if (items?.length) {
        const node = el("div", "set-card"); node.append(el("h3", "", app.name));
        for (const it of items) { const row = el("div", "set-row"), b = el("button", "btn", "Open"); b.type = "button"; b.setAttribute("aria-label", `Open ${it.label}`); b.addEventListener("click", it.go); row.append(el("div", "", it.label), b); node.append(row); }
        topics.push({ id: app.key, name: app.name, about: "", order: 70, parts: [{ node, title: app.name, words: items.map((i) => i.label).join(" ") }] });
      }
      topics.sort((a, b) => a.order - b.order);
    });
    return asked;
  }

  // ---------------------------------------------------------------- drawing it
  function drawNav() {
    const words = q.value.trim().toLowerCase().split(/\s+/).filter(Boolean), rows = [];
    for (const t of topics) {
      const hits = words.length ? t.parts.filter((p) => words.every((w) => `${t.name} ${p.title} ${p.words}`.toLowerCase().includes(w))) : [];
      if (words.length && !hits.length) continue;
      const b = el("button", "set-topic"); b.type = "button"; b.dataset.topic = t.id;
      if (t.id === at) b.setAttribute("aria-current", "page");
      b.append(el("b", "", t.name), el("small", "", words.length ? hits.map((p) => p.title).join(", ") : t.about));
      b.addEventListener("click", () => go(t.id, true));
      rows.push(b);
    }
    nav.replaceChildren(...rows);
    if (!rows.length) nav.append(el("p", "set-none", "No setting matches"));
  }
  function drawPane() {
    const t = topics.find((x) => x.id === at);
    page.dataset.at = at;
    if (!t) return;
    title.textContent = t.name; about.textContent = t.about;
    const box = document.getElementById("setParts");
    if (box.dataset.topic === at) {                          // already there: keep what's typed, add what an app just answered
      box.append(...t.parts.filter((p) => !p.shown).map((p) => p.shown = p.node || frame(p)).filter((n) => !box.contains(n)));
      return;
    }
    box.dataset.topic = at;
    for (const p of own) p.remove();
    box.replaceChildren(...t.parts.map((p) => p.shown = p.node || frame(p)));
    if (at === "general") versions();
    if (at === "printers") printers();
  }
  // One part of an app's settings: its own page, as tall as what's in it
  const SHEET = `html.set-only, html.set-only body { background: transparent !important; scrollbar-gutter: auto !important; height: auto !important; min-height: 0 !important; overflow: hidden !important; margin: 0 !important; padding: 0 !important; }
    html.set-only dialog[open]:modal { position: fixed !important; inset: var(--set-top, 12px) 0 auto 0 !important; margin: 0 auto !important; transform: none !important; translate: none !important; max-height: var(--set-room, 560px) !important; overflow: auto !important; animation: none !important; }
    html.set-only dialog::backdrop { background: rgb(0 0 0 / .35) !important; }`;
  function frame(p) {
    const f = el("iframe", "set-frame"); f.title = p.title; f.src = `/${p.app.key}/?shell=1&set=${encodeURIComponent(p.id)}`; f.dataset.app = p.app.key;
    f.addEventListener("load", () => {
      let doc, win; try { doc = f.contentDocument; win = f.contentWindow; } catch (_) { return; }
      if (!doc?.body) return;
      window.pfShell.themeInto(f);
      try { const s = new win.CSSStyleSheet(); s.replaceSync(SHEET); doc.adoptedStyleSheets = [...doc.adoptedStyleSheets, s]; } catch (_) { /* older browser */ }
      doc.documentElement.classList.add("set-only");
      const fit = () => {
        if (!f.isConnected) return;
        const r = f.getBoundingClientRect(), head = document.querySelector(".top").getBoundingClientRect().bottom, dlg = doc.querySelector("dialog[open]:modal");
        const top = Math.max(12, head + 12 - r.top), room = Math.max(240, window.innerHeight - Math.max(head, r.top) - 28);
        doc.documentElement.style.setProperty("--set-top", `${Math.round(top)}px`);
        doc.documentElement.style.setProperty("--set-room", `${Math.round(Math.max(room, Math.min(520, window.innerHeight - head - 28)))}px`);
        const h = Math.max(doc.body.scrollHeight && doc.body.getBoundingClientRect().height, dlg ? top + dlg.getBoundingClientRect().height + 16 : 0);
        if (Math.abs(h - f.clientHeight) > 1) f.style.height = `${Math.ceil(h)}px`;
      };
      new win.ResizeObserver(fit).observe(doc.body);
      new win.MutationObserver(() => requestAnimationFrame(fit)).observe(doc.documentElement, { subtree: true, childList: true, attributes: true, attributeFilter: ["open", "hidden"] });
      window.addEventListener("scroll", fit, { passive: true }); window.addEventListener("resize", fit);
      fit();
    });
    return f;
  }
  // every app's version, each with a Reload
  function versions() {
    const box = document.getElementById("setVersions"), all = [{ key: "floor", name: "PrintFloor" }, ...window.pfShell.apps().map((a) => ({ key: a.key, name: a.full }))];
    box.replaceChildren(...all.map((a) => {
      const row = el("div", "set-row"), ver = el("span", "app-ver", "…"), b = el("button", "btn", "Reload"), name = el("div", "", a.name);
      row.dataset.ver = a.key; b.type = "button"; b.setAttribute("aria-label", `Reload ${a.name}`);
      b.addEventListener("click", () => { if (a.key === "floor") location.reload(); else { window.pfShell.reload(a.key); window.pfToast?.(`${a.name} reloaded`); } });
      window.pfShell.version(a.key).then((v) => { ver.textContent = v || "unknown"; });
      row.append(name, ver, b);
      return row;
    }));
  }
  function printers() {
    const list = window.pfPrinters();
    document.getElementById("setPrinters").replaceChildren(...list.map((p) => {
      const row = el("div", "set-row"), name = el("div"), b = el("button", "btn", "Edit");
      name.append(el("b", "", p.name), el("small", "", [`${p.maker} ${p.model}`.trim(), p.location].filter(Boolean).join(" · ")));
      b.type = "button"; b.setAttribute("aria-label", `Edit ${p.name}`); b.addEventListener("click", () => window.pfOpenPrinter(p.id));
      row.append(name, b);
      return row;
    }), ...(list.length ? [] : [el("p", "set-none", "No printers yet.")]));
  }

  // ---------------------------------------------------------------- opening, closing, the address (#settings/printers)
  function go(id, push) {
    at = topics.some((t) => t.id === id) ? id : wide.matches ? topics[0]?.id || "" : "";
    page.dataset.at = at;
    drawNav(); drawPane();
    const url = `#settings${at ? "/" + at : ""}`;
    if (location.hash !== url) history[push ? "pushState" : "replaceState"](null, "", url);
    if (push) { window.scrollTo(0, 0); if (!wide.matches && at) document.getElementById("setBack").focus({ preventScroll: true }); }
  }
  async function show(id = "", push = true) {
    if (window.setWall && document.body.dataset.wall === "1") window.setWall(false);
    if (!open) {
      open = true; page.hidden = false; document.body.dataset.settings = "1"; btn.setAttribute("aria-expanded", "true");
      q.value = "";
      build([]); at = "";
    }
    go(id, push);
    await ask();
    if (!open) return;
    const here = window.pfShell.current();                     // opened from an app: its topic first
    const first = !id && wide.matches && here ? topics.find((t) => t.parts.some((p) => p.app?.key === here) || t.id === here)?.id : "";
    go(first || (at && !(id && id !== at) ? at : id), false);
  }
  function close() {
    if (!open) return;
    open = false; page.hidden = true; delete document.body.dataset.settings; btn.setAttribute("aria-expanded", "false");
    document.getElementById("setParts").dataset.topic = ""; document.getElementById("setParts").replaceChildren();
    pane.append(...own);                                       // PrintFloor's own parts wait in the page
  }
  function leave() { close(); window.pfShell.address(true); }
  btn.addEventListener("click", () => (open ? leave() : show()));
  document.getElementById("setBack").addEventListener("click", () => go("", true));
  document.getElementById("setClose").addEventListener("click", () => { leave(); btn.focus(); });
  q.addEventListener("input", drawNav);
  q.addEventListener("keydown", (e) => { if (e.key === "Enter") nav.querySelector("button")?.click(); });
  window.addEventListener("keydown", (e) => { if (e.key === "Escape" && open && !e.defaultPrevented && !document.querySelector("dialog[open]")) { leave(); btn.focus(); } });
  wide.addEventListener("change", () => { if (open) go(at, false); });
  pane.addEventListener("click", (e) => { const b = e.target.closest("[data-press]"); if (b) document.getElementById(b.dataset.press).click(); });
  window.pfSettings = { show, close, isOpen: () => open, printers: () => { if (open && at === "printers") printers(); },
    route() { const m = /^#settings(?:\/([a-z0-9-]+))?$/.exec(location.hash); if (m) show(m[1] || "", false); else close(); return !!m; } };
})();
