// One live connection per app and browser, shared by all its tabs. One file shared by the PF apps (like pf-ui.js):
// change it in pf-printfloor and copy it.
//
// Over plain http a browser opens at most 6 connections to one address, all tabs together. Every tab holding its own
// live connection for every app used them up, and then nothing on the page could load. Here a SharedWorker (this same
// file) holds the connection and passes the messages on. Browsers without one get a connection per tab, as before.
//
//   const es = pfLive("api/events"); es.onmessage = (m) => …; es.onerror = …; es.onopen = …; es.close();
"use strict";
(() => {
  // An EventSource that also comes back after an answer it takes as final (a 502 while the app restarts).
  function source(url, on) {
    let es = null, timer = 0, wait = 3000, closed = false;
    const open = () => {
      es = new EventSource(url);
      es.onopen = () => { wait = 3000; on("open"); };
      es.onmessage = (m) => on("message", m.data);
      es.onerror = () => {
        on("error");
        if (es.readyState !== 2 || closed) return;          // 2 = given up; otherwise it reconnects by itself
        clearTimeout(timer);
        timer = setTimeout(open, wait);
        wait = Math.min(wait * 2, 30000);
      };
    };
    open();
    return { close() { closed = true; clearTimeout(timer); es.close(); } };
  }

  if (typeof document === "undefined") {                     // ------------------------------------ the shared worker
    // address -> { cur, next }. A tab that joins needs the full picture an app sends first, so it gets a new connection
    // (next); at its first message everyone moves over and the old one closes. Nothing is missed: the new one was
    // already listening before the old one went.
    const streams = new Map();
    const connect = (s, url, port) => {
      const c = { ports: new Set([port]) };
      c.src = source(url, (kind, data) => {
        if (kind === "message" && s.next === c) {
          if (s.cur) { for (const p of s.cur.ports) c.ports.add(p); s.cur.src.close(); }
          s.cur = c; s.next = null;
        }
        for (const p of c.ports) p.postMessage({ kind, data });
      });
      return c;
    };
    const join = (url, port) => {
      let s = streams.get(url);
      if (!s) streams.set(url, s = { cur: null, next: null });
      if (s.next) s.next.ports.add(port);
      else s.next = connect(s, url, port);
    };
    const leave = (port) => {
      for (const [url, s] of streams) {
        for (const k of ["cur", "next"]) {
          const c = s[k];
          if (c && c.ports.delete(port) && !c.ports.size) { c.src.close(); s[k] = null; }
        }
        if (!s.cur && !s.next) streams.delete(url);
      }
    };
    self.onconnect = (e) => {
      const port = e.ports[0];
      port.onmessage = (m) => {
        const { act, url } = m.data;
        if (act === "join") { port.postMessage({ kind: "here" }); join(url, port); }
        else if (act === "leave") leave(port);
        else if (act === "ping") port.postMessage({ kind: "here" });
      };
    };
    return;
  }

  const me = document.currentScript?.src;                    // --------------------------------------------- the page
  window.pfLive = (address) => {
    const url = new URL(address, document.baseURI).href;
    const out = { onopen: null, onmessage: null, onerror: null, close: () => {} };
    const on = (kind, data) => { if (!closed) out[`on${kind}`]?.({ data }); };
    let closed = false, stop = () => {};
    const direct = () => { const s = source(url, on); stop = () => s.close(); };
    const shared = () => {
      const w = new SharedWorker(me, "pf-live");
      let late = 0;
      const post = (act) => w.port.postMessage({ act, url });
      const answer = () => { clearTimeout(late); late = setTimeout(() => { quit(); if (!closed) direct(); }, 5000); };   // no worker there after all
      const beat = setInterval(() => { if (!document.hidden) { answer(); post("ping"); } }, 30000);
      const quit = () => { clearInterval(beat); clearTimeout(late); post("leave"); w.port.close(); };
      w.port.onmessage = (m) => { if (m.data.kind === "here") clearTimeout(late); else on(m.data.kind, m.data.data); };
      w.onerror = () => { quit(); if (!closed) direct(); };
      stop = quit;
      answer();
      post("join");
    };
    const start = () => { try { if (!me || !window.SharedWorker) throw 0; shared(); } catch (_) { direct(); } };
    const bye = (e) => { if (!e.persisted) out.close(); };    // a page kept for "back" stays joined
    addEventListener("pagehide", bye);
    out.close = () => { if (closed) return; closed = true; removeEventListener("pagehide", bye); stop(); };
    start();
    return out;
  };
})();
