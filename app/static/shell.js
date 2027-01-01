// Your own apps inside PrintFloor (PF_APPS on the server): one tab, one address. Each app opens in its own frame
// under the pinned header, made on first use and kept, so switching back keeps its place. Same address = same
// theme and storage. The address shows the app and its page (#hub/calendar) so reload, bookmarks and back work.
"use strict";
(() => {
  const host = document.getElementById("appsHost");
  const seg = document.getElementById("modeSeg");
  const apps = new Map();          // key -> {key, name, frame}
  let current = "";
  // What this address opens on (Settings > General > The apps at the top): "floor", or an app. Then Floor needs an address of its own, #floor.
  let start = "floor";
  const plain = () => location.pathname + location.search + (start === "floor" ? "" : "#floor");
  // How wide the scroll bar is (0 on phones). An app's own page scrolls inside its frame, right at the window's edge;
  // the bar above keeps the same room, so the app switch and Settings stay where they are (look-b.css, --sbw).
  const measure = () => { if (!current) document.documentElement.style.setProperty("--sbw", `${window.innerWidth - document.documentElement.getBoundingClientRect().width}px`); };
  measure(); window.addEventListener("resize", measure);

  const hashFor = (key, route) => `#${key}${(route || "").replace(/^#/, "")}`;
  function routeOf(frame) {
    try { return frame.contentWindow.location.hash || ""; } catch (_) { return ""; }
  }
  function themeInto(frame) {
    let t = "auto";
    try { t = localStorage.getItem("theme") || "auto"; } catch (_) { /* private mode */ }
    try {
      const root = frame.contentDocument?.documentElement;
      if (!root) return;
      if (t === "light" || t === "dark") root.dataset.theme = t; else delete root.dataset.theme;
      if (document.documentElement.dataset.look) root.dataset.look = document.documentElement.dataset.look; else delete root.dataset.look;
    } catch (_) { /* not loaded yet */ }
  }
  function syncAddress(push) {
    if (window.pfSettings?.isOpen()) return;                  // the address is the Settings page's
    const url = current ? hashFor(current, routeOf(apps.get(current).frame)) : plain();
    if (url === (current ? location.hash : location.pathname + location.search + location.hash)) return;
    history[push ? "pushState" : "replaceState"](null, "", url);
  }

  function frameFor(a, route) {
    if (a.frame) return a.frame;
    const f = document.createElement("iframe");
    f.className = "app-frame";
    f.title = a.name;
    f.dataset.app = a.key;
    f.src = `/${a.of || a.key}/${a.path || ""}?shell=1${route || ""}`;
    f.addEventListener("load", () => {
      themeInto(f);
      try { window.pfFind?.keys(f.contentWindow); } catch (_) { /* another address */ }
      try {
        f.contentWindow.addEventListener("hashchange", () => { if (current === a.key) syncAddress(false); });
      } catch (_) { /* another address: nothing to follow */ }
      if (current === a.key) syncAddress(false);
    });
    // the version this page came with (see renew)
    f.addEventListener("load", () => { a.opened = ""; versionAt(`/${a.of || a.key}/api/`, ["version", "status"]).then((v) => { if (isVersion(v)) a.opened = v; }); });
    // a reload starts a new page: its old settings items are gone until it adds them again
    f.addEventListener("load", () => {
      let doc = null; try { doc = f.contentDocument; } catch (_) { /* another address */ }
      if (!a.items || a.items.doc !== doc) setItems(a, null, []);
    });
    host.appendChild(f);
    a.frame = f;
    return f;
  }

  function show(key, route, push = true) {
    const a = apps.get(key);
    if (!a) return false;
    window.pfSettings?.close();
    if (window.setWall && document.body.dataset.wall === "1") window.setWall(false);
    const existed = !!a.frame;
    const f = frameFor(a, route);
    if (route && existed && routeOf(f) !== route) {
      try { f.contentWindow.location.hash = route; } catch (_) { /* loading */ }
    }
    current = key;
    document.documentElement.classList.remove("opening");
    document.body.dataset.app = key;
    for (const x of apps.values()) if (x.frame) x.frame.hidden = x.key !== key;
    host.hidden = false;
    document.getElementById("grid").hidden = true;
    document.getElementById("topTools").hidden = true;
    window.scrollTo(0, 0);
    syncAddress(push);
    window.syncMode?.();
    if (existed) renew(true); else note.hidden = stale !== "floor";
    return true;
  }
  function hide(push = true) {
    window.pfSettings?.close();
    if (!current) { if (location.hash.startsWith("#settings")) syncAddress(push); return; }
    current = "";
    document.body.dataset.app = "";
    host.hidden = true;
    document.getElementById("topTools").hidden = false;
    document.getElementById("grid").hidden = document.body.dataset.wall === "1";
    syncAddress(push);
    window.syncMode?.();
    if (stale !== "floor") note.hidden = true;
  }

  // cross-app links from inside an app: window.top.pfShell.open("queue", "#/ticket/12")
  window.pfShell = {
    open(key, route) {
      if (key === "floor") { hide(); return true; }
      return show(key, route);
    },
    current: () => apps.get(current)?.of || current,      // for its settings: a page belongs to its app
    hide,
    // older: an app adds its settings, pfShell.setMenu(window, [{ label: "Categories", run: () => … }]); see settings.js
    setMenu(win, items) {
      const a = [...apps.values()].find((x) => x.frame && x.frame.contentWindow === win);
      if (!a) return false;
      setItems(a, win, Array.isArray(items) ? items : []);
      return true;
    },
    apps: () => [...apps.values()].filter((a) => !a.of).map(({ key, name, full }) => ({ key, name, full })),
    itemsOf: (key) => apps.get(key)?.items?.list || [],
    version: (key) => (key === "floor" ? versionAt("/api/", ["about"]) : versionAt(`/${key}/api/`, ["version", "status"])),
    reload(key) { apps.get(key)?.frame?.contentWindow.location.reload(); },
    themeInto,
    address: (push) => syncAddress(push),
    theme() { for (const a of apps.values()) if (a.frame) themeInto(a.frame); document.querySelectorAll(".set-frame").forEach(themeInto); },
  };

  function fromAddress(push) {
    if (window.pfSettings?.route()) return;
    const m = /^#([a-z][a-z0-9-]*)(\/.*)?$/.exec(location.hash);
    if (m && apps.has(m[1])) {
      const route = m[2] ? "#" + m[2] : "";
      show(m[1], route, push);
    } else if (start !== "floor" && !location.hash && apps.has(start)) {
      show(start, "", false);                                  // the plain address: nothing to go back to before it
    } else if (current) {
      hide(push);
    }
  }
  // /hub/#/orders opened as a page of its own: the server sends it here as /?app=hub#/orders, and it's #hub/orders from now on
  const asked = new URLSearchParams(location.search).get("app");
  if (asked && /^[a-z][a-z0-9-]*$/.test(asked)) history.replaceState(null, "", location.pathname + hashFor(asked, location.hash.startsWith("#/") ? location.hash : ""));
  window.addEventListener("popstate", () => fromAddress(false));
  // Installed as an app and opened a second time: the browser brings this window up (launch_handler in the manifest) and says
  // which address was asked for. One that names a page goes there; the plain address leaves you where you were.
  window.launchQueue?.setConsumer(({ targetURL }) => {
    const to = targetURL ? new URL(targetURL).hash : "";
    if (to && to !== location.hash) location.hash = to;
  });
  // a theme picked inside an app reaches the header and the other apps
  window.addEventListener("storage", (e) => {
    if (e.key === "theme" && window.applyTheme) window.applyTheme(e.newValue || "auto");
  });

  // the older way for an app to add its settings (setMenu); the Settings page lists them until the app has api/settings-pages
  function setItems(a, win, items) {
    let doc = null; try { doc = win?.document || null; } catch (_) { /* another address */ }
    a.items = { doc, list: items.filter((it) => it && typeof it.run === "function").map((it) => ({ label: String(it.label || "Settings"),
      go: () => { window.pfSettings.close(); show(a.key); try { it.run(); } catch (err) { console.error(err); } } })) };
  }

  // An app's version: it answers api/version (or api/status) with {"version": "1.2.3"}.
  async function versionAt(base, tries) {
    for (const t of tries) {
      try {
        const r = await fetch(`${base}${t}`, { cache: "no-store", signal: AbortSignal.timeout(6000) });
        if (r.status === 502) return "not answering";
        if (!r.ok || !(r.headers.get("content-type") || "").includes("json")) continue;
        const v = (await r.json()).version;
        if (typeof v === "string" && v) return v.slice(0, 20);
      } catch (_) { /* try the next */ }
    }
    return "";
  }
  // Updated since this page was opened (tabs keep their page, so an update isn't seen until a reload): say so, and
  // reload when asked, never by itself. Something may be half typed.
  const seen = { floor: "" };
  const isVersion = (v) => /^\d/.test(v);
  const note = document.createElement("div");
  note.className = "toast renew"; note.id = "renew"; note.setAttribute("role", "status"); note.hidden = true;
  const noteSay = document.createElement("span"), noteBtn = document.createElement("button");
  noteBtn.type = "button"; noteBtn.className = "btn primary"; noteBtn.textContent = "Reload";
  note.append(noteSay, noteBtn); document.body.append(note);
  let renewing = 0, stale = "";
  async function renew(force) {
    if (document.hidden || (!force && Date.now() - renewing < 30000)) return;
    renewing = Date.now();
    const a = apps.get(current), old = [];
    const floor = await versionAt("/api/", ["about"]);
    if (isVersion(floor)) { if (!seen.floor) seen.floor = floor; else if (seen.floor !== floor) old.push("floor"); }
    if (a?.frame && a.opened) {
      const v = await versionAt(`/${a.of || a.key}/api/`, ["version", "status"]);
      if (isVersion(v) && v !== a.opened) old.push(a.key);
    }
    if ((a?.key || "") !== current) return renew(true);            // switched meanwhile: look at the one on screen
    stale = old[0] || "";
    noteSay.textContent = stale ? `${stale === "floor" ? "PrintFloor" : a.full} was updated` : "";
    note.hidden = !stale;
  }
  noteBtn.addEventListener("click", () => {
    note.hidden = true;
    if (stale === "floor") location.reload(); else apps.get(stale)?.frame?.contentWindow.location.reload();
  });
  window.addEventListener("focus", () => renew());
  document.addEventListener("visibilitychange", () => renew());
  setInterval(() => renew(), 5 * 60000);
  renew(true);

  // "PrintQueue" is "Queue" in the switch and the menu: every app here starts with Print, so the word only takes room
  const short = (name) => { const s = name.replace(/^print\s*(?=\S)/i, ""); return s[0].toUpperCase() + s.slice(1); };

  function addApp(a, after = null) {
    a = { ...a, full: a.name, name: short(a.name) };
    const b = document.createElement("button");
    b.type = "button";
    b.dataset.mode = "app:" + a.key;
    b.setAttribute("aria-pressed", "false");
    b.textContent = a.name;
    if (a.full !== a.name) b.title = a.full;
    if (after) after.after(b); else seg.appendChild(b);
    apps.set(a.key, { ...a, frame: null, items: null });
  }

  const buttonOf = (key) => seg.querySelector(`[data-mode="app:${key}"]`);
  function phoneList() {                                       // the same list for phones
    const pick = document.getElementById("modePick");
    pick.replaceChildren(...[...seg.querySelectorAll("[data-mode]")].map((b) => new Option(b.textContent, b.dataset.mode)));
    pick.parentNode.hidden = false; window.syncMode?.();
  }
  // An app can have a page that deserves a button of its own. It answers GET api/shell-pages, without a login, with
  // {"pages": [{"key": "notes", "name": "Notes", "path": "notes"}]}: the button comes right after the app's and opens that page.
  async function pagesOf(app) {
    let list = [];
    try {
      const r = await fetch(`/${app.key}/api/shell-pages`, { cache: "no-store", signal: AbortSignal.timeout(8000) });
      if (r.ok && (r.headers.get("content-type") || "").includes("json")) list = (await r.json()).pages;
    } catch (_) { /* not answering, or it has none */ }
    const added = [];
    let after = buttonOf(app.key);
    for (const p of Array.isArray(list) ? list.slice(0, 5) : []) {
      const key = String(p?.key || ""), path = String(p?.path || ""), name = String(p?.name || "").trim().slice(0, 40);
      if (!/^[a-z][a-z0-9-]{0,19}$/.test(key) || !/^[a-z0-9][a-z0-9/_-]{0,60}$/i.test(path) || !name || key === "floor" || key === "settings" || apps.has(key)) continue;
      addApp({ key, name, path, of: app.key }, after);
      after = buttonOf(key); added.push(key);
    }
    if (!added.length) return;
    arrange(); phoneList();
    if (!current && added.includes(/^#([a-z0-9-]+)/.exec(location.hash)?.[1] || (location.hash ? "" : start))) fromAddress(false);     // the address was waiting for this page
    switchSettings();
  }

  // Settings > General > The apps at the top: their order, and what this address opens on
  const opensPick = document.getElementById("opensOn"), orderList = document.getElementById("appOrder");
  const buttons = () => [...seg.querySelectorAll("[data-mode]")], keyOf = (b) => b.dataset.mode.replace(/^app:/, "");
  let order = [];
  function arrange() {                                         // an app that isn't in the order yet goes last
    const at = (b) => { const i = order.indexOf(keyOf(b)); return i < 0 ? 999 : i; };
    if (order.length) seg.append(...buttons().sort((a, b) => at(a) - at(b)));
  }
  async function keep(body) {
    try {
      const r = await fetch("/api/shell/switch", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      return r.ok ? await r.json() : null;
    } catch (_) { return null; }
  }
  function switchSettings() {
    const all = buttons();
    opensPick.replaceChildren(...all.map((b) => new Option(b.textContent, keyOf(b))));
    opensPick.value = start;
    orderList.replaceChildren(...all.map((b, i) => {
      const li = document.createElement("li"), name = document.createElement("span");
      name.textContent = b.textContent;
      li.append(name, ...[[-1, "↑", "Move left", i === 0], [1, "↓", "Move right", i === all.length - 1]].map(([by, sign, what, end]) => {
        const k = document.createElement("button");
        k.type = "button"; k.className = "btn"; k.textContent = sign; k.disabled = end; k.dataset.by = by; k.dataset.key = keyOf(b);
        k.setAttribute("aria-label", `${what}: ${b.textContent}`);
        return k;
      }));
      return li;
    }));
  }
  orderList.addEventListener("click", async (e) => {
    const k = e.target.closest("button");
    if (!k) return;
    const was = order, keys = buttons().map(keyOf), i = keys.indexOf(k.dataset.key), to = i + Number(k.dataset.by);
    if (to < 0 || to >= keys.length) return;
    [keys[i], keys[to]] = [keys[to], keys[i]];
    const show1 = (o) => { order = o; arrange(); phoneList(); switchSettings(); };
    show1(keys);
    const again = orderList.querySelectorAll(`[data-key="${k.dataset.key}"]`);      // the keyboard stays on it
    (again[Number(k.dataset.by) < 0 ? 0 : 1].disabled ? again[Number(k.dataset.by) < 0 ? 1 : 0] : again[Number(k.dataset.by) < 0 ? 0 : 1]).focus();
    if (!await keep({ order: keys }) && order === keys) show1(was.length ? was : keys);
  });
  opensPick.addEventListener("change", async () => {
    const o = await keep({ opens: opensPick.value });
    if (o) start = o.opens;
    opensPick.value = start;                                   // not saved: it shows what it was
  });
  // don't show the printers for a moment first
  const opening = () => document.documentElement.classList.toggle("opening", !location.hash && start !== "floor" && !current);
  const json = (path, none) => fetch(path, { cache: "no-store" }).then((r) => (r.ok ? r.json() : none)).catch(() => none);
  const opens = json("/api/shell/switch", {}).then((o) => { start = o.opens || "floor"; order = o.order || []; document.getElementById("opensAt").textContent = o.address || "this address"; opening(); });

  Promise.all([json("/api/shell/apps", []), opens])
    .then(([list]) => {
      if (!list.length) start = "floor";
      if (!list.length) { window.pfSettings?.route(); return; }                // no apps of your own: no switch, just PrintFloor
      const floorBtn = seg.querySelector('[data-mode="floor"]');
      floorBtn.textContent = "Floor"; floorBtn.title = "PrintFloor";
      for (const a of list) {
        if (a.key === "floor") seg.appendChild(floorBtn);       // PrintFloor's place in the switch
        else addApp(a);
      }
      seg.hidden = false;
      arrange(); phoneList(); switchSettings();
      document.getElementById("opensPart").hidden = false;
      window.pfFind?.start();                  // one search over all of them (find.js)
      fromAddress(false);
      return Promise.all([...apps.values()].map(pagesOf));
    })
    .catch(() => { /* no apps */ })
    .finally(() => document.documentElement.classList.remove("opening"));
})();
