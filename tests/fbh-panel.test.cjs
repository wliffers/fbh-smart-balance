/* Panel: Abfragen, verspätete Antworten und Neuzeichnen. Aufruf: node --test tests/fbh-panel.test.cjs */
const { test } = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const SRC = fs.readFileSync(
  path.join(__dirname, "..", "custom_components", "fbh_smart_balance", "frontend", "fbh-balance-panel.js"), "utf8");

// Kleinstes Umfeld, in dem das Panel läuft: kein Browser, nur was Abfragen und Neuzeichnen brauchen
function env(extra = {}) {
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
    ...extra,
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

test("Lernstand: berechnete Haltestellung und Tagestief je Raum", () => {
  const { el } = env();
  const resp = { active: false, gain: null, lag: null, n: 0, records: 3 };
  const base = { n: 3, same: 3, tage: 9, src: "Tage", reach: "", min: 22, max: 60, run: 41, jetzt: 60 };
  el._s.data = { learn: {
    heat: { active: true, curve: "gerade von 0 bis 60 %", best: null, r2: 0.5, n: 345, need_n: 150 },
    rooms: [
      { unit: "wohnzimmer_elw", name: "Wohnzimmer ELW", resp, halt: { ...base, pct: 44, low: -0.3 } },
      { unit: "kueche", name: "Küche", resp, halt: { ...base, pct: 13, reach: "min", min: 30, low: 0.9, jetzt: 30 } },
      { unit: "thea", name: "Thea", resp, halt: { ...base, pct: 60, reach: "max", low: null } },
      { unit: "bad_elw", name: "Bad ELW", resp, halt: { ...base, pct: 53, src: "Wetter", low: 0, jetzt: 55 } },
      { unit: "badezimmer", name: "Badezimmer", resp, halt: { pct: null, n: 0, tage: 1, src: null, reach: "", low: null } },
      { unit: "buero_fia", name: "Büro Fia", resp },
      { unit: "eg_offen", name: "Wohnzimmer", resp, halt: { ...base, pct: 62, same: 1, low: 0.1, jetzt: 80 } },
      { unit: "diele_og", name: "Diele OG", resp, halt: { ...base, pct: 31, same: 2, low: 0.2, jetzt: 30 } },
      { unit: "schlafzimmer", name: "Schlafzimmer", resp, halt: { ...base, pct: 33, same: 0, src: "Wetter", low: 0.2, jetzt: 30 } },
    ] } };
  const html = el._learnCard();
  // zwei von drei Tagen liefen an einem anderen Soll: das steht dabei
  assert.ok(html.includes("Haltestellung 62 % (vom alten Soll umgerechnet) · jetzt 80 % · Tagestief +0,1 K"), html);
  assert.ok(html.includes("Haltestellung 31 % · jetzt 30 %") && html.includes("Haltestellung 33 % nach Wetter · jetzt 30 %"));
  assert.strictEqual((html.match(/umgerechnet/g) || []).length, 1);
  assert.ok(html.includes("Haltestellung 44 % · jetzt 60 % · Tagestief −0,3 K"), html);
  assert.ok(html.includes("Haltestellung unter dem Mindest-Stellwert (30 %) · Tagestief +0,9 K"));
  assert.ok(html.includes("Haltestellung über voll offen (60 %)<"));
  assert.ok(html.includes("Haltestellung 53 % nach Wetter · jetzt 55 % · Tagestief ±0,0 K"));
  assert.ok(html.includes("Haltestellung: 1 von 3 Tagen"));
  assert.strictEqual((html.match(/Haltestellung/g) || []).length, 8);       // ohne Angabe keine Zeile
  assert.ok(!html.includes("undefined") && !html.includes("null") && !html.includes("NaN"));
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


// ---------------------------------------------------------------- 0.7.2: Hausnetz oben im Reiter Bilanz

const SKALA = { az: [2.0, 7.0], steps: [60.0, 0.0], starts: [26.0, 2.0] };
const NET = {
  "1d": { vals: { az: 3.9, pv: 4, kalt: 95, warm: 33, steps: 21.0, starts: 12.0 }, pct: [38.0, 4.0, 95.0, 33.0, 65.0, 58.3],
    tage: { u: 1, c: 1, want: 1 }, je_tag: false, run_h: 17.0, aussen: 4.7, band: [0.1, 0.3], skala: SKALA,
    top: { kalt: [["Thea", 3.3], ["Bad ELW", 2.5]], warm: [["Büro Fia", 17.3], ["Küche", 17.3], ["Badezimmer", 14.7]], steps: [["Wohnzimmer ELW", 7], ["Wohnzimmer", 6], ["Thea", 5]] } },
  "7d": { vals: { az: 5.4, pv: 11, kalt: 90, warm: 40, steps: 21.4, starts: 3.7 }, pct: [68.0, 11.0, 90.0, 40.0, 64.3, 92.9],
    tage: { u: 7, c: 6, want: 7 }, je_tag: true, run_h: 20.6, aussen: 8.0, band: [0.1, 0.3], skala: SKALA,
    top: { kalt: [["Bad ELW", 48.9], ["Thea", 40.5], ["Wohnzimmer ELW", 14.8]], warm: [["Büro Fia", 160.8], ["Küche", 156.8], ["Badezimmer", 118.9]], steps: [["Wohnzimmer ELW", 44], ["Wohnzimmer", 38], ["Bad ELW", 33]] } },
  "30d": { vals: { az: 5.8, pv: 14, kalt: 87, warm: 53, steps: 9.4, starts: 3.7 }, pct: [76.0, 14.0, 87.0, 53.0, 84.3, 92.9],
    tage: { u: 22, c: 6, want: 30 }, je_tag: true, run_h: 20.6, aussen: 8.0, band: [0.1, 0.3], skala: SKALA,
    top: { kalt: [["Bad ELW", 152.2]], warm: [], steps: [] } },
};
const withNet = (net = NET) => Object.fromEntries(Object.entries(BILANZ).map(([k, m]) => [k, net[k] ? { ...m, net: net[k] } : m]));
// Punkt auf Achse i (im Uhrzeigersinn ab oben) bei pct Prozent: Mitte 163/152, Radius 90, nie unter 4 %
const netPt = (i, pct) => {
  const a = ((-90 + 60 * i) * Math.PI) / 180, r = (90 * Math.max(4, pct)) / 100;
  return `${(163 + r * Math.cos(a)).toFixed(1)},${(152 + r * Math.sin(a)).toFixed(1)}`;
};
const netPts = (vals) => vals.map((v, i) => netPt(i, v)).join(" ");
const between = (html, a, b) => { const i = html.indexOf(a); return html.slice(i, html.indexOf(b, i)); };

test("Hausnetz: steht ganz oben, sechs Achsen mit Werten, Fläche und Vergleich, darunter die gewählte Achse", () => {
  const { el } = env();
  el._s.data = { bilanz: withNet() };
  const html = el._bilanz();
  const at = (t) => html.indexOf(t);
  assert.ok(at("<h2>Bilanz</h2>") >= 0 && at("<h2>Bilanz</h2>") < at("Wie gut heizt das Haus"));
  assert.ok(at("Wie gut heizt das Haus") < at("Aus Strom wird Wärme") && at("Aus Strom wird Wärme") < at("Woher kommt der Strom"));   // der Rest wie gehabt, darunter
  for (const part of ["18,3 kWh", "× 6,3", "116 kWh", "22 %", "je Stunde"]) assert.ok(html.includes(part), `fehlt: ${part}`);
  const labels = [...html.matchAll(/data-a="baxis" data-v="(\d)" aria-pressed="(true|false)"[^>]*><span>([^<]+)<\/span><b>([^<]+)<\/b>/g)].map((m) => m.slice(1));
  assert.deepStrictEqual(labels, [["0", "false", "Arbeitszahl", "3,9"], ["1", "false", "Vom Dach", "4 %"], ["2", "false", "Nie zu kalt", "95 %"],
    ["3", "true", "Nicht zu warm", "33 %"], ["4", "false", "Ventilruhe", "21"], ["5", "false", "Wenig Takten", "12"]]);
  // Fläche: heute. Gestrichelt: die sieben Tage. Oben (Arbeitszahl 3,9 auf der Skala 2…7 = 38 %) liegt 34,2 unter der Mitte
  assert.strictEqual(netPt(0, 38), "163.0,117.8");
  assert.ok(html.includes(`<polygon class="now" points="${netPts(NET["1d"].pct)}">`), "Fläche");
  assert.ok(html.includes(`<polygon class="ref" points="${netPts(NET["7d"].pct)}">`), "Vergleich");
  assert.strictEqual((html.match(/<circle class="dot"/g) || []).length, 6);
  assert.ok(html.includes(`<circle class="sel" cx="163.0" cy="181.7" r="6">`) && html.includes(`<circle class="pulse" cx="163.0" cy="181.7" r="7">`));
  assert.ok(html.includes(`<polygon class="ring out" points="${netPts([100, 100, 100, 100, 100, 100])}">`));
  assert.ok(/aria-label="Netz mit sechs Achsen für heute, außen ist besser: Arbeitszahl 3,9, Vom Dach 4 %, Nie zu kalt 95 %, Nicht zu warm 33 %, Ventilruhe 21, Wenig Takten 12"/.test(html));
  const leg = between(html, 'class="bz-netleg', "</div>");
  assert.ok(leg.indexOf("heute") < leg.indexOf("7 Tage") && leg.includes("außen = besser"));
  // darunter: die gewählte Achse, am Anfang „Nicht zu warm“
  const d = between(html, 'class="bz-netd"', "Aus Strom wird Wärme");
  for (const part of ['<div class="t">Nicht zu warm</div>', "Mitte 0 % · außen 100 %", "<b>33 %</b>", "der Raumstunden nicht über Soll (+0,3 K)",
    '<div class="on"><span>heute</span><b>33 %</b></div>', '<div class=""><span>7 Tage</span><b>40 %</b></div>', '<div class=""><span>30 Tage</span><b>53 %</b></div>',
    "Am längsten über Soll: Büro Fia 17,3 h, Küche 17,3 h, Badezimmer 14,7 h."]) assert.ok(d.includes(part), `fehlt: ${part}`);
  assert.ok(!/NaN|undefined|null|Infinity/.test(between(html, "Wie gut heizt das Haus", "Aus Strom wird Wärme")));
});

test("Hausnetz: Achse antippen erklärt sie, Zeitraum wechseln zeigt dessen Werte", () => {
  const { el } = env();
  el._s.data = { bilanz: withNet() };
  const detail = () => between(el._bilanz(), 'class="bz-netd"', "Aus Strom wird Wärme");
  const want = (axis, parts) => { click(el, "baxis", String(axis)); const d = detail(); for (const p of parts) assert.ok(d.includes(p), `Achse ${axis} fehlt: ${p}\n${d}`); };
  want(0, ['<div class="t">Arbeitszahl</div>', "Mitte 2 · außen 7", "<b>3,9</b>", "kWh Wärme je kWh Strom", "116 kWh Wärme aus 18,3 kWh Strom, außen im Mittel 4,7 °C."]);
  want(1, ["Vom Dach", "Mitte 0 % · außen 100 %", "<b>4 %</b>", "des Heizstroms", "4,1 von 18,3 kWh Heizstrom kamen vom Dach, der Rest aus dem Netz."]);
  want(2, ["Nie zu kalt", "<b>95 %</b>", "der Raumstunden nicht unter Soll (−0,1 K)", "Am längsten unter Soll: Thea 3,3 h, Bad ELW 2,5 h."]);
  want(4, ["Ventilruhe", "Mitte 60 · außen 0", "<b>21</b>", "Stellschritte heute", "Die meisten Schritte der Automatik: Wohnzimmer ELW 7, Wohnzimmer 6, Thea 5."]);
  want(5, ["Wenig Takten", "Mitte 26 · außen 2", "<b>12</b>", "Verdichterstarts heute", "Laufzeit heute 17,0 h.", "<span>7 Tage</span><b>3,7</b>"]);
  assert.ok(/data-v="5" aria-pressed="true"/.test(el._bilanz()) && /class="bz-ax on" data-a="baxis" data-v="5"/.test(el._bilanz()));
  assert.ok(el._bilanz().includes(`<circle class="sel" cx="${netPt(5, 58.3).split(",")[0]}" cy="${netPt(5, 58.3).split(",")[1]}"`));   // die Marke sitzt auf der gewählten Achse
  // sieben Tage: Zählwerte je Tag, ab 10 ohne Nachkommastelle, und der Hinweis, wenn Tage fehlen
  click(el, "bmode", "7d");
  let html = el._bilanz();
  assert.ok(html.includes("<span>Ventilruhe</span><b>21</b>") && html.includes("<span>Wenig Takten</span><b>3,7</b>") && html.includes("<span>Arbeitszahl</span><b>5,4</b>"));
  assert.ok(html.includes(`<polygon class="now" points="${netPts(NET["7d"].pct)}">`) && html.includes(`<polygon class="ref" points="${netPts(NET["1d"].pct)}">`));
  const leg = between(html, 'class="bz-netleg', "</div>");
  assert.ok(leg.indexOf("7 Tage") < leg.indexOf("heute") && leg.indexOf("7 Tage") >= 0);       // jetzt ist heute der Vergleich
  let d = detail();
  for (const p of ["Verdichterstarts je Tag", "Laufzeit im Mittel 20,6 h je Tag. Gezählt an 6 von 7 Tagen.", '<div class="on"><span>7 Tage</span><b>3,7</b></div>', '<div class=""><span>heute</span><b>12</b></div>']) assert.ok(d.includes(p), `7d fehlt: ${p}\n${d}`);
  want(4, ["Stellschritte je Tag", "Die meisten Schritte der Automatik: Wohnzimmer ELW 44, Wohnzimmer 38, Bad ELW 33."]);
  assert.ok(!detail().includes("Gezählt an"));                           // alle sieben Tage gezählt: kein Hinweis
  want(2, ["Am längsten unter Soll: Bad ELW 49 h, Thea 41 h, Wohnzimmer ELW 14,8 h."]);      // ab 20 Stunden ohne Nachkommastelle
  // dreißig Tage: unter 10 je Tag mit einer Stelle, leere Listen in Worten
  click(el, "bmode", "30d");
  html = el._bilanz();
  assert.ok(html.includes("<span>Ventilruhe</span><b>9,4</b>") && html.includes("seit 14.12."));
  want(2, ["Am längsten unter Soll: Bad ELW 152 h. Gezählt an 22 von 30 Tagen."]);
  want(3, ["Kein Raum war über Soll. Gezählt an 22 von 30 Tagen."]);
  want(4, ["Die Automatik hat kein Ventil verstellt. Gezählt an 22 von 30 Tagen."]);
  // ein unsinniger Wert im Zustand: zurück auf die Achse vom Anfang
  for (const bad of [9, -1, NaN, "x"]) { el._s.baxis = bad; assert.ok(detail().includes('<div class="t">Nicht zu warm</div>'), String(bad)); }
});

test("Hausnetz ohne Werte: nichts Erfundenes, kein Absturz, und ohne Netz bleibt die Bilanz wie gehabt", () => {
  const { el } = env();
  el._s.data = { bilanz: BILANZ };                                       // Backend ohne Netz (oder das Netz hat sich verrechnet)
  let html = el._bilanz();
  assert.ok(!html.includes("Wie gut heizt das Haus") && !html.includes("bz-net") && html.includes("Aus Strom wird Wärme") && html.includes("Woher kommt der Strom"));
  for (const broken of [{ pct: "x", vals: {} }, { pct: [1, 2, 3], vals: {} }, { pct: [1, 2, 3, 4, 5, 6] }, null, 5]) {
    el._s.data = { bilanz: { ...BILANZ, "1d": { ...BILANZ["1d"], net: broken } } };
    html = el._bilanz();
    assert.ok(!html.includes("Wie gut heizt das Haus") && html.includes("Aus Strom wird Wärme"), JSON.stringify(broken));
  }
  // noch nichts gezählt: Striche statt Zahlen, die Fläche bleibt als kleiner Rest in der Mitte
  const none = { vals: { az: null, pv: null, kalt: null, warm: null, steps: null, starts: null }, pct: [null, null, null, null, null, null],
    tage: { u: 0, c: 0, want: 1 }, je_tag: false, run_h: null, aussen: null, band: [0.1, 0.3], skala: SKALA, top: { kalt: [], warm: [], steps: [] } };
  const zero = { range: "29.12.", per: "je Stunde", x: ["0 Uhr", "12 Uhr", "24 Uhr"], days: 0, want: 1, power: 0, grid: 0, pv: 0, heat: 0, env: 0, az: null, pv_share: null,
    bars: Array.from({ length: 24 }, () => [0, 0]) };
  el._s.data = { bilanz: { "1d": { ...zero, net: none }, "7d": { ...zero, net: none }, "30d": zero } };
  const notes = [];
  for (let i = 0; i < 6; i += 1) {
    el._s.baxis = i;
    html = el._bilanz();
    const card = between(html, "Wie gut heizt das Haus", "Aus Strom wird Wärme");
    assert.ok(!/NaN|undefined|null|Infinity/.test(card), `Achse ${i}: ${card}`);
    assert.strictEqual((card.match(/<b>–<\/b>/g) || []).length, 6 + 1 + 3, `Achse ${i}`);     // sechs Achsen, die große Zahl, drei Zellen
    notes.push(between(card, 'class="bz-nnote">', "</div>").replace('class="bz-nnote">', ""));
  }
  assert.deepStrictEqual(notes, ["Für die Arbeitszahl fehlen noch Strom oder Wärmemenge.", "Noch kein Heizstrom gezählt.", "Noch keine Messpunkte mit Automatik.",
    "Noch keine Messpunkte mit Automatik.", "Noch keine Stellschritte gezählt.", "Die Starts des Verdichters sind noch nicht gezählt."]);
  assert.ok(html.includes(`<polygon class="now" points="${netPts([0, 0, 0, 0, 0, 0])}">`) && netPt(0, 0) === "163.0,148.4");
  // der Vergleichszeitraum hat kein Netz: keine gestrichelte Linie, kein Eintrag in der Legende
  el._s.data = { bilanz: withNet({ "1d": NET["1d"] }) };
  html = el._bilanz();
  assert.ok(html.includes("Wie gut heizt das Haus") && !html.includes('<polygon class="ref"') && !html.includes('<i class="ref">') && html.includes("<span>7 Tage</span><b>–</b>"));
  // Werte über die Skala hinaus bleiben im Netz, Raumnamen kommen als Text an
  const odd = { ...NET["1d"], pct: [140, -20, 95, 33, 65, 58.3], top: { ...NET["1d"].top, warm: [["<img src=x>", 2]] } };
  el._s.data = { bilanz: withNet({ "1d": odd, "7d": { ...NET["7d"], pct: [150, 11.0, 90.0, 40.0, 64.3, null] } }) };
  el._s.baxis = 3;
  html = el._bilanz();
  assert.ok(html.includes(`<polygon class="now" points="${netPts([100, 0, 95, 33, 65, 58.3])}">`));
  assert.ok(html.includes(`<polygon class="ref" points="${netPts([100, 11.0, 90.0, 40.0, 64.3, 0])}">`));   // der Vergleich genauso
  el._s.data = { bilanz: withNet({ "1d": odd, "7d": { ...NET["7d"], pct: [1, 2] } }) };                        // Vergleich kaputt: ohne ihn
  html = el._bilanz();
  assert.ok(html.includes("Wie gut heizt das Haus") && !html.includes('<polygon class="ref"') && !html.includes('<i class="ref">'));
  assert.ok(html.includes("Am längsten über Soll: &lt;img src=x&gt; 2,0 h.") && !html.includes("<img"));
});

test("Hausnetz: beim Wechsel wandert die Fläche zu den neuen Werten; ohne Bewegung steht sie sofort", () => {
  const frames = [];
  let clock = 1000, reduce = false, cancelled = [];
  const extra = {
    requestAnimationFrame: (f) => { frames.push(f); return frames.length; },
    cancelAnimationFrame: (id) => { cancelled.push(id); frames[id - 1] = null; },
    performance: { now: () => clock },
    matchMedia: (q) => ({ matches: reduce && q.includes("reduce") }),
  };
  const { el } = env(extra);
  const mk = () => ({ isConnected: true, set: [], setAttribute(k, v) { this.set.push([k, v]); } });
  let parts = null;
  const box = { querySelector: (sel) => parts[sel] || null, querySelectorAll: () => parts.dots };
  el.shadowRoot.querySelector = (sel) => (sel === ".wrap" ? el.wrap : sel === ".bz-net" && el.wrap.html.includes('class="bz-net"') ? box : null);
  const fresh = () => { parts = { "polygon.now": mk(), "circle.sel": mk(), "circle.pulse": mk(), dots: [mk(), mk(), mk(), mk(), mk(), mk()] }; };
  const runFrame = (ms) => { clock += ms; const f = frames[frames.length - 1]; frames[frames.length - 1] = null; if (f) f(clock); };
  const pending = () => frames.filter(Boolean).length;
  el._s.data = { v: 1, bilanz: withNet(), rooms: [{ slug: "thea" }] };
  el._s.view = "bilanz";
  fresh();
  el._render();
  assert.ok(el.wrap.html.includes("Wie gut heizt das Haus"));
  assert.strictEqual(pending(), 0);                                      // erstes Anzeigen: steht sofort
  assert.deepStrictEqual(parts["polygon.now"].set, []);
  // 7 Tage: sofort zurück auf den alten Stand, dann in 450 ms zu den neuen Werten
  fresh();
  click(el, "bmode", "7d");
  assert.ok(el.wrap.html.includes(`<polygon class="now" points="${netPts(NET["7d"].pct)}">`));      // im Seitentext stehen schon die neuen Werte
  assert.deepStrictEqual(parts["polygon.now"].set, [["points", netPts(NET["1d"].pct)]]);
  assert.strictEqual(pending(), 1);
  runFrame(150);
  const mid = parts["polygon.now"].set[1][1].split(" ").map((p) => p.split(",").map(Number));
  const a = netPts(NET["1d"].pct).split(" ").map((p) => p.split(",").map(Number)), b = netPts(NET["7d"].pct).split(" ").map((p) => p.split(",").map(Number));
  assert.ok(mid[0][1] < a[0][1] && mid[0][1] > b[0][1], "Arbeitszahl unterwegs zwischen alt und neu");
  assert.ok(Math.abs(mid[0][1] - a[0][1]) > Math.abs(mid[0][1] - b[0][1]), "am Anfang schneller als am Ende");
  assert.strictEqual(pending(), 1);
  runFrame(400);                                                         // über das Ende hinaus: genau die neuen Werte, dann Ruhe
  assert.strictEqual(parts["polygon.now"].set.at(-1)[1], netPts(NET["7d"].pct));
  assert.strictEqual(pending(), 0);
  // die sechs Punkte und die Marke der gewählten Achse (unten) laufen mit
  const lastDot = (i) => [parts.dots[i].set.at(-2)[1], parts.dots[i].set.at(-1)[1]].join(",");
  for (let i = 0; i < 6; i += 1) assert.strictEqual(lastDot(i), netPt(i, NET["7d"].pct[i]));
  for (const k of ["circle.sel", "circle.pulse"]) assert.strictEqual([parts[k].set.at(-2)[1], parts[k].set.at(-1)[1]].join(","), netPt(3, NET["7d"].pct[3]));
  // nur eine andere Achse gewählt: die Fläche bleibt, nichts wandert
  fresh();
  click(el, "baxis", "0");
  assert.strictEqual(pending(), 0);
  assert.deepStrictEqual(parts["polygon.now"].set, []);
  // mitten in der Bewegung noch einmal gewechselt: die alte endet, die neue beginnt dort, wo die Fläche gerade ist
  fresh();
  click(el, "bmode", "30d");
  runFrame(150);
  const halfway = parts["polygon.now"].set.at(-1)[1];
  const id = frames.length;
  fresh();
  click(el, "bmode", "1d");
  assert.ok(cancelled.includes(id) && pending() === 1);
  assert.strictEqual(parts["polygon.now"].set[0][1], halfway);
  runFrame(500);
  assert.strictEqual(parts["polygon.now"].set.at(-1)[1], netPts(NET["1d"].pct));
  // die Seite wurde inzwischen neu aufgebaut (die alte Fläche hängt nicht mehr im Dokument): nichts mehr anfassen
  fresh();
  click(el, "bmode", "7d");
  parts["polygon.now"].isConnected = false;
  const before = parts["polygon.now"].set.length;
  runFrame(100);
  assert.strictEqual(parts["polygon.now"].set.length, before);
  assert.strictEqual(pending(), 0);
  // Bewegung im System abgeschaltet: die neuen Werte stehen sofort
  reduce = true;
  fresh();
  click(el, "bmode", "30d");
  assert.strictEqual(pending(), 0);
  assert.deepStrictEqual(parts["polygon.now"].set, []);
  reduce = false;
  // anderer Reiter und zurück: kein Nachlaufen
  el._s.view = "home";
  el._render();
  fresh();
  el._s.bmode = "1d";
  el._s.view = "bilanz";
  el._render();
  assert.strictEqual(pending(), 0);
  assert.deepStrictEqual(parts["polygon.now"].set, []);
  // Panel geschlossen, während die Fläche wandert: der nächste Schritt wird abgesagt
  fresh();
  click(el, "bmode", "7d");
  const open = frames.length;
  el.disconnectedCallback();
  assert.ok(cancelled.includes(open) && pending() === 0);
});

test("Hausnetz: ohne Browser-Uhr (altes Gerät) kommt die Seite trotzdem, die Werte stehen sofort", () => {
  const { el } = env();                                                  // kein requestAnimationFrame, kein performance, kein matchMedia
  const touched = [];
  const part = { isConnected: true, setAttribute: (k, v) => touched.push([k, v]) };
  const box = { querySelector: () => part, querySelectorAll: () => [part, part, part, part, part, part] };
  el.shadowRoot.querySelector = (sel) => (sel === ".wrap" ? el.wrap : sel === ".bz-net" && el.wrap.html.includes('class="bz-net"') ? box : null);
  el._s.data = { v: 1, bilanz: withNet(), rooms: [{ slug: "thea" }] };
  el._s.view = "bilanz";
  el._render();
  click(el, "bmode", "7d");                                              // die Fläche im Dokument ist da, nur wandern kann sie nicht
  click(el, "baxis", "5");
  assert.ok(el.wrap.html.includes("Verdichterstarts je Tag") && el.wrap.html.includes(`<polygon class="now" points="${netPts(NET["7d"].pct)}">`));
  assert.deepStrictEqual(touched, []);
  assert.deepStrictEqual(Array.from(el._netShown), NET["7d"].pct);
});
