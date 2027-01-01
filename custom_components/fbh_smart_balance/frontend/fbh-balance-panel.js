/* FBH Smart Balance – Seitenleisten-Panel für Home Assistant */
const DOMAIN = "fbh_smart_balance";

const esc = (s) =>
  String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const num = (v, d = 1) => (v === null || v === undefined || Number.isNaN(v) ? "–" : Number(v).toFixed(d).replace(".", ","));
const clamp = (x, a, b) => Math.min(b, Math.max(a, x));
const TOL = 0.3;
// Aktor und Kanal je Ventil (Verdrahtung am Verteiler)
const CHAN = { 7: "1A", 4: "1B", 8: "1C", 16: "1D", 13: "1E", 5: "1F", 10: "1G", 12: "1H", 3: "2A", 6: "2B", 9: "2C", 14: "2D", 1: "2E", 2: "2F", 11: "2G", 15: "2H" };
const svg = (p, w = 16) => `<svg aria-hidden="true" width="${w}" height="${w}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${p}</svg>`;
const I = {
  window: '<rect x="4" y="3" width="16" height="18" rx="1"/><path d="M12 3v18M4 12h16"/>',
  air: '<path d="M3 8h10a3 3 0 1 0-3-3M3 16h14a3 3 0 1 1-3 3M3 12h18"/>',
  learn: '<path d="M4 19V5M4 19h16M8 15l4-5 3 3 5-7"/>',
  pause: '<path d="M8 5v14M16 5v14"/>',
  clock: '<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
  max: '<path d="M12 20V6M6 12l6-6 6 6M5 3h14"/>',
  min: '<path d="M12 4v14M6 12l6 6 6-6M5 21h14"/>',
  up: '<path d="M12 19V5M5 12l7-7 7 7"/>',
  down: '<path d="M12 5v14M5 12l7 7 7-7"/>',
  ok: '<path d="M5 12l5 5 9-10"/>',
  back: '<path d="M15 5l-7 7 7 7"/>',
};
const NAV = {
  home: '<path d="M3 11l9-7 9 7v9H3z"/>',
  valves: '<path d="M3 7h18M6 7v11M10 7v11M14 7v11M18 7v11"/>',
  bilanz: '<path d="M5 19c0-8 5-13 14-14 0 9-5 14-13 14"/><path d="M5 19c3-5 6-8 10-10"/>',
  log: '<path d="M5 4h14v16H5zM9 9h6M9 13h6"/>',
  settings: '<circle cx="5" cy="12" r="1.5"/><circle cx="12" cy="12" r="1.5"/><circle cx="19" cy="12" r="1.5"/>',
};
const navIcon = (k) => `<svg aria-hidden="true" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">${NAV[k]}</svg>`;
const devColor = (d) => (d === null ? "var(--mut)" : d < -TOL ? "var(--cold)" : d > TOL ? "var(--warm)" : "var(--ok)");
const rlColor = (t) => (t === null || t === undefined ? "var(--mut)" : `hsl(${Math.round(215 - 205 * clamp((t - 21) / 13, 0, 1))} 75% 50%)`);
const ago = (iso) => {
  const m = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 60000));
  return m < 90 ? `${m} min` : `${Math.round(m / 60)} h`;
};
// letzter Schritt der Automatik: Richtung, Betrag, Alter
const stepTag = (v, long = false) => {
  const st = v.step;
  if (!st || !st.d) return "";
  const up = st.d > 0;
  return `<span class="stp" style="color:${up ? "var(--warm)" : "var(--cold)"}" title="Letzter Schritt">${up ? "▲" : "▼"}${Math.abs(st.d)}${long ? " % vor " + ago(st.t) : ""}</span>`;
};
// einmal angelegt statt bei jedem Protokolleintrag neu (auf dem Wandtablet spürbar)
const fmtClock = new Intl.DateTimeFormat("de-DE", { hour: "2-digit", minute: "2-digit" });
const fmtStamp = new Intl.DateTimeFormat("de-DE", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
const POLL_MS = 30000;
// Energie: ab 100 kWh ohne Nachkommastelle, mit Tausenderpunkt
const kwh = (v) => (v === null || v === undefined ? "–" : v >= 100 ? Math.round(v).toLocaleString("de-DE") : num(v, 1));

// Hausnetz im Reiter Bilanz (0.7.2): sechs Achsen im Uhrzeigersinn ab oben, außen ist besser.
// Feld der Beschriftung je Achse: links, oben, Breite (in einer Fläche von 326 x 306), Ausrichtung
const NET_W = 326, NET_H = 306, NET_CX = 163, NET_CY = 152, NET_R = 90;
const NET_AXES = [
  ["Arbeitszahl", 108, 2, 110, "center"], ["Vom Dach", 250, 85, 76, "left"], ["Nie zu kalt", 250, 175, 76, "left"],
  ["Nicht zu warm", 108, 258, 110, "center"], ["Ventilruhe", 0, 175, 76, "right"], ["Wenig Takten", 0, 85, 76, "right"],
];
const NET_SHORT = { "1d": "heute", "7d": "7 Tage", "30d": "30 Tage" };
const none = (v) => v === null || v === undefined || Number.isNaN(v);
// Punkt auf Achse i bei pct Prozent der Länge. Unter 4 % bleibt ein kleiner Rest sichtbar, damit die Fläche nicht verschwindet
const netPoint = (i, pct) => {
  const a = ((-90 + 60 * i) * Math.PI) / 180, r = (NET_R * Math.max(4, none(pct) ? 0 : pct)) / 100;
  return [NET_CX + r * Math.cos(a), NET_CY + r * Math.sin(a)];
};
const netPoly = (vals) => vals.map((v, i) => netPoint(i, v).map((n) => n.toFixed(1)).join(",")).join(" ");
// Wert einer Achse als Text. Zählwerte: heute ganze Zahl, je Tag unter 10 mit einer Nachkommastelle
const netVal = (i, n) => {
  const v = n && n.vals;
  if (!v) return "–";
  if (i === 0) return none(v.az) ? "–" : num(v.az, 1);
  if (i < 4) { const x = [v.pv, v.kalt, v.warm][i - 1]; return none(x) ? "–" : `${Math.round(x)} %`; }
  const x = i === 4 ? v.steps : v.starts;
  return none(x) ? "–" : !n.je_tag || x >= 10 ? String(Math.round(x)) : num(x, 1);
};
const netHours = (h) => `${h >= 20 ? Math.round(h) : num(h, 1)} h`;
const trendArrow = (t) => (t === null || t === undefined ? "" : t > 0.03 ? "↗" : t < -0.03 ? "↘" : "→");

class FbhBalancePanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._s = { data: null, view: "home", room: null, layout: "auto", range: 7, note: "", error: "", tab: "rooms", win: {}, bmode: "1d", baxis: 3 };
    try { this._s.layout = localStorage.getItem("fbh_balance_layout") || "auto"; } catch (e) { /* ignore */ }
    // Gerüst einmal: das Stylesheet wird nicht bei jeder Aktualisierung neu eingelesen, nur der Inhalt wechselt
    this.shadowRoot.innerHTML = `<style>${CSS}</style><div class="wrap"></div>`;
    this._wrap = this.shadowRoot.querySelector(".wrap");
    this._html = null;      // zuletzt gezeigter Inhalt
    this._req = 0;          // laufende Nummer jeder Anfrage
    this._applied = 0;      // Nummer der Anfrage, deren Antwort gerade angezeigt wird
    this._gen = 0;          // Sitzung: wechselt, wenn das Panel geschlossen wird
    this._open = 0;         // Anfragen unterwegs
    this._openT = 0;
    this.shadowRoot.addEventListener("click", (ev) => this._onClick(ev));
    this.shadowRoot.addEventListener("input", (ev) => {
      if (ev.target.dataset.a === "note") this._s.note = ev.target.value;
      else if (ev.target.dataset.a === "win") {
        const first = this._s.win[ev.target.dataset.v] === undefined;
        this._s.win[ev.target.dataset.v] = ev.target.value;
        if (first) { const pos = ev.target.selectionStart; this._render(); const el = this.shadowRoot.querySelector('[data-a="win"]'); if (el) { el.focus(); el.selectionStart = el.selectionEnd = pos; } }
      }
    });
  }

  set hass(h) {
    const first = !this._hass;
    this._hass = h;
    const dark = !!(h && h.themes && h.themes.darkMode);
    if (dark !== this._dark) { this._dark = dark; this.classList.toggle("dark", dark); }
    if (first) this._load();
    const mb = this.shadowRoot.querySelector("ha-menu-button");
    if (mb) mb.hass = h;
  }

  set narrow(n) { this._narrow = n; this._render(); }
  set panel(p) { this._panel = p; }

  connectedCallback() {
    this._onVis = () => this._visible();
    document.addEventListener("visibilitychange", this._onVis);
    this._startTimer();
    if (this._hass) this._load();       // zurück im Panel: sofort den aktuellen Stand
    this._ro = new ResizeObserver(() => {
      const w = this.clientWidth;
      if (Math.abs((this._w || 0) - w) > 40) { this._w = w; this._render(); }
    });
    this._ro.observe(this);
  }

  disconnectedCallback() {
    this._stopTimer();
    document.removeEventListener("visibilitychange", this._onVis);
    this._gen += 1;                     // Antworten, die jetzt noch kommen, gehören zur alten Sitzung
    this._open = 0;                     // und halten die erste Abfrage nach dem Wiederöffnen nicht auf
    if (this._ro) this._ro.disconnect();
    if (this._netRaf && typeof cancelAnimationFrame === "function") cancelAnimationFrame(this._netRaf);
    this._netRaf = 0;
  }

  // Abfragen nur, solange das Panel zu sehen ist. Die Heizung misst und regelt unabhängig davon weiter.
  _startTimer() {
    this._stopTimer();
    if (!document.hidden) this._timer = setInterval(() => this._load(), POLL_MS);
  }

  _stopTimer() {
    if (this._timer) clearInterval(this._timer);
    this._timer = null;
  }

  _visible() {
    if (document.hidden) { this._stopTimer(); return; }
    this._startTimer();
    this._load();
  }

  get _editing() { return !!this._s.note || Object.keys(this._s.win).length > 0; }

  get _desktop() {
    if (this._s.layout === "desktop") return true;
    if (this._s.layout === "mobile") return false;
    return (this.clientWidth || window.innerWidth) >= 900;
  }

  _errText(e) {
    if (!e) return "Unbekannter Fehler";
    if (typeof e === "string") return e;
    if (e.message) return e.message;
    if (e.error && e.error.message) return e.error.message;
    if (e.code) return `Fehler (${e.code})`;
    try { return JSON.stringify(e); } catch (x) { return "Unbekannter Fehler"; }
  }

  async _call(type, extra = {}) {
    if (!this._hass) return;
    const poll = type === "state";
    // eine Anfrage ist unterwegs: keine zweite Abfrage daneben (nach 60 s gilt sie als verloren)
    if (poll && this._open > 0 && Date.now() - this._openT < 60000) return;
    const id = ++this._req;
    const gen = this._gen;
    this._open += 1;
    this._openT = Date.now();
    let data = null;
    let err = null;
    try {
      data = await this._hass.callWS({ type: `${DOMAIN}/${type}`, ...extra });
    } catch (e) {
      err = e || true;
    }
    if (gen !== this._gen) return;          // Panel wurde inzwischen geschlossen oder neu geöffnet
    this._open = Math.max(0, this._open - 1);
    if (err) {
      if (poll) {
        // nur Abfragen: kurze Aussetzer still, Hinweis erst nach über 2 min ohne Daten
        this._s.offline = this._lastOk ? Date.now() - this._lastOk > 120000 : false;
      } else {
        this._s.error = this._errText(err); // echte Aktion: Grund lesbar zeigen
      }
    } else {
      this._lastOk = Date.now();
      this._s.offline = false;
      if (!poll) this._s.error = "";
      // eine verspätete Antwort überschreibt nichts Neueres: es zählt die zuletzt gestartete Anfrage
      if (id > this._applied) {
        this._applied = id;
        this._s.data = data;
        if (poll) this._s.error = "";
      }
    }
    if (poll && this._editing) return;      // Eingabe offen: Anzeige erst nach dem Speichern oder Verwerfen
    this._render();
  }

  _load() { if (!document.hidden && !this._editing) this._call("state"); }

  async _download() {
    try {
      const res = await this._hass.fetchWithAuth(`/api/${DOMAIN}/export?tage=${this._s.range}`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `fbh_protokoll${this._s.range ? "_" + this._s.range + "tage" : ""}.csv`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 5000);
    } catch (e) {
      this._s.error = "Export fehlgeschlagen: " + (e.message || e);
      this._render();
    }
  }

  _onClick(ev) {
    const el = ev.target.closest("[data-a]");
    if (!el) return;
    const a = el.dataset.a;
    const s = this._s;
    const d = s.data;
    const v = el.dataset.v;
    if (a === "layout") { s.layout = v; try { localStorage.setItem("fbh_balance_layout", v); } catch (e) { /* ignore */ } this._render(); }
    else if (a === "tab") { s.tab = v; this._render(); }
    else if (a === "view") { s.view = v; this._render(); }
    else if (a === "room") { s.room = v; s.view = "room"; s.tab = "rooms"; s.win = {}; this._render(); }
    else if (a === "back") { s.view = "home"; this._render(); }
    else if (a === "soll") {
      const r = d.rooms.find((x) => x.slug === v);
      const cur = r.soll === null || r.soll === undefined ? Math.round((r.ist ?? 21) * 2) / 2 : r.soll + Number(el.dataset.d);
      this._call("set_soll", { room: v, value: cur });
    }
    else if (a === "auto") this._call("set_auto", { room: v, on: el.dataset.on === "1" });
    else if (a === "learn") this._call("learn", { valve: Number(v), run: el.dataset.run === "1" });
    else if (a === "autolearn") this._call("set_settings", { settings: { auto_learn: el.dataset.on === "1" } });
    else if (a === "total") this._call("set_safety", { safety: { min_total: clamp((d.settings.safety.min_total || 0) + Number(v), 0, 95) } });
    else if (a === "win-save") { const t = s.win[v]; delete s.win[v]; this._call("set_settings", { settings: { windows: { [v]: t } } }); }
    else if (a === "filter") { s.filter = v; this._render(); }
    else if (a === "air-ask") { s.confirm = { slug: v, name: el.dataset.n }; this._render(); }
    else if (a === "air-no") { s.confirm = null; this._render(); }
    else if (a === "air-yes") { s.confirm = null; this._call("end_air", { room: v }); }
    else if (a === "range") { s.range = Number(v); this._render(); }
    else if (a === "bmode") { s.bmode = v; this._render(); }
    else if (a === "baxis") { s.baxis = Number(v); this._render(); }
    else if (a === "export") this._download();
    else if (a === "note-save") { const t = s.note; s.note = ""; if (t.trim()) this._call("note", { text: t }); else this._render(); }
  }

  // ---------------------------------------------------------------- pieces

  // Ein Raum mit mehreren Fühlern (Zone) wird als ein Raum gezeigt: der erste Fühler führt (die anderen
  // springen nur ein, wenn er fehlt), alle Ventile
  _units() {
    const d = this._s.data;
    if (this._unitsOf === d) return this._unitsList;    // je Datenstand einmal gruppieren
    const seen = new Set();
    const out = [];
    for (const r of d.rooms) {
      if (seen.has(r.unit)) continue;
      seen.add(r.unit);
      const parts = d.rooms.filter((x) => x.unit === r.unit);
      if (parts.length === 1) { out.push(r); continue; }
      const ists = parts.map((x) => x.ist).filter((x) => x !== null && x !== undefined);
      const trends = parts.map((x) => x.trend).filter((x) => x !== null && x !== undefined);
      out.push({ ...r, name: r.zone || r.name, parts,
        valves: parts.flatMap((x) => x.valves),
        ist: ists.length ? ists[0] : null,
        trend: trends.length ? trends[0] : null,
        window: parts.some((x) => x.window) ? true : parts.every((x) => x.window === null) ? null : false,
        airing: parts.some((x) => x.airing), windows: r.windows,
        limit: parts.every((x) => x.limit === parts[0].limit) ? parts[0].limit : null });
    }
    this._unitsOf = d;
    this._unitsList = out;
    return out;
  }

  _unitOf(slug) {
    const r = this._s.data.rooms.find((x) => x.slug === slug) || this._s.data.rooms[0];
    return this._units().find((u) => u.unit === r.unit);
  }

  _dev(r) { return r.ist === null || r.ist === undefined || r.soll === null || r.soll === undefined ? null : r.ist - r.soll; }

  _valve(id) { return this._s.data.valves.find((v) => v.id === id); }

  _bar(v, big = false) {
    const d = this._s.data;
    const p = v.pct === null || v.pct === undefined ? 0 : clamp(v.pct, 0, 100);
    const flowing = d.heating && p > 0;
    const spd = (4.5 - 3.5 * clamp(v.effect ?? 0, 0, 1)).toFixed(1);
    return `<div class="bar${big ? " big" : ""}" role="img" aria-label="V${v.id} ${num(v.pct, 0)} Prozent">
      <div class="min" style="width:${clamp(v.min_pct, 0, 100)}%"></div>
      <div class="fill${flowing ? " flow" : ""}${v.learn ? " learn" : ""}" style="width:${p}%;--spd:${spd}s"></div>
      ${v.base_pct !== null && v.base_pct !== undefined ? `<div class="tick" style="left:calc(${clamp(v.base_pct, 0, 100)}% - 1px)"></div>` : ""}
    </div>`;
  }

  _icons(r) {
    const learn = r.valves.some((id) => this._valve(id).learn);
    return `${r.window ? `<span class="ico amb" title="Fenster offen">${svg(I.window)}</span>` : ""}
      ${r.window_state === "unknown" ? `<span class="ico unk" title="Fensterkontakt meldet nichts">${svg(I.window)}</span>` : ""}
      ${r.airing ? `<button class="ico amb" data-a="air-ask" data-v="${r.slug}" data-n="${esc(r.name)}" title="Lüften — tippen zum Beenden">${svg(r.window ? I.window : I.air)}</button>` : ""}
      ${learn || (r.wait && r.wait.kind === "probe") ? `<span class="ico on" title="Lernt">${svg(I.learn)}</span>` : ""}
      ${r.limit === "cold" ? `<span class="ico cold" title="Ventile voll offen, Raum zu kalt">${svg(I.max)}</span>` : ""}
      ${r.limit === "warm" ? `<span class="ico amb" title="Ventile am Mindestwert, Raum zu warm">${svg(I.min)}</span>` : ""}
      ${r.wait && ["hold", "heat"].includes(r.wait.kind) ? `<span class="ico" title="Automatik wartet">${svg(I.clock)}</span>` : ""}
      ${r.soll !== null && !(r.unit_view.auto || {}).on ? `<span class="ico" title="Automatik aus">${svg(I.pause)}</span>` : ""}`;
  }

  _stepper(r) {
    return `<div class="sstep">
      <button data-a="soll" data-v="${r.slug}" data-d="-0.5" aria-label="${esc(r.name)} kälter">−</button>
      <span class="sv">${r.soll === null || r.soll === undefined ? "–" : num(r.soll)}</span>
      <button data-a="soll" data-v="${r.slug}" data-d="0.5" aria-label="${esc(r.name)} wärmer">+</button></div>`;
  }

  _tiles() {
    const d = this._s.data;
    const ev = d.curve_eval || {};
    const fc = d.forecast;
    const verdict = ev.verdict === "tief" ? ["▲", "var(--cold)"] : ev.verdict === "hoch" ? ["▼", "var(--warm)"] : ev.verdict === "passt" ? ["✓", "var(--ok)"] : ["·", "var(--mut)"];
    return `<div class="tiles">
      <div class="tile"><div class="fine">Außen${fc && fc["12"] !== null && fc["12"] !== undefined ? ` · 12 h ${num(fc["12"])}°` : ""}</div><div class="n">${num(d.outdoor)}°</div></div>
      <div class="tile"><div class="fine">Vorlauf <span style="color:${verdict[1]};font-weight:700">${verdict[0]}</span></div><div class="n" style="color:${d.heating ? "var(--ink)" : "var(--mut)"}">${num(d.vl)}°</div></div>
      <div class="tile"><div class="fine">Durchfluss</div><div class="n">${num(d.safety.total, 0)} %</div></div>
    </div>`;
  }

  _roomCard(r) {
    const dev = this._dev(r);
    return `<div class="rc${this._desktop && this._unitOf(this._s.room).unit === r.unit ? " sel" : ""}" data-a="room" data-v="${r.slug}" role="button" tabindex="0">
      <div class="top"><span class="dot" style="background:${devColor(dev)}"></span>
        <div class="grow"><div class="t">${esc(r.name)}</div></div>
        ${this._icons(r)}
        <div class="ist" style="color:${devColor(dev)}">${num(r.ist)}°</div></div>
      <div class="top" style="margin-top:6px"><div class="grow fine">${trendArrow(r.trend)} ${r.parts ? r.parts.map((x) => num(x.ist) + "°").join(" · ") : ""}</div>${this._stepper(r)}</div>
      ${r.valves.map((id) => { const v = this._valve(id); return `<div class="mini"><span class="vn">V${id}</span>${this._bar(v)}<span class="st">${stepTag(v)}</span><span class="pc">${num(v.pct, 0)} %</span><span class="rl" style="color:${rlColor(v.rl)}">${num(v.rl)}°</span></div>`; }).join("")}
    </div>`;
  }

  _home() {
    return `${this._tiles()}<div class="cap">Räume</div><div class="rooms">${this._units().map((r) => this._roomCard(r)).join("")}</div>`;
  }

  _gauge(r) {
    const dev = this._dev(r);
    if (dev === null) return "";
    const pos = (x) => 50 + clamp(x, -1.5, 1.5) / 1.5 * 50;
    const a = r.unit_view.auto || {};
    const pred = a.on && a.pred !== undefined && a.pred !== null ? a.pred - r.soll : null;
    return `<div class="gauge" role="img" aria-label="Abweichung ${num(dev)} Kelvin">
      <div class="track"></div><div class="band" style="left:${pos(-TOL)}%;width:${pos(TOL) - pos(-TOL)}%"></div>
      ${pred !== null ? `<div class="pr" style="left:${pos(pred)}%" title="Prognose"></div>` : ""}
      <div class="mk" style="left:${pos(dev)}%;background:${devColor(dev)}"></div></div>
      <div class="line fine"><span>−1,5</span><span>${dev > 0 ? "+" : ""}${num(dev)} K ${trendArrow(r.trend)}</span><span>+1,5</span></div>`;
  }

  _waitLine(r) {
    const w = r.wait;
    if (!w) return "";
    const label = { probe: "Tastschritt", learn: "Lernlauf", hold: "Pause", air: "Lüften", heat: "Kein Heizbetrieb" }[w.kind] || "";
    const until = w.until ? " bis " + fmtClock.format(new Date(w.until)) : "";
    return `<div class="setrow" style="min-height:32px"><span class="sub" style="display:flex;gap:6px;align-items:center">${svg(I.clock)} ${label}${until}</span></div>`;
  }

  _curve(v) {
    const vc = v.vcurve;
    if (!vc) return "";
    const W = 260, H = 96, L = 6, B = 6, T = 6, R = 6;
    const x = (p) => L + (p / 100) * (W - L - R), y = (u) => T + (1 - u) * (H - T - B);
    const c = vc.active;
    const f = (p) => (p <= 0 ? 0 : p >= c.p1 ? 1 : p <= c.p0 ? 0.02 : Math.max(0.02, Math.min(1, Math.pow((p - c.p0) / (c.p1 - c.p0), c.g))));
    let path = "";
    for (let p = 0; p <= 100; p += 1) path += `${p ? "L" : "M"}${x(p).toFixed(1)},${y(f(p)).toFixed(1)}`;
    const learned = c.src !== "Annahme";
    const pts = (vc.pts || []).map(([p, q]) => `<circle cx="${x(p)}" cy="${y(Math.min(1.05, q))}" r="3" fill="var(--amb)"/>`).join("");
    const op = v.pct === null || v.pct === undefined ? "" : `<circle cx="${x(v.pct)}" cy="${y(f(v.pct))}" r="5" fill="var(--card)" stroke="var(--ink)" stroke-width="2"/>`;
    const grid = [25, 50, 75].map((p) => `<line x1="${x(p)}" y1="${T}" x2="${x(p)}" y2="${H - B}" stroke="var(--hair)"/>`).join("");
    return `<svg viewBox="0 0 ${W} ${H}" width="100%" style="max-width:360px;margin-top:10px" role="img" aria-label="Kennlinie V${v.id}">
      <rect x="${L}" y="${T}" width="${W - L - R}" height="${H - T - B}" fill="none" stroke="var(--hair)" rx="4"/>${grid}
      <path d="${path}" fill="none" stroke="${learned ? "var(--acc)" : "var(--mut)"}" stroke-width="2.5" ${learned ? "" : 'stroke-dasharray="5 4"'}/>${pts}${op}</svg>`;
  }

  _valveCard(v) {
    const L = v.learn;
    return `<div class="card">
      <div class="vhead"><span class="t">V${v.id}</span><span class="sub grow">${esc(v.schild)}</span>${stepTag(v, true)}<span class="val">${num(v.pct, 0)} %</span></div>
      <div style="margin-top:10px">${this._bar(v, true)}</div>
      <div class="kv">
        <div><div class="n" style="color:${rlColor(v.rl)}">${num(v.rl)}°</div><div class="fine">Rücklauf</div></div>
        <div><div class="n">${num(v.spread)} K</div><div class="fine">Spreizung</div></div>
        <div><div class="n">${v.effect === null || v.effect === undefined ? "–" : Math.round(v.effect * 100) + " %"}</div><div class="fine">Wirkung</div></div>
      </div>
      ${this._curve(v)}
      ${L ? `<div class="steps" role="img" aria-label="Lernlauf Stufe ${L.i + 1} von ${L.n}">${L.steps.map((p, i) => `<i class="${i < L.i ? "done" : i === L.i ? "cur" : ""}"></i>`).join("")}</div>
        <div class="line fine"><span>${L.steps.join(" · ")} %</span><span>${L.min} min</span></div>` : ""}
      <button class="lk" data-a="learn" data-v="${v.id}" data-run="${L ? 0 : 1}">${L ? "Lernlauf stoppen" : "Lernlauf"}</button>
    </div>`;
  }

  _room() {
    const s = this._s;
    const d = s.data;
    const r = this._unitOf(s.room);
    const dev = this._dev(r);
    const a = r.unit_view.auto || {};
    return `${this._desktop ? "" : `<button class="back" data-a="back">${svg(I.back, 18)} Räume</button>`}
      <div class="card">
        <div class="line"><span class="t">${esc(r.name)}</span><span style="display:flex;gap:6px">${this._icons(r)}</span></div>
        <div class="hero"><div class="temp" style="color:${devColor(dev)}">${num(r.ist)}°</div></div>
        ${this._gauge(r)}
        <div class="setrow"><span class="sub">Wunsch</span>${this._stepper(r)}</div>
        ${r.parts ? `<div class="line fine" style="margin-top:4px">${r.parts.map((x) => `<span>${esc(x.name)} ${num(x.ist)}°</span>`).join("")}</div>` : ""}
        <div class="setrow"><span class="sub">Automatik</span>
          <button class="sw${a.on ? " on" : ""}" data-a="auto" data-v="${r.slug}" data-on="${a.on ? 0 : 1}" role="switch" aria-checked="${a.on ? "true" : "false"}" aria-label="Automatik"></button></div>
        ${this._waitLine(r)}
        ${r.window_state === "unknown" ? `<div class="fine" style="color:var(--amb)">Fensterkontakt meldet nichts. Lüften wird nur am Temperaturabfall erkannt.</div>` : ""}
        <div class="winrow"><span class="ico${r.window ? " amb" : r.window_state === "unknown" ? " unk" : ""}">${svg(I.window)}</span>
          <input data-a="win" data-v="${r.slug}" value="${esc(s.win[r.slug] ?? (r.windows || []).join(", "))}" placeholder="binary_sensor.…" aria-label="Fensterkontakte ${esc(r.name)}" autocapitalize="off" autocomplete="off" spellcheck="false">
          ${s.win[r.slug] !== undefined ? `<button class="btn" data-a="win-save" data-v="${r.slug}">OK</button>` : ""}</div>
      </div>
      ${r.valves.map((id) => this._valveCard(this._valve(id))).join("")}`;
  }

  // Verteiler: alle 16 Kreise von links nach rechts, Höhe = Stellwert, Farbe = Rücklauf
  _manifold() {
    const d = this._s.data;
    const top = 34, h = 150, H = 250;
    // drei Punkte je Ventil: gelernte Stufen aus dem Betrieb, alle drei = Kennlinie gelernt
    const learned = (v) => (v.vcurve && v.vcurve.active.src !== "Annahme" ? 3 : Math.min(2, (v.points || []).length));
    const col = (v, i) => {
      const x = 14 + i * 40, p = v.pct === null || v.pct === undefined ? 0 : clamp(v.pct, 0, 100);
      const fh = (p / 100) * h, by = v.base_pct === null || v.base_pct === undefined ? null : top + h - (clamp(v.base_pct, 0, 100) / 100) * h;
      return `<g data-a="room" data-v="${v.room}" style="cursor:pointer">
        <text x="${x + 13}" y="14" font-size="11" font-weight="600" text-anchor="middle" fill="var(--ink)">V${v.id}</text>
        <text x="${x + 13}" y="27" font-size="9" text-anchor="middle" fill="var(--mut)">${CHAN[v.id] || ""}</text>
        <rect x="${x}" y="${top}" width="26" height="${h}" rx="6" fill="var(--chip)"/>
        <rect x="${x}" y="${top + h - fh}" width="26" height="${fh}" rx="6" fill="${v.learn ? "var(--amb)" : rlColor(v.rl)}"/>
        ${by === null ? "" : `<rect x="${x - 3}" y="${by - 1}" width="32" height="2" fill="var(--ink)"/>`}
        <text x="${x + 13}" y="${top + h + 16}" font-size="11" font-weight="600" text-anchor="middle" fill="var(--ink)">${num(v.pct, 0)}</text>
        <text x="${x + 13}" y="${top + h + 31}" font-size="10" text-anchor="middle" fill="${rlColor(v.rl)}">${num(v.rl)}°</text>
        ${[0, 1, 2].map((i) => `<circle cx="${x + 5 + i * 8}" cy="${top + h + 43}" r="2.6" fill="${learned(v) > i ? "var(--acc)" : "none"}" stroke="${learned(v) > i ? "var(--acc)" : "var(--mut)"}" stroke-width="1"/>`).join("")}
        ${v.step && v.step.d ? `<text x="${x + 13}" y="${Math.max(top + 10, top + h - fh - 4)}" font-size="9" font-weight="700" text-anchor="middle" fill="${v.step.d > 0 ? "var(--warm)" : "var(--cold)"}">${v.step.d > 0 ? "▲" : "▼"}${Math.abs(v.step.d)}</text>` : ""}
      </g>`;
    };
    const row = (vs) => `<svg class="man" viewBox="0 0 ${vs.length * 40 + 20} ${H}" role="img" aria-label="Verteiler V${vs[0].id} bis V${vs[vs.length - 1].id}">${vs.map(col).join("")}</svg>`;
    const rows = this._desktop ? row(d.valves) : row(d.valves.slice(0, 8)) + row(d.valves.slice(8));
    return `<h2>Verteiler</h2>
      <div class="card">${rows}
      <div class="line fine"><span>Höhe Stellwert % · Strich Grundstellung · Farbe Rücklauf · ▲▼ letzter Schritt</span><span class="nw">●●● gelernt</span></div></div>
      ${this._devChart()}`;
  }

  _devChart() {
    const rows = this._units().map((r) => {
      const dev = this._dev(r);
      if (dev === null) return "";
      const w = clamp(Math.abs(dev) / 1.5, 0, 1) * 50;
      return `<div class="devrow"><span class="nm">${esc(r.name)}</span><div class="devbar"><i style="${dev < 0 ? `right:50%` : `left:50%`};width:${w}%;background:${devColor(dev)}"></i></div><span class="dv">${dev > 0 ? "+" : ""}${num(dev)}</span></div>`;
    }).join("");
    return `<div class="card"><div class="lbl">Abweichung K</div>${rows}</div>`;
  }

  // Bilanz (0.7.0): aus Strom wird Wärme, und woher der Strom kommt. Zeitraum 1d (heute) / 7d / 30d.
  _bilanz() {
    const s = this._s;
    const all = s.data.bilanz;
    const seg = `<div class="seg bz-seg" role="group" aria-label="Zeitraum">${["1d", "7d", "30d"].map((k) => `<button class="${s.bmode === k ? "on" : ""}" data-a="bmode" data-v="${k}" aria-pressed="${s.bmode === k ? "true" : "false"}">${k}</button>`).join("")}</div>`;
    const head = `<div class="bz-head"><h2>Bilanz</h2>${seg}</div>`;
    const m = all && all[s.bmode];
    if (!m) return `${head}<div class="card"><div class="sub">Noch keine Werte.</div></div>`;
    const part = m.days < m.want ? `<div class="fine">${m.days} von ${m.want} Tagen gesammelt</div>` : "";
    const flow = m.power > 0 && m.heat > 0;
    const inPct = flow ? clamp((100 * m.power) / m.heat, 2, 100) : 0;
    const pvPct = m.power > 0 ? clamp((100 * m.pv) / m.power, 0, 100) : 0;
    const one = `<div class="card">
        <div class="line"><div class="t">Aus Strom wird Wärme</div><div class="fine">${esc(m.range)}</div></div>${part}
        ${flow ? `<div class="bz-flow">
          <div class="lab">Strom</div>
          <div class="bz-in"><div style="width:${inPct.toFixed(1)}%"><i style="width:${pvPct.toFixed(1)}%;background:var(--sun)"></i><i style="flex:1;background:var(--grid)"></i></div></div>
          <div class="val">${kwh(m.power)} kWh</div>
          <div></div>
          <div class="bz-wedge"><div style="clip-path:polygon(0 0,${inPct.toFixed(1)}% 0,100% 100%,0 100%)"></div><span>× ${m.az === null ? "–" : num(m.az, 1)}</span></div>
          <div class="fine" style="text-align:right">Arbeitszahl</div>
          <div class="lab">Wärme</div>
          <div class="bz-out"></div>
          <div class="val">${kwh(m.heat)} kWh</div>
        </div>
        <div class="bz-note"><b>${kwh(m.env)} kWh</b><span class="fine">holt die Wärmepumpe aus der Luft</span></div>`
    : `<div class="sub" style="margin-top:8px">${m.power > 0 ? `${kwh(m.power)} kWh Strom, die Wärmemenge fehlt noch.` : "Für diesen Zeitraum ist noch nichts gezählt."}</div>`}
      </div>`;
    const C = 2 * Math.PI * 70;
    const a = (C * pvPct) / 100;
    const dash = (len) => `${Math.max(0, len - 3).toFixed(1)} ${C.toFixed(1)}`;
    const top = Math.max(0.01, ...m.bars.map((x) => x[0] + x[1]));
    const ref = s.bmode === "1d" ? (top > 1.2 ? 1 : 0.5) : top > 24 ? 20 : top > 12 ? 10 : 5;
    const px = 92 / Math.max(top, ref);
    const bars = m.bars.map((x) => `<div class="bz-col"><i style="height:${Math.round(x[1] * px)}px;background:var(--sun)"></i><i style="height:${Math.round(x[0] * px)}px;background:var(--grid)"></i></div>`).join("");
    const two = `<div class="card">
        <div class="t">Woher kommt der Strom</div>
        <div class="bz-ring">
          <div class="r"><svg viewBox="0 0 180 180" width="116" height="116" role="img" aria-label="${m.pv_share === null ? "noch kein Strom gezählt" : `${m.pv_share} Prozent des Heizstroms vom Dach, der Rest aus dem Netz`}">
            <g transform="rotate(-90 90 90)" fill="none" stroke-width="22">
              <circle cx="90" cy="90" r="70" stroke="var(--chip)"></circle>
              ${m.power > 0 ? `<circle cx="90" cy="90" r="70" stroke="var(--sun)" stroke-dasharray="${dash(a)}"></circle>
              <circle cx="90" cy="90" r="70" stroke="var(--grid)" stroke-dasharray="${dash(C - a)}" stroke-dashoffset="${(-a).toFixed(1)}"></circle>` : ""}
            </g></svg>
            <div class="c"><b>${m.pv_share === null ? "–" : `${m.pv_share} %`}</b><span class="fine">vom Dach</span></div></div>
          <div class="bz-leg">
            <div><i style="background:var(--sun)"></i><span>PV</span><b>${kwh(m.pv)}</b></div>
            <div><i style="background:var(--grid)"></i><span>Netz</span><b>${kwh(m.grid)}</b></div>
            <div class="fine">kWh</div>
          </div>
        </div>
        <div class="bz-x fine"><span>${esc(m.per)}</span><span>Linie = ${num(ref, ref < 1 ? 1 : 0)} kWh</span></div>
        <div class="bz-bars"><div class="ref" style="bottom:${Math.round(ref * px)}px"></div><div class="cols" style="gap:${m.bars.length > 20 ? 3 : m.bars.length > 10 ? 4 : 10}px">${bars}</div></div>
        <div class="bz-x fine">${m.x.map((t) => `<span>${esc(t)}</span>`).join("")}</div>
      </div>`;
    return `${head}${this._netCard(all, s.bmode)}${one}${two}`;
  }

  // Hausnetz (0.7.2): wie gut das Haus heizt, auf sechs Achsen. Tippen auf eine Achse erklärt sie darunter.
  _netCard(all, mode) {
    const s = this._s;
    const m = all[mode];
    const n = m && m.net;
    if (!n || !Array.isArray(n.pct) || n.pct.length !== 6 || !n.vals) { this._netTo = null; return ""; }
    const sel = Number.isInteger(s.baxis) && s.baxis >= 0 && s.baxis < 6 ? s.baxis : 3;
    const refId = mode === "1d" ? "7d" : "1d";
    const inNet = (x) => (none(x) ? 0 : clamp(x, 0, 100));
    const refNet = all[refId] && all[refId].net;
    const ref = refNet && Array.isArray(refNet.pct) && refNet.pct.length === 6 ? refNet.pct.map(inNet) : null;
    const pct = n.pct.map(inNet);
    this._netTo = { pct, sel };
    const pts = pct.map((x, i) => netPoint(i, x));
    const hex = (r) => netPoly([r, r, r, r, r, r]);
    const spokes = pct.map((_, i) => { const e = netPoint(i, 100); return `<line class="ring" x1="${NET_CX}" y1="${NET_CY}" x2="${e[0].toFixed(1)}" y2="${e[1].toFixed(1)}"></line>`; }).join("");
    const labels = NET_AXES.map(([name, x, y, w, al], i) => `<button class="bz-ax${i === sel ? " on" : ""}" data-a="baxis" data-v="${i}" aria-pressed="${i === sel ? "true" : "false"}" style="left:${((100 * x) / NET_W).toFixed(2)}%;top:${((100 * y) / NET_H).toFixed(2)}%;width:${((100 * w) / NET_W).toFixed(2)}%;text-align:${al};align-items:${al === "center" ? "center" : al === "left" ? "flex-start" : "flex-end"}"><span>${name}</span><b>${netVal(i, n)}</b></button>`).join("");
    const aria = `Netz mit sechs Achsen für ${NET_SHORT[mode]}, außen ist besser: ${NET_AXES.map((a, i) => `${a[0]} ${netVal(i, n)}`).join(", ")}`;
    const sk = n.skala || {};
    const band = Array.isArray(n.band) && n.band.length === 2 ? n.band : null;
    const pair = (x) => (Array.isArray(x) && x.length === 2 ? `Mitte ${num(x[0], 0)} · außen ${num(x[1], 0)}` : "");
    const scale = [pair(sk.az), "Mitte 0 % · außen 100 %", "Mitte 0 % · außen 100 %", "Mitte 0 % · außen 100 %", pair(sk.steps), pair(sk.starts)][sel];
    const unit = ["kWh Wärme je kWh Strom", "des Heizstroms",
      `der Raumstunden nicht unter Soll${band ? ` (−${num(band[0], 1)} K)` : ""}`, `der Raumstunden nicht über Soll${band ? ` (+${num(band[1], 1)} K)` : ""}`,
      n.je_tag ? "Stellschritte je Tag" : "Stellschritte heute", n.je_tag ? "Verdichterstarts je Tag" : "Verdichterstarts heute"][sel];
    const cells = ["1d", "7d", "30d"].map((k) => `<div class="${k === mode ? "on" : ""}"><span>${NET_SHORT[k]}</span><b>${netVal(sel, all[k] && all[k].net)}</b></div>`).join("");
    return `<div class="card">
        <div class="line"><div class="t">Wie gut heizt das Haus</div><div class="fine">${esc(m.range)}</div></div>
        <div class="bz-net">
          <svg viewBox="0 0 ${NET_W} ${NET_H}" role="img" aria-label="${esc(aria)}">
            <polygon class="ring" points="${hex(25)}"></polygon><polygon class="ring" points="${hex(50)}"></polygon><polygon class="ring" points="${hex(75)}"></polygon><polygon class="ring out" points="${hex(100)}"></polygon>
            ${spokes}
            ${ref ? `<polygon class="ref" points="${netPoly(ref)}"></polygon>` : ""}
            <polygon class="now" points="${netPoly(pct)}"></polygon>
            ${pts.map((q) => `<circle class="dot" cx="${q[0].toFixed(1)}" cy="${q[1].toFixed(1)}" r="4"></circle>`).join("")}
            <circle class="pulse" cx="${pts[sel][0].toFixed(1)}" cy="${pts[sel][1].toFixed(1)}" r="7"></circle>
            <circle class="sel" cx="${pts[sel][0].toFixed(1)}" cy="${pts[sel][1].toFixed(1)}" r="6"></circle>
          </svg>
          ${labels}
        </div>
        <div class="bz-netleg fine"><span><i class="now"></i>${NET_SHORT[mode]}</span>${ref ? `<span><i class="ref"></i>${NET_SHORT[refId]}</span>` : ""}<span class="r">außen = besser</span></div>
        <div class="bz-netd">
          <div class="line"><div class="t">${NET_AXES[sel][0]}</div><div class="fine">${scale}</div></div>
          <div class="bz-nbig"><b>${netVal(sel, n)}</b><span class="fine">${unit}</span></div>
          <div class="bz-ncells">${cells}</div>
          <div class="bz-nnote">${this._netNote(sel, m, n)}</div>
        </div>
      </div>`;
  }

  // ein Satz zur gewählten Achse, nur aus gezählten Werten
  _netNote(i, m, n) {
    const v = n.vals, top = n.top || {}, tage = n.tage || {};
    const list = (rows, f) => (rows || []).map(([name, x]) => `${esc(name)} ${f(x)}`).join(", ");
    const part = (have) => (n.je_tag && Number.isFinite(have) && have < tage.want ? ` Gezählt an ${have} von ${tage.want} Tagen.` : "");
    if (i === 0) {
      if (none(v.az)) return "Für die Arbeitszahl fehlen noch Strom oder Wärmemenge.";
      return `${kwh(m.heat)} kWh Wärme aus ${kwh(m.power)} kWh Strom${none(n.aussen) ? "" : `, außen im Mittel ${num(n.aussen, 1)} °C`}.`;
    }
    if (i === 1) return none(v.pv) ? "Noch kein Heizstrom gezählt." : `${kwh(m.pv)} von ${kwh(m.power)} kWh Heizstrom kamen vom Dach, der Rest aus dem Netz.`;
    if (i === 2 || i === 3) {
      if (none(i === 2 ? v.kalt : v.warm)) return "Noch keine Messpunkte mit Automatik.";
      const rows = i === 2 ? top.kalt : top.warm, side = i === 2 ? "unter" : "über";
      return (rows && rows.length ? `Am längsten ${side} Soll: ${list(rows, netHours)}.` : `Kein Raum war ${side} Soll.`) + part(tage.u);
    }
    if (i === 4) {
      if (none(v.steps)) return "Noch keine Stellschritte gezählt.";
      return (top.steps && top.steps.length ? `Die meisten Schritte der Automatik: ${list(top.steps, (x) => String(x))}.` : "Die Automatik hat kein Ventil verstellt.") + part(tage.u);
    }
    if (none(v.starts)) return "Die Starts des Verdichters sind noch nicht gezählt.";
    return (none(n.run_h) ? "" : `Laufzeit ${n.je_tag ? "im Mittel" : "heute"} ${num(n.run_h, 1)} h${n.je_tag ? " je Tag" : ""}.`) + part(tage.c);
  }

  // Hausnetz: nach einem Wechsel wandert die Fläche in 450 ms zu den neuen Werten. Die Seite wird dafür nicht neu
  // aufgebaut, nur die Fläche und ihre Punkte. Ohne Bewegung (Systemeinstellung) stehen die neuen Werte sofort.
  _netMorph() {
    if (this._netRaf && typeof cancelAnimationFrame === "function") cancelAnimationFrame(this._netRaf);
    this._netRaf = 0;
    const box = this.shadowRoot.querySelector(".bz-net");
    const goal = this._netTo;
    if (!box || !goal) { this._netShown = null; return; }
    const from = this._netShown, to = goal.pct;
    const still = typeof requestAnimationFrame !== "function" || typeof performance === "undefined"
      || (typeof matchMedia === "function" && matchMedia("(prefers-reduced-motion: reduce)").matches);
    if (!from || still || from.every((x, i) => Math.abs(x - to[i]) < 0.5)) { this._netShown = to.slice(); return; }
    const poly = box.querySelector("polygon.now"), dots = box.querySelectorAll("circle.dot");
    const marks = [box.querySelector("circle.sel"), box.querySelector("circle.pulse")];
    if (!poly) { this._netShown = to.slice(); return; }
    const draw = (vals) => {
      const pts = vals.map((x, i) => netPoint(i, x));
      poly.setAttribute("points", pts.map((q) => `${q[0].toFixed(1)},${q[1].toFixed(1)}`).join(" "));
      dots.forEach((c, i) => { c.setAttribute("cx", pts[i][0].toFixed(1)); c.setAttribute("cy", pts[i][1].toFixed(1)); });
      for (const c of marks) if (c) { c.setAttribute("cx", pts[goal.sel][0].toFixed(1)); c.setAttribute("cy", pts[goal.sel][1].toFixed(1)); }
    };
    const t0 = performance.now();
    const step = (t) => {
      this._netRaf = 0;
      if (!poly.isConnected) return;
      const k = clamp((t - t0) / 450, 0, 1), e = 1 - Math.pow(1 - k, 3);
      this._netShown = from.map((x, i) => x + (to[i] - x) * e);
      draw(this._netShown);
      if (k < 1) this._netRaf = requestAnimationFrame(step);
    };
    draw(from);                         // sofort auf den alten Stand, sonst stünden die neuen Werte einen Moment lang schon da
    this._netRaf = requestAnimationFrame(step);
  }

  // Lernstand (0.7.0): was schon entscheidet und was noch mitläuft
  _learnCard() {
    const L = this._s.data.learn;
    if (!L) return "";
    const tag = (on) => `<span class="chipst"${on ? ' style="border-color:var(--ok);color:var(--ok);font-weight:600"' : ""}>${on ? "entscheidet" : "lernt"}</span>`;
    const h = L.heat;
    const hs = h.active ? h.curve : h.best ? `${h.best} · Güte ${num(h.r2, 2)}` : `${h.n} von ${h.need_n} Heizstunden`;
    // 0.7.2: berechnete Haltestellung je Raum (Öffnung, bei der das Tagestief am Soll liegt) und das Tief der letzten 24 h
    const halt = (x) => {
      if (!x) return "";
      if (x.pct === null || x.pct === undefined) return `Haltestellung: ${x.tage} von 3 Tagen`;
      const low = x.low === null || x.low === undefined ? "" : ` · Tagestief ${x.low > 0 ? "+" : x.low < 0 ? "−" : "±"}${num(Math.abs(x.low))} K`;
      if (x.reach === "min") return `Haltestellung unter dem Mindest-Stellwert (${x.min} %)${low}`;
      if (x.reach === "max") return `Haltestellung über voll offen (${x.max} %)${low}`;
      const now = x.jetzt === null || x.jetzt === undefined ? "" : ` · jetzt ${x.jetzt} %`;
      // Tage von einem anderen Soll sind umgerechnet (4 Punkte je 0,1 K nach oben): solange sie die Mehrzahl sind, steht es dabei
      const conv = x.src !== "Wetter" && typeof x.same === "number" && x.same * 2 <= x.n ? " (vom alten Soll umgerechnet)" : "";
      return `Haltestellung ${x.pct} %${x.src === "Wetter" ? " nach Wetter" : ""}${conv}${now}${low}`;
    };
    const rows = L.rooms.map((r) => {
      const a = r.resp;
      const sub = a.active ? `${num(a.gain / 10, 2)} K je 10 Punkte · ${a.lag} h` : a.n ? `${a.n} von 20 Prüfungen` : `${a.records} von 8 Schritten`;
      const hold = halt(r.halt);
      return `<div class="setrow"><div><div class="t">${esc(r.name)}</div><div class="sub">${sub}</div>${hold ? `<div class="sub">${esc(hold)}</div>` : ""}</div>${tag(a.active)}</div>`;
    }).join("");
    return `<div class="card"><div class="t">Lernen</div>
        <div class="setrow"><div><div class="t">Ventil-Kennlinie</div><div class="sub">${esc(hs)}</div></div>${tag(h.active)}</div>${rows}</div>`;
  }

  _log() {
    const s = this._s;
    const d = s.data;
    const ranges = [[7, "7 Tage"], [30, "30 Tage"], [90, "90 Tage"], [0, "Alles"]];
    const color = (t) => (["Auffällig", "Lüften", "Heizkurve", "Sicherheit"].includes(t) ? "var(--amb)" : ["Lernlauf", "Automatik", "Kennlinie", "Lernen", "Prüfung"].includes(t) ? "var(--acc)" : "var(--ink)");
    const time = (iso) => fmtStamp.format(new Date(iso));
    return `<h2>Protokoll</h2>
      <div class="card">
        <div class="chips">${ranges.map(([v, l]) => `<button class="chip${s.range === v ? " on" : ""}" data-a="range" data-v="${v}">${l}</button>`).join("")}</div>
        <button class="btn pri wide" data-a="export">Export</button>
      </div>
      <div class="card"><textarea rows="2" data-a="note" placeholder="Notiz" aria-label="Notiz">${esc(s.note)}</textarea>
        <div class="acts"><button class="btn" data-a="note-save">Speichern</button></div></div>
      <div class="chips" style="margin:10px 0">${[["", "Alle"], ["Automatik", "Automatik"], ["Lüften", "Lüften"], ["Kennlinie", "Kennlinie"], ["Lernen", "Lernen"], ["Auffällig", "Auffällig"]].map(([v, l]) => `<button class="chip${(s.filter || "") === v ? " on" : ""}" data-a="filter" data-v="${v}">${l}</button>`).join("")}</div>
      <div class="group">${d.log.filter((e) => !s.filter || e.typ === s.filter).map((e) => `<div class="entry"><div class="line"><span style="font-weight:600;color:${color(e.typ)}">${esc(e.typ)}${e.raum ? " · " + esc(e.raum) : ""}</span><span class="fine">${time(e.t)}</span></div><div class="sub">${esc(e.text)}</div></div>`).join("")}</div>`;
  }

  _settings() {
    const d = this._s.data;
    const ev = d.curve_eval || {};
    const vd = ev.verdict === "tief" ? [svg(I.up, 22), "var(--cold)", "Heizkurve anheben"] : ev.verdict === "hoch" ? [svg(I.down, 22), "var(--warm)", "Heizkurve senken"] : ev.verdict === "passt" ? [svg(I.ok, 22), "var(--ok)", "Heizkurve passt"] : ["·", "var(--mut)", "Heizkurve"];
    const leit = (d.units.find((u) => u.key === ev.leit) || {}).name;
    const on = d.settings.auto_learn !== false;
    const learned = d.valves.filter((v) => v.vcurve && v.vcurve.active.src !== "Annahme").length;
    return `<h2>Mehr</h2>
      <div class="card"><div class="verd"><div class="ar" style="background:${vd[1]}">${vd[0]}</div>
        <div class="grow"><div class="t">${vd[2]}</div><div class="sub">${ev.dvl ? `Vorlauf ${ev.dvl < 0 ? "+" : "−"}${num(Math.abs(ev.dvl))} K · Raumsoll etwa ${ev.dvl < 0 ? "+" : "−"}${num(Math.abs(ev.dvl))}` : ""}${leit ? `${ev.dvl ? " · " : ""}Leitraum ${esc(leit)}` : ""}</div></div></div></div>
      <div class="card">
        <div class="setrow"><div><div class="t">Selbst lernen</div><div class="sub">${learned} von 16 Kennlinien</div></div>
          <button class="sw${on ? " on" : ""}" data-a="autolearn" data-on="${on ? 0 : 1}" role="switch" aria-checked="${on ? "true" : "false"}" aria-label="Selbst lernen"></button></div>
        <div class="setrow"><div><div class="t">Mindest-Durchfluss</div><div class="sub">jetzt ${num(d.safety.total, 0)} %</div></div>
          <div class="sstep"><button data-a="total" data-v="-5" aria-label="weniger">−</button><span class="sv">${num(d.settings.safety.min_total, 0)} %</span><button data-a="total" data-v="5" aria-label="mehr">+</button></div></div>
      </div>
      ${this._learnCard()}
      <div class="foot">Version ${esc(d.version)}</div>`;
  }

  _render() {
    const root = this.shadowRoot;
    const s = this._s;
    const d = s.data;
    const desk = this._desktop;
    const toggle = `<div class="seg" role="group" aria-label="Ansicht">
      ${[["auto", "Auto"], ["mobile", "Mobil"], ["desktop", "Desktop"]].map(([v, l]) => `<button class="${s.layout === v ? "on" : ""}" data-a="layout" data-v="${v}">${l}</button>`).join("")}
    </div>`;
    const header = `<header>
      ${this._narrow ? "<ha-menu-button></ha-menu-button>" : ""}
      <div class="grow"><div class="fine">Südwall 84</div><h1>FBH Balance</h1></div>${toggle}</header>`;
    const err = s.error ? `<div class="err">${esc(s.error)}</div>`
      : s.offline ? `<div class="err off">Keine Verbindung — Werte sind nicht aktuell.</div>` : "";
    const dialog = s.confirm ? `<div class="scrim" data-a="air-no"><div class="dlg" role="dialog" aria-modal="true">
        <div class="t">Lüften beenden?</div>
        <div class="sub">${esc(s.confirm.name)}: die Automatik regelt danach sofort wieder.</div>
        <div class="acts"><button class="btn" data-a="air-no">Abbrechen</button><button class="btn pri" data-a="air-yes" data-v="${s.confirm.slug}">Ja, beenden</button></div>
      </div></div>` : "";
    let body = "";
    if (!d) {
      body = `<div class="pad">${err || "Lädt …"}</div>`;
    } else if (desk) {
      if (!s.room) s.room = d.rooms[0].slug;
      const tabs = [["rooms", "Räume"], ["valves", "Verteiler"], ["bilanz", "Bilanz"], ["log", "Protokoll"], ["settings", "Mehr"]];
      const tabBar = `<nav class="tabs">${tabs.map(([v, l]) => `<button class="${s.tab === v ? "on" : ""}" data-a="tab" data-v="${v}">${l}</button>`).join("")}</nav>`;
      const content = s.tab === "rooms"
        ? `<div class="cols"><div class="col">${this._home()}</div><div class="col detail">${this._room()}</div></div>`
        : `<div class="narrowcol" style="${s.tab === "valves" ? "max-width:900px" : ""}">${s.tab === "valves" ? this._manifold() : s.tab === "bilanz" ? this._bilanz() : s.tab === "log" ? this._log() : this._settings()}</div>`;
      body = `${tabBar}<div class="pad">${err}${content}</div>`;
    } else {
      const v = s.view;
      const content = v === "room" ? this._room() : v === "valves" ? this._manifold() : v === "bilanz" ? this._bilanz() : v === "log" ? this._log() : v === "settings" ? this._settings() : this._home();
      const nav = [["home", "Räume"], ["valves", "Verteiler"], ["bilanz", "Bilanz"], ["log", "Protokoll"], ["settings", "Mehr"]];
      body = `<div class="pad mob">${err}${content}</div>
        <nav class="bottom">${nav.map(([k, l]) => `<button class="${v === k || (v === "room" && k === "home") ? "on" : ""}" data-a="view" data-v="${k}">${navIcon(k)}${l}</button>`).join("")}</nav>`;
    }
    const html = `${header}<div class="scroll">${body}</div>${dialog}`;
    if (html === this._html) return;        // gleiche Anzeige: Seitenelemente, Scrollposition und Animationen bleiben
    const scrollY = root.querySelector(".scroll")?.scrollTop || 0;
    const focus = root.activeElement && root.activeElement.dataset && root.activeElement.dataset.a === "note";
    this._html = html;
    this._wrap.innerHTML = html;
    this._netMorph();
    const sc = root.querySelector(".scroll");
    if (sc) sc.scrollTop = scrollY;
    const mb = root.querySelector("ha-menu-button");
    if (mb) { mb.hass = this._hass; mb.narrow = this._narrow; }
    if (focus) { const t = root.querySelector('[data-a="note"]'); if (t) { t.focus(); t.selectionStart = t.selectionEnd = t.value.length; } }
  }
}

