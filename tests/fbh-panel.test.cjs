/* Panel: Abfragen, verspätete Antworten und Neuzeichnen. Aufruf: node --test tests/fbh-panel.test.cjs */
const { test } = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const SRC = fs.readFileSync(
  path.join(__dirname, "..", "custom_components", "fbh_smart_balance", "frontend", "fbh-balance-panel.js"), "utf8");

// Kleinstes Umfeld, in dem das Panel läuft: kein Browser, nur was Abfragen und Neuzeichnen brauchen
function env() {
  const listeners = {};
  const doc = {
    hidden: false,
    addEventListener: (t, f) => { (listeners[t] = listeners[t] || new Set()).add(f); },
    removeEventListener: (t, f) => { if (listeners[t]) listeners[t].delete(f); },
  };
  class Wrap {
    constructor() { this.html = ""; this.writes = 0; }
    set innerHTML(v) { this.html = v; this.writes += 1; }
    get innerHTML() { return this.html; }
  }
  class HTMLElement {
    constructor() { this.classList = { toggle() {} }; this.clientWidth = 400; }
    attachShadow() {
      const wrap = new Wrap();
      this.wrap = wrap;
      this.shadowRoot = {
        activeElement: null, innerHTML: "", addEventListener() {},
        querySelector: (sel) => (sel === ".wrap" ? wrap : null),
      };
      return this.shadowRoot;
    }
  }
  let Panel = null;
  const timers = new Map();
  let tid = 0;
  const box = {
    HTMLElement, document: doc, window: { innerWidth: 400 }, console, setTimeout, URL,
    localStorage: { getItem: () => null, setItem() {} },
    customElements: { get: () => Panel, define: (n, c) => { Panel = c; } },
    ResizeObserver: class { observe() {} disconnect() {} },
    setInterval: (f) => { timers.set(++tid, f); return tid; },
    clearInterval: (id) => { timers.delete(id); },
  };
  vm.createContext(box);
  vm.runInContext(SRC, box);
  const calls = [];
  const hass = {
    themes: { darkMode: false },
    callWS(msg) {
      const c = { msg };
      c.promise = new Promise((res, rej) => { c.res = res; c.rej = rej; });
      calls.push(c);
      return c.promise;
    },
  };
  const el = new Panel();
  // die Ansichten selbst sind hier nicht das Thema: ein Wert genügt, um Änderungen zu sehen
  for (const k of ["_home", "_room", "_manifold", "_log", "_settings"]) el[k] = () => `wert=${el._s.data.v}`;
  Object.defineProperty(el, "_desktop", { get: () => false });
  const settle = () => new Promise((r) => setImmediate(r));
  return {
    el, doc, calls, timers, hass, settle,
    tick: () => [...timers.values()].forEach((f) => f()),
    fire: (t) => [...(listeners[t] || [])].forEach((f) => f()),
    polls: () => calls.filter((c) => c.msg.type.endsWith("/state")).length,
  };
}

test("geänderte Werte erscheinen, Unverändertes wird nicht neu aufgebaut", async () => {
  const e = env();
  e.el.connectedCallback();
  e.el.hass = e.hass;
  assert.equal(e.polls(), 1);
  e.calls[0].res({ v: 1 });
  await e.settle();
  const first = e.el.wrap.writes;
  assert.ok(first >= 1 && e.el.wrap.html.includes("wert=1"));
  for (let i = 0; i < 20; i++) {
    e.tick();
    e.calls[e.calls.length - 1].res({ v: 1 });
    await e.settle();
  }
  assert.equal(e.polls(), 21);
  assert.equal(e.el.wrap.writes, first, "gleicher Inhalt: kein Ersetzen");
  e.tick();
  e.calls[e.calls.length - 1].res({ v: 2 });
  await e.settle();
  assert.equal(e.el.wrap.writes, first + 1);
  assert.ok(e.el.wrap.html.includes("wert=2"));
});

test("solange eine Abfrage läuft, startet keine zweite; eine verlorene blockiert nicht ewig", async () => {
  const e = env();
  e.el.connectedCallback();
  e.el.hass = e.hass;
  e.tick(); e.tick(); e.tick();
  assert.equal(e.polls(), 1);
  e.calls[0].res({ v: 1 });
  await e.settle();
  e.tick();
  assert.equal(e.polls(), 2);
  e.el._openT = Date.now() - 61000;        // die zweite kommt nie zurück
  e.tick();
  assert.equal(e.polls(), 3);
});

