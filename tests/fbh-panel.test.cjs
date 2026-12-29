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
  Object.defineProperty(el, "_desktop", { get: () => !!el._forceDesktop });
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

// ---------------------------------------------------------------- 0.7.0: Reiter Bilanz und Lernstand

const BILANZ = {
  "1d": { range: "26.12.", per: "je Stunde", x: ["0 Uhr", "12 Uhr", "24 Uhr"], days: 1, want: 1, power: 18.3, grid: 14.2, pv: 4.1, heat: 116, env: 97.7, az: 6.3, pv_share: 22,
    bars: Array.from({ length: 24 }, (_, h) => (h === 14 ? [0.73, 0.68] : [0.5, 0])) },
  "7d": { range: "20.–26.12.", per: "je Tag", x: ["20.12.", "23.12.", "26.12."], days: 7, want: 7, power: 139, grid: 114.9, pv: 24.1, heat: 833, env: 694, az: 6.0, pv_share: 17,
    bars: [[16.1, 3.7], [22.5, 2.4], [17.7, 5.0], [17.4, 3.4], [15.4, 2.6], [11.6, 2.9], [14.2, 4.1]] },
  "30d": { range: "seit 14.12.", per: "je Tag", x: ["27.11.", "12.12.", "26.12."], days: 13, want: 30, power: 1252.8, grid: 1212.9, pv: 39.9, heat: 1545, env: 292.2, az: 1.2, pv_share: 3,
    bars: Array.from({ length: 30 }, (_, i) => (i < 17 ? [0, 0] : [15, 3])) },
};
const click = (el, a, v) => el._onClick({ target: { closest: () => ({ dataset: { a, v } }) } });

test("Bilanz: Strom, Arbeitszahl, Wärme, Ring und Verlauf, umschaltbar 1d / 7d / 30d", () => {
  const { el } = env();
  el._s.data = { bilanz: BILANZ };
  let html = el._bilanz();
  for (const part of ["Aus Strom wird Wärme", "18,3 kWh", "× 6,3", "116 kWh", "97,7 kWh", "holt die Wärmepumpe aus der Luft",
    "Woher kommt der Strom", "22 %", "vom Dach", ">4,1<", ">14,2<", "je Stunde", "Linie = 1 kWh", "24 Uhr", "26.12."]) {
    assert.ok(html.includes(part), `fehlt: ${part}`);
  }
  assert.ok(!/CO₂|Ölkessel/.test(html));                                 // so entschieden am 27.12.
  assert.strictEqual((html.match(/class="bz-col"/g) || []).length, 24);
  assert.ok(html.includes('style="width:15.8%"') && html.includes("width:22.4%"));   // Strom ist der kleine Teil der Wärme
  assert.ok(/data-v="1d" aria-pressed="true"/.test(html) && /data-v="7d" aria-pressed="false"/.test(html));
  click(el, "bmode", "7d");
  html = el._bilanz();
  assert.ok(html.includes("139 kWh") && html.includes("833 kWh") && html.includes("20.–26.12.") && html.includes("Linie = 20 kWh"));
  assert.strictEqual((html.match(/class="bz-col"/g) || []).length, 7);
  assert.ok(/data-v="7d" aria-pressed="true"/.test(html));
  click(el, "bmode", "30d");
  html = el._bilanz();
  assert.ok(html.includes("1.545 kWh") && html.includes("seit 14.12.") && html.includes("13 von 30 Tagen gesammelt"));  // sagt, dass erst 13 Tage da sind
  assert.strictEqual((html.match(/class="bz-col"/g) || []).length, 30);
});

test("Bilanz ohne Werte: kein Absturz, keine erfundenen Zahlen", () => {
  const { el } = env();
  el._s.data = { bilanz: null };
  assert.ok(el._bilanz().includes("Noch keine Werte"));
  const zero = { range: "29.12.", per: "je Stunde", x: ["0 Uhr", "12 Uhr", "24 Uhr"], days: 0, want: 1, power: 0, grid: 0, pv: 0, heat: 0, env: 0, az: null, pv_share: null,
    bars: Array.from({ length: 24 }, () => [0, 0]) };
  el._s.data = { bilanz: { "1d": zero, "7d": zero, "30d": zero } };
  const html = el._bilanz();
  assert.ok(html.includes("noch nichts gezählt") && html.includes(">–<") && !html.includes("NaN") && !html.includes("Infinity"));
  el._s.data = { bilanz: { "1d": { ...zero, power: 2.5, grid: 2.5 } } };
  assert.ok(el._bilanz().includes("2,5 kWh Strom, die Wärmemenge fehlt noch"));
});

test("Lernstand: zeigt, was schon entscheidet und was noch lernt", () => {
  const { el } = env();
  el._s.data = { learn: null };
  assert.strictEqual(el._learnCard(), "");
  el._s.data = { learn: {
    heat: { active: false, curve: null, best: null, r2: null, n: 40, need_n: 150 },
    rooms: [
      { unit: "eg_offen", name: "Wohnzimmer", resp: { active: true, gain: 5.3, lag: 9, n: 22, records: 32 } },
      { unit: "thea", name: "Thea", resp: { active: false, gain: null, lag: null, n: 0, records: 3 } },
      { unit: "kueche", name: "Küche", resp: { active: false, gain: 6.6, lag: 3, n: 7, records: 15 } },
    ] } };
  let html = el._learnCard();
  assert.ok(html.includes("40 von 150 Heizstunden") && html.includes("0,53 K je 10 Punkte · 9 h") && html.includes("3 von 8 Schritten") && html.includes("7 von 20 Prüfungen"));
  assert.strictEqual((html.match(/>entscheidet</g) || []).length, 1);
  assert.strictEqual((html.match(/>lernt</g) || []).length, 3);
  el._s.data.learn.heat = { active: true, curve: "gerade von 0 bis 70 %", best: "gerade von 0 bis 70 %", r2: 0.55, n: 307, need_n: 150 };
  html = el._learnCard();
  assert.ok(html.includes("gerade von 0 bis 70 %") && (html.match(/>entscheidet</g) || []).length === 2);
});

test("Bilanz ist als Reiter erreichbar, am Handy und am Desktop", () => {
  const { el } = env();
  el._s.data = { v: 1, bilanz: BILANZ, rooms: [{ slug: "thea" }] };
  el._bilanz = () => "bilanz-inhalt";
  el._s.view = "bilanz";
  el._render();
  assert.ok(el.wrap.html.includes("bilanz-inhalt") && /data-a="view" data-v="bilanz"/.test(el.wrap.html));
  assert.ok(/class="on" data-a="view" data-v="bilanz"/.test(el.wrap.html));
  el._forceDesktop = true;
  el._s.tab = "bilanz";
  el._html = null;
  el._render();
  assert.ok(el.wrap.html.includes("bilanz-inhalt") && /class="on" data-a="tab" data-v="bilanz"/.test(el.wrap.html));
});