const CSS = `
:host{--acc:#0066cc;--acc-focus:#0071e3;--ink:#1d1d1f;--mut:#6e6e73;--bg:#f5f5f7;--card:#ffffff;--hair:#e0e0e0;--amb:#b25000;--err:#b3261e;
  --chip:rgba(210,210,215,.64);--pearl:#fafafc;--tile:#272729;--tile-ink:#ffffff;--tile-mut:#cccccc;--bar:rgba(245,245,247,.8);
  --sun:#f0a202;--grid:#48484a;--heat:#c2410c;--wedge:#fde3d3;--wedge-ink:#9a3412;
  display:block;height:100%;background:var(--bg);color:var(--ink);
  font:400 1.0625rem/1.47 system-ui,-apple-system,BlinkMacSystemFont,"Inter",sans-serif;letter-spacing:-.022em}
:host(.dark){--acc:#2997ff;--acc-focus:#2997ff;--ink:#f5f5f7;--mut:#a1a1a6;--bg:#000000;--card:#1c1c1e;--hair:#38383a;--amb:#ff9f0a;--err:#ff6961;
  --chip:rgba(118,118,128,.36);--pearl:#2a2a2c;--tile:#2a2a2c;--tile-ink:#ffffff;--tile-mut:#cccccc;--bar:rgba(22,22,23,.8);
  --sun:#ffb81f;--grid:#aeaeb2;--heat:#f97316;--wedge:rgba(249,115,22,.22);--wedge-ink:#fdba74}
.wrap{display:flex;flex-direction:column;height:100%}
header{display:flex;align-items:center;gap:12px;padding:10px 16px;min-height:60px;box-sizing:border-box;background:var(--bar);
  -webkit-backdrop-filter:saturate(180%) blur(20px);backdrop-filter:saturate(180%) blur(20px);border-bottom:1px solid var(--hair);color:var(--ink)}
header h1{font-size:1.3125rem;font-weight:600;line-height:1.19;letter-spacing:-.01em;margin:0}
.seg{display:flex;background:var(--chip);border-radius:9999px;padding:3px;gap:2px}
.seg button{border:0;background:transparent;color:var(--ink);font-size:.75rem;padding:6px 12px;border-radius:9999px;min-height:32px}
.seg button.on{background:var(--card);font-weight:600}
.scroll{flex:1;overflow:auto}
.bz-head{display:flex;align-items:center;justify-content:space-between;gap:12px}
.bz-seg button{min-width:52px;min-height:36px;font-size:.8125rem}
.bz-flow{display:grid;grid-template-columns:52px minmax(0,1fr) auto;column-gap:10px;align-items:center;margin-top:12px}
.bz-flow .lab{font-size:.8125rem}
.bz-flow .val{text-align:right;font-weight:600;font-size:.9375rem;white-space:nowrap}
.bz-in{height:18px;display:flex}
.bz-in>div{display:flex;border-radius:4px;overflow:hidden;min-width:6px}
.bz-in i{display:block;height:18px}
.bz-wedge{position:relative;height:40px}
.bz-wedge>div{height:40px;background:var(--wedge)}
.bz-wedge>span{position:absolute;left:8px;top:12px;font-size:.875rem;font-weight:600;color:var(--wedge-ink)}
.bz-out{height:18px;border-radius:4px;background:var(--heat)}
.bz-note{background:var(--bg);border-radius:12px;padding:10px 12px;display:flex;align-items:baseline;gap:10px;margin-top:12px}
.bz-note b{font-size:1.25rem;font-weight:600;white-space:nowrap}
.bz-ring{display:flex;align-items:center;gap:16px;margin:12px 0}
.bz-ring .r{position:relative;width:116px;height:116px;flex:none}
.bz-ring .c{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center}
.bz-ring .c b{font-size:1.5rem;font-weight:600;line-height:1.1}
.bz-leg{flex:1;display:flex;flex-direction:column;gap:10px}
.bz-leg>div{display:flex;align-items:center;gap:8px}
.bz-leg i{width:12px;height:12px;border-radius:3px;flex:none}
.bz-leg span{flex:1}
.bz-leg b{font-weight:600}
.bz-bars{position:relative;height:104px;margin:4px 0}
.bz-bars .ref{position:absolute;left:0;right:0;border-top:1px dashed var(--mut);opacity:.5}
.bz-bars .cols{position:absolute;inset:0;display:flex;align-items:flex-end}
.bz-col{flex:1;display:flex;flex-direction:column;gap:1px}
.bz-col i{display:block}
.bz-col i:first-child{border-radius:3px 3px 0 0}
.bz-col i:last-child{border-radius:0 0 3px 3px}
.bz-x{display:flex;justify-content:space-between}
:host{--net-tint:#e8f0fb}
:host(.dark){--net-tint:#12283f}
.bz-net{position:relative;width:100%;max-width:326px;aspect-ratio:326/306;margin:8px auto 0}
.bz-net svg{position:absolute;inset:0;width:100%;height:100%;display:block;overflow:visible}
.bz-net .ring{fill:none;stroke:var(--hair);stroke-width:1}
.bz-net .ring.out{stroke:var(--mut);stroke-opacity:.45}
.bz-net .ref{fill:none;stroke:var(--ink);stroke-width:1.5;stroke-dasharray:4 4;stroke-linejoin:round}
.bz-net .now{fill:var(--acc);fill-opacity:.16;stroke:var(--acc);stroke-width:2;stroke-linejoin:round}
.bz-net .dot{fill:var(--acc)}
.bz-net .sel{fill:var(--acc);stroke:var(--card);stroke-width:2}
.bz-net .pulse{fill:var(--acc);opacity:0;transform-box:fill-box;transform-origin:center;animation:bznet 1.8s ease-out infinite}
@keyframes bznet{from{transform:scale(1);opacity:.5}to{transform:scale(2.8);opacity:0}}
.bz-ax{position:absolute;min-height:44px;border:0;background:transparent;padding:0;display:flex;flex-direction:column;justify-content:center;white-space:nowrap;border-radius:8px}
.bz-ax span{font-size:.75rem;line-height:1.3;color:var(--mut)}
.bz-ax b{font-size:.9375rem;line-height:1.3;font-weight:600}
.bz-ax.on span{color:var(--acc);font-weight:600}
.bz-netleg{display:flex;align-items:center;gap:16px;margin-top:8px}
.bz-netleg span{display:flex;align-items:center;gap:6px}
.bz-netleg .r{margin-left:auto}
.bz-netleg i{display:block;box-sizing:border-box}
.bz-netleg i.now{width:14px;height:10px;border-radius:2px;background:var(--net-tint);border:2px solid var(--acc)}
.bz-netleg i.ref{width:16px;border-top:2px dashed var(--ink)}
.bz-netd{border-top:1px solid var(--hair);margin-top:12px;padding-top:10px;display:flex;flex-direction:column;gap:8px}
.bz-netd .line{align-items:baseline;gap:2px 12px;padding:0;flex-wrap:wrap}
.bz-netd .line .fine{white-space:nowrap;margin-left:auto}
.bz-nbig{display:flex;align-items:baseline;gap:8px}
.bz-nbig b{font-size:1.75rem;font-weight:600;line-height:1.1;white-space:nowrap}
.bz-ncells{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px}
.bz-ncells div{background:var(--bg);border-radius:10px;padding:8px 10px;display:flex;flex-direction:column}
.bz-ncells div.on{background:var(--net-tint)}
.bz-ncells span{font-size:.75rem;line-height:1.4;color:var(--mut)}
.bz-ncells div.on span{color:var(--ink)}
.bz-ncells b{font-size:.9375rem;font-weight:600}
.bz-nnote{font-size:.8125rem;line-height:1.35;min-height:2.7em}
.pad{padding:16px;max-width:1280px;margin:0 auto;box-sizing:border-box}
.pad.mob{padding-bottom:110px;max-width:560px}
h2{font-size:1.75rem;font-weight:600;line-height:1.14;letter-spacing:-.02em;margin:4px 0}
button{font:inherit;letter-spacing:inherit;color:inherit;cursor:pointer;transition:transform .1s ease-out}
button:active{transform:scale(.97)}
button:focus-visible,input:focus-visible,textarea:focus-visible{outline:2px solid var(--acc-focus);outline-offset:2px}
.group{background:var(--card);border:1px solid var(--hair);border-radius:18px;overflow:hidden}
.row{display:flex;align-items:center;gap:12px;width:100%;text-align:left;background:transparent;border:0;border-top:1px solid var(--hair);padding:13px 16px;min-height:48px}
.group>.row:first-child,.group>.vrow:first-child,.group>.vrow:first-child .row,.group>.entry:first-child{border-top:0}
.sub+.group{margin-top:12px}
.row.sel{background:var(--pearl)}
.grow{flex:1;min-width:0}
.right{text-align:right}
.t{font-size:1.0625rem;font-weight:600;line-height:1.24}
.sub{font-size:.875rem;line-height:1.43;letter-spacing:-.016em;color:var(--mut)}
.fine{font-size:.75rem;line-height:1.4;letter-spacing:-.01em;color:var(--mut)}
.val{font-size:1.3125rem;font-weight:600;line-height:1.19;letter-spacing:-.01em}
.big{font-size:1.75rem;font-weight:600;line-height:1.14;letter-spacing:-.02em}
.muted{color:var(--mut);font-size:.875rem}
.cap{font-size:.875rem;font-weight:600;letter-spacing:-.016em;color:var(--mut);margin:24px 4px 8px}
.lbl{font-size:.875rem;font-weight:600;letter-spacing:-.016em;color:var(--mut);margin:0 0 6px}
.chev{flex:none;color:var(--mut);opacity:.7}
.tiles{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px}
.tile{background:var(--card);border:1px solid var(--hair);border-radius:18px;padding:12px 14px}
.card{background:var(--card);border:1px solid var(--hair);border-radius:18px;padding:16px;margin:12px 0;box-sizing:border-box;width:100%}
.card.dark{background:var(--tile);border-color:transparent;color:var(--tile-ink)}
.card.dark .fine{color:var(--tile-mut)}
button.card{text-align:left}
.line{display:flex;justify-content:space-between;align-items:center;gap:8px;padding:3px 0}
.chipst{border:1px solid var(--hair);border-radius:9999px;padding:3px 12px;white-space:nowrap}
.hint{display:flex;align-items:center;gap:12px;width:100%;text-align:left;border:0;border-radius:18px;padding:16px;margin:16px 0 0;background:var(--tile);color:var(--tile-ink)}
.hint .sub{color:var(--tile-mut)}
.pill{flex:none;background:var(--acc);color:#fff;border-radius:9999px;padding:10px 18px;font-size:.875rem}
:host(.dark) .pill,:host(.dark) .btn.pri,:host(.dark) .chip.on{color:#000}
.hero{text-align:center;padding:4px 0 8px}
.temp{font-size:5rem;font-weight:600;line-height:1.07;letter-spacing:-.03em}
.stepper,.editor{display:flex;align-items:center;justify-content:space-between;gap:8px;margin:6px 0 0}
.soll{font-size:1.75rem;font-weight:600;line-height:1.14;letter-spacing:-.02em}
.ev{text-align:center}
.sq{width:48px;height:48px;border-radius:9999px;border:0;background:var(--chip);font-size:1.5rem;line-height:1}
.acts{display:flex;gap:8px;margin-top:12px;flex-wrap:wrap}
.btn{border:1px solid var(--acc);background:transparent;color:var(--acc);border-radius:9999px;padding:11px 22px;min-height:44px}
.btn.pri{background:var(--acc);color:#fff;border-color:transparent}
.btn.warn{background:var(--err);color:#fff;border-color:transparent}
.btn.wide{width:100%;margin:8px 0}
.back{display:inline-flex;align-items:center;gap:6px;border:0;background:transparent;color:var(--acc);padding:0 4px;min-height:44px}
.foot{font-size:.75rem;color:var(--mut);margin:16px 4px;line-height:1.4;letter-spacing:-.01em}
.chips{display:flex;gap:6px;margin:8px 0}
.wrapchips{flex-wrap:wrap}
.wrapchips .chip{flex:1 1 30%;padding:0 10px}
.chip{flex:1;border:1px solid var(--hair);background:var(--card);border-radius:9999px;min-height:44px;font-size:.875rem}
.chip.on{border:2px solid var(--acc-focus);font-weight:600}
:host(.dark) .chip.on{color:var(--ink)}
textarea,input[type=text]{width:100%;box-sizing:border-box;border-radius:11px;border:1px solid var(--hair);background:var(--pearl);color:inherit;font:inherit;padding:10px 12px}
.acts.half{margin-top:8px}
.acts.half .btn{flex:1;padding:8px 12px;font-size:.875rem}
.entry{padding:12px 16px;border-top:1px solid var(--hair);font-size:.875rem;line-height:1.43}
.err{background:var(--err);color:#fff;border-radius:18px;padding:12px 16px;margin-bottom:12px}
.chk{display:flex;gap:12px;align-items:center;padding:10px 4px;font-size:.875rem;line-height:1.43;min-height:44px}
.chk input{width:22px;height:22px;flex:none;accent-color:var(--acc)}
.dial{display:flex;align-items:center;gap:8px;margin:8px 0;flex-wrap:wrap}
.dial svg{flex:0 0 auto;max-width:55%;height:auto}
.dialtxt{flex:1;min-width:110px}
.vrow{border-top:1px solid var(--hair)}
.vrow .row{border-top:0}
.vrow .editor,.vrow .acts,.vrow .dial,.vrow .chk,.vrow .knxbox,.vrow .knxnote{margin-left:16px;margin-right:16px}
.knxbox{border-top:1px solid var(--hair);padding:12px 0 8px;margin-top:8px}
.sub b{color:var(--acc);font-weight:600}
.linkrow{width:100%;border:0;background:transparent;padding:6px 0;text-align:left;font-size:.875rem;color:var(--mut)}
.nw{white-space:nowrap}
.rt{text-align:right}
.vrow .acts{margin-bottom:8px}
nav.bottom{position:fixed;left:0;right:0;bottom:0;display:flex;background:var(--bar);-webkit-backdrop-filter:saturate(180%) blur(20px);backdrop-filter:saturate(180%) blur(20px);
  border-top:1px solid var(--hair);padding:6px 8px env(safe-area-inset-bottom)}
nav.bottom button{flex:1;display:flex;flex-direction:column;align-items:center;gap:2px;border:0;background:transparent;min-height:56px;font-size:.75rem;color:var(--mut)}
nav.bottom button.on{color:var(--acc);font-weight:600}
nav.tabs{display:flex;gap:4px;padding:12px 16px 0;max-width:1280px;margin:0 auto;box-sizing:border-box}
nav.tabs button{border:0;background:transparent;padding:8px 16px;border-radius:9999px;min-height:44px;font-size:.875rem;color:var(--mut)}
nav.tabs button.on{background:var(--card);color:var(--ink);font-weight:600;box-shadow:inset 0 0 0 1px var(--hair)}
.cols{display:grid;grid-template-columns:400px 1fr;gap:24px;align-items:start}
.col.detail{min-width:0}
.narrowcol{max-width:720px}
@media (prefers-reduced-motion: reduce){button{transition:none}button:active{transform:none}}
@media (prefers-reduced-transparency: reduce){header,nav.bottom{background:var(--bg);-webkit-backdrop-filter:none;backdrop-filter:none}}
@media (prefers-contrast: more){:host{--hair:#8e8e93;--mut:#48484a}:host(.dark){--mut:#d1d1d6}}

:host{--ok:#248a3d;--cold:#0066cc;--warm:#b25000}
:host(.dark){--ok:#30d158;--cold:#2997ff;--warm:#ff9f0a}
.rooms{display:grid;grid-template-columns:1fr;gap:10px}
.rc{display:block;width:100%;text-align:left;background:var(--card);border:1px solid var(--hair);border-radius:18px;padding:14px 16px;box-sizing:border-box;cursor:pointer}
.rc.sel{box-shadow:inset 0 0 0 2px var(--acc-focus)}
.rc .top{display:flex;align-items:center;gap:10px}
.dot{flex:none;width:10px;height:10px;border-radius:50%;background:var(--mut)}
.ist{font-size:1.75rem;font-weight:600;line-height:1;letter-spacing:-.02em;font-variant-numeric:tabular-nums}
.ico{display:inline-flex;align-items:center;justify-content:center;width:26px;height:26px;border-radius:50%;background:var(--chip);color:var(--ink)}
.ico.on{background:var(--acc);color:#fff}
.ico.amb{background:var(--amb);color:#fff}
.ico.cold{background:var(--cold);color:#fff}
.ico.unk{background:transparent;color:var(--amb);border:1.5px dashed var(--amb);box-sizing:border-box}
button.ico{border:0;padding:0;cursor:pointer}
.err.off{background:var(--chip);color:var(--mut)}
.scrim{position:fixed;inset:0;background:rgba(0,0,0,.4);display:flex;align-items:center;justify-content:center;padding:24px;z-index:50}
.dlg{background:var(--card);border-radius:18px;padding:18px;max-width:340px;width:100%;box-shadow:0 10px 40px rgba(0,0,0,.3)}
.dlg .t{font-weight:600;font-size:1.0625rem}
.dlg .sub{color:var(--mut);margin-top:6px;font-size:.875rem}
.dlg .acts{display:flex;gap:8px;justify-content:flex-end;margin-top:16px}
.stp{font-size:.6875rem;font-weight:600;white-space:nowrap;font-variant-numeric:tabular-nums}
.mini .st{flex:none;width:30px;text-align:right}
.winrow{display:flex;gap:8px;align-items:center;margin-top:6px}
.winrow input{flex:1;min-width:0;height:40px;border:1px solid var(--hair);border-radius:10px;background:var(--bg);color:var(--ink);padding:0 10px;font:inherit;font-size:.8125rem}
.mini{display:flex;align-items:center;gap:8px;margin-top:8px;font-size:.75rem;color:var(--mut);font-variant-numeric:tabular-nums}
.mini .vn{flex:none;width:28px}
.mini .pc{flex:none;width:38px;text-align:right;color:var(--ink)}
.mini .rl{flex:none;width:44px;text-align:right}
.bar{position:relative;flex:1;height:8px;border-radius:4px;background:var(--chip);overflow:visible}
.bar.big{height:14px;border-radius:7px}
.bar .fill{position:absolute;left:0;top:0;bottom:0;border-radius:inherit;background:var(--acc)}
.bar .fill.flow{background-image:linear-gradient(90deg,rgba(255,255,255,0) 0,rgba(255,255,255,.45) 50%,rgba(255,255,255,0) 100%);background-size:60px 100%;background-repeat:repeat-x;animation:flow var(--spd,3s) linear infinite}
.bar .fill.learn{background-color:var(--amb)}
@keyframes flow{from{background-position:0 0}to{background-position:60px 0}}
.bar .tick{position:absolute;top:-3px;bottom:-3px;width:2px;background:var(--ink);border-radius:1px}
.bar .min{position:absolute;top:0;bottom:0;left:0;background:repeating-linear-gradient(135deg,var(--mut) 0 2px,transparent 2px 5px);opacity:.45;border-radius:inherit}
.sstep{display:flex;align-items:center;gap:6px}
.sstep button{width:34px;height:34px;border-radius:50%;border:0;background:var(--chip);font-size:1.125rem;line-height:1}
.sstep .sv{min-width:46px;text-align:center;font-weight:600;font-variant-numeric:tabular-nums}
.sw{flex:none;position:relative;width:51px;height:31px;border-radius:9999px;border:0;background:var(--chip);padding:0}
.sw::after{content:"";position:absolute;top:2px;left:2px;width:27px;height:27px;border-radius:50%;background:#fff;box-shadow:0 1px 3px rgba(0,0,0,.3);transition:left .15s}
.sw.on{background:var(--ok)}
.sw.on::after{left:22px}
.gauge{position:relative;height:34px;margin:10px 0 2px}
.gauge .track{position:absolute;left:0;right:0;top:14px;height:6px;border-radius:3px;background:linear-gradient(90deg,var(--cold),var(--chip) 35%,var(--chip) 65%,var(--warm))}
.gauge .band{position:absolute;top:11px;height:12px;border-radius:6px;background:var(--ok);opacity:.35}
.gauge .mk{position:absolute;top:6px;width:4px;height:22px;margin-left:-2px;border-radius:2px;background:var(--ink)}
.gauge .pr{position:absolute;top:10px;width:14px;height:14px;margin-left:-7px;border-radius:50%;border:2px solid var(--ink);box-sizing:border-box;background:var(--card)}
.vhead{display:flex;align-items:baseline;gap:8px}
.kv{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin-top:10px;text-align:center}
.kv .n{font-size:1.0625rem;font-weight:600;font-variant-numeric:tabular-nums}
.steps{display:flex;gap:6px;align-items:center;margin-top:10px}
.steps i{display:block;flex:1;height:6px;border-radius:3px;background:var(--chip)}
.steps i.done{background:var(--amb)}
.steps i.cur{background:var(--amb);animation:pulse 1.4s ease-in-out infinite}
@keyframes pulse{50%{opacity:.35}}
.lk{border:0;background:transparent;color:var(--acc);font-size:.875rem;padding:8px 0;min-height:44px}
.tile .n{font-size:1.3125rem;font-weight:600;font-variant-numeric:tabular-nums}
.verd{display:flex;align-items:center;gap:12px}
.verd .ar{flex:none;width:44px;height:44px;border-radius:50%;display:flex;align-items:center;justify-content:center;color:#fff;font-size:1.3rem;font-weight:700}
.devrow{display:flex;align-items:center;gap:8px;font-size:.75rem;color:var(--mut);margin-top:6px;font-variant-numeric:tabular-nums}
.devrow .nm{flex:none;width:112px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.devrow .dv{flex:none;width:40px;text-align:right;color:var(--ink)}
.devbar{position:relative;flex:1;height:8px;background:var(--chip);border-radius:4px}
.devbar i{position:absolute;top:0;bottom:0;border-radius:4px}
.devbar::after{content:"";position:absolute;left:50%;top:-3px;bottom:-3px;width:1px;background:var(--mut)}
.man{width:100%;height:auto;display:block}
.man text{font-family:inherit}
.setrow{display:flex;align-items:center;justify-content:space-between;gap:12px;padding:6px 0;min-height:44px}
@media (min-width:900px){.rooms{grid-template-columns:1fr}}
@media (prefers-reduced-motion: reduce){.bar .fill.flow,.steps i.cur,.bz-net .pulse{animation:none}.sw::after{transition:none}}
`;

if (!customElements.get("fbh-balance-panel")) customElements.define("fbh-balance-panel", FbhBalancePanel);