test("verborgen pausiert, beim Zurückkehren sofort aktuelle Werte", async () => {
  const e = env();
  e.el.connectedCallback();
  e.el.hass = e.hass;
  e.calls[0].res({ v: 1 });
  await e.settle();
  e.doc.hidden = true;
  e.fire("visibilitychange");
  assert.equal(e.timers.size, 0);
  e.el._load();
  assert.equal(e.polls(), 1, "im Hintergrund keine Abfrage");
  e.doc.hidden = false;
  e.fire("visibilitychange");
  assert.equal(e.timers.size, 1);
  assert.equal(e.polls(), 2, "sofort beim Zurückkehren");
});

test("eine verspätete Abfrage überschreibt keine neuere Aktion", async () => {
  const e = env();
  e.el.connectedCallback();
  e.el.hass = e.hass;                       // Abfrage 1 unterwegs
  e.el._call("set_soll", { room: "thea", value: 21 });
  assert.equal(e.calls.length, 2);
  e.calls[1].res({ v: "nach der Aktion" });
  await e.settle();
  e.calls[0].res({ v: "alt" });
  await e.settle();
  assert.equal(e.el._s.data.v, "nach der Aktion");
  assert.ok(e.el.wrap.html.includes("nach der Aktion"));
  // zwei Aktionen kurz nacheinander: es zählt die später gestartete
  e.el._call("set_soll", { room: "thea", value: 21.5 });
  e.el._call("set_soll", { room: "thea", value: 22 });
  e.calls[3].res({ v: "22" });
  await e.settle();
  e.calls[2].res({ v: "21,5" });
  await e.settle();
  assert.equal(e.el._s.data.v, "22");
});

test("Antworten nach dem Schließen zählen nicht, neu geöffnet lädt sofort", async () => {
  const e = env();
  e.el.connectedCallback();
  e.el.hass = e.hass;
  e.el.disconnectedCallback();
  assert.equal(e.timers.size, 0);
  e.calls[0].res({ v: "alte Sitzung" });
  await e.settle();
  assert.equal(e.el._s.data, null);
  e.el.connectedCallback();
  assert.equal(e.polls(), 2);
  e.calls[1].res({ v: "neu" });
  await e.settle();
  assert.equal(e.el._s.data.v, "neu");
  assert.equal(e.timers.size, 1);
});

test("offene Eingabe: keine Abfrage und kein Neuzeichnen, der Entwurf bleibt", async () => {
  const e = env();
  e.el.connectedCallback();
  e.el.hass = e.hass;
  e.calls[0].res({ v: 1 });
  await e.settle();
  e.tick();                                 // Abfrage 2 startet, dann beginnt die Eingabe
  e.el._s.note = "Entwurf";
  const before = e.el.wrap.writes;
  e.calls[1].res({ v: 2 });
  await e.settle();
  assert.equal(e.el.wrap.writes, before, "während der Eingabe wird nichts ersetzt");
  assert.equal(e.el._s.note, "Entwurf");
  e.tick(); e.tick();
  assert.equal(e.polls(), 2, "während der Eingabe keine neue Abfrage");
  e.el._s.note = "";                        // verworfen
  e.tick();
  assert.equal(e.polls(), 3);
  e.calls[2].res({ v: 3 });
  await e.settle();
  assert.ok(e.el.wrap.html.includes("wert=3"));
});

test("Fehler einer Aktion wird gezeigt, ein kurzer Aussetzer der Abfrage nicht", async () => {
  const e = env();
  e.el.connectedCallback();
  e.el.hass = e.hass;
  e.calls[0].res({ v: 1 });
  await e.settle();
  e.tick();
  e.calls[1].rej({ message: "Verbindung weg" });
  await e.settle();
  assert.equal(e.el._s.error, "");
  assert.equal(e.el._s.offline, false);
  assert.equal(e.el._s.data.v, 1);
  e.el._call("set_pct", { valve: 7, pct: 10 });
  e.calls[2].rej({ message: "Nicht gesetzt: Gesamtdurchfluss schon an der Grenze von 30 %" });
  await e.settle();
  assert.ok(e.el._s.error.includes("Gesamtdurchfluss"));
  assert.ok(e.el.wrap.html.includes("Gesamtdurchfluss"));
  e.el._lastOk = Date.now() - 130000;       // seit über 2 min keine Daten
  e.tick();
  e.calls[3].rej({ message: "weg" });
  await e.settle();
  assert.equal(e.el._s.offline, true);
});
