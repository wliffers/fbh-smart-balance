/* FBH Smart Balance – Seitenleisten-Panel für Home Assistant */
const DOMAIN = "fbh_smart_balance";
const STEP = 22.5;
const FINE = 11.25; // halbe Raste

const esc = (s) =>
  String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const num = (v, d = 1) => (v === null || v === undefined || Number.isNaN(v) ? "–" : Number(v).toFixed(d).replace(".", ","));
const fmtU = (deg) => {
  if (deg === null || deg === undefined) return "–";
  const d = Math.round(Math.abs(deg) / FINE) * FINE;
  const u = Math.floor(d / 360);
  const r = d - u * 360;
  return `${u} U + ${String(r).replace(".", ",")}°`;
};
const STATUS = {
  adjust: ["Ventile anpassen", "var(--acc)", 1],
  setup: ["Wunschtemperatur fehlt", "var(--mut)", 2],
  measuring: ["Messung läuft", "var(--mut)", 3],
  limit: ["Grenze erreicht", "var(--amb)", 3],
  foreign: ["Fremdbeheizt", "var(--mut)", 5],
  paused: ["Pausiert", "var(--mut)", 5],
  nocalc: ["Keine Empfehlung", "var(--mut)", 5],
  knx: ["Stellantrieb", "var(--mut)", 4],
  auto: ["Automatik", "var(--ink)", 4],
  ok: ["Passt", "var(--ink)", 4],
};
const CHEV = `<svg class="chev" aria-hidden="true" width="8" height="14" viewBox="0 0 8 14" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M1 1l6 6-6 6"/></svg>`;
const ICON = {
  home: '<path d="M3 11l9-7 9 7v9H3z"/>',
  valves: '<circle cx="12" cy="12" r="8"/><path d="M12 4v8l5 3"/>',
  log: '<path d="M5 4h14v16H5zM9 9h6M9 13h6"/>',
  settings: '<circle cx="5" cy="12" r="1.5"/><circle cx="12" cy="12" r="1.5"/><circle cx="19" cy="12" r="1.5"/>',
};
const icon = (k) => `<svg aria-hidden="true" width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">${ICON[k]}</svg>`;

class FbhBalancePanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._s = {
      data: null, view: "home", room: null, layout: "auto", range: 7,
      edit: null, editVal: 0, note: "", error: "", tab: "rooms", confirmReset: false, editSet: null, pv: null,
      knx: null, steps: null, pct: null, minEdit: null, flow: null, flowMin: null, totalEdit: null,
    };
    try { this._s.layout = localStorage.getItem("fbh_balance_layout") || "auto"; } catch (e) { /* ignore */ }
    this.shadowRoot.addEventListener("click", (ev) => this._onClick(ev));
    this.shadowRoot.addEventListener("input", (ev) => {
      if (ev.target.dataset.a === "note") this._s.note = ev.target.value;
      if (ev.target.dataset.a === "pv") this._s.pv = ev.target.value;
      if (ev.target.dataset.a === "knx") this._s.knx = ev.target.value;
      if (ev.target.dataset.a === "steps") this._s.steps = ev.target.value;
      if (ev.target.dataset.a === "flow") this._s.flow = ev.target.value;
      if (ev.target.dataset.a === "flow-min") this._s.flowMin = ev.target.value;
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
    this._timer = setInterval(() => this._load(), 30000);
    this._ro = new ResizeObserver(() => {
      const w = this.clientWidth;
      if (Math.abs((this._w || 0) - w) > 40) { this._w = w; this._render(); }
    });
    this._ro.observe(this);
  }

  disconnectedCallback() {
    clearInterval(this._timer);
    if (this._ro) this._ro.disconnect();
  }

  get _desktop() {
    if (this._s.layout === "desktop") return true;
    if (this._s.layout === "mobile") return false;
    return (this.clientWidth || window.innerWidth) >= 900;
  }

  async _call(type, extra = {}) {
    if (!this._hass) return;
    try {
      this._s.data = await this._hass.callWS({ type: `${DOMAIN}/${type}`, ...extra });
      this._s.error = "";
    } catch (e) {
      this._s.error = e && e.message ? e.message : String(e);
    }
    this._render();
  }

  _load() { const s = this._s;
    if (s.edit === null && s.editSet === null && s.pv === null && s.knx === null && s.steps === null && s.pct === null && s.minEdit === null
      && s.flow === null && s.flowMin === null && s.totalEdit === null) this._call("state"); }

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
    const valve = (id) => d.valves.find((v) => v.id === id);
    switch (a) {
      case "layout":
        s.layout = el.dataset.v;
        try { localStorage.setItem("fbh_balance_layout", s.layout); } catch (e) { /* ignore */ }
        break;
      case "view": s.view = el.dataset.v; s.edit = null; s.editSet = null; s.confirmReset = false; s.pv = null; s.knx = null; s.steps = null; s.pct = null; s.flow = null; s.flowMin = null; s.totalEdit = null; break;
      case "tab": s.tab = el.dataset.v; s.edit = null; s.editSet = null; s.confirmReset = false; s.pv = null; s.knx = null; s.steps = null; s.pct = null; s.flow = null; s.flowMin = null; s.totalEdit = null; break;
      case "room": s.room = el.dataset.v; s.view = "room"; s.tab = "rooms"; s.edit = null; s.pct = null; break;
      case "pct-edit": { const id = Number(el.dataset.v); s.pct = { id, val: Math.round(valve(id).pct ?? 0) }; break; }
      case "pct-step": s.pct.val = Math.min(100, Math.max(0, s.pct.val + Number(el.dataset.v))); break;
      case "pct-cancel": s.pct = null; break;
      case "pct-save": { const p = s.pct; s.pct = null; this._call("set_pct", { valve: p.id, pct: p.val }); return; }
      case "learn": this._call("learn", { valve: Number(el.dataset.v), run: el.dataset.run === "1" }); return;
      case "auto": this._call("set_auto", { room: el.dataset.v, on: el.dataset.on === "1" }); return;
      case "reject": this._call("reject", { room: el.dataset.v }); return;
      case "curve": this._call("set_curve", { valve: Number(el.dataset.v), action: el.dataset.do }); return;
      case "leit": this._call("set_leitraum", { unit: el.dataset.v }); return;
      case "total-edit": s.totalEdit = d.settings.safety.min_total; break;
      case "total-step": s.totalEdit = Math.min(95, Math.max(0, s.totalEdit + Number(el.dataset.v))); break;
      case "total-cancel": s.totalEdit = null; break;
      case "total-save": { const v = s.totalEdit; s.totalEdit = null; this._call("set_safety", { safety: { min_total: v } }); return; }
      case "flow-save": {
        const ent = (s.flow ?? d.settings.safety.flow_entity ?? "").trim();
        const raw = (s.flowMin ?? (d.settings.safety.flow_min ?? "")).toString().trim().replace(",", ".");
        s.flow = null; s.flowMin = null;
        this._call("set_safety", { safety: { flow_entity: ent, flow_min: raw === "" ? null : Number(raw) } }); return;
      }
      case "min-edit": { const id = Number(el.dataset.v); s.minEdit = { id, val: valve(id).min_pct }; break; }
      case "min-step": s.minEdit.val = Math.min(60, Math.max(5, s.minEdit.val + Number(el.dataset.v))); break;
      case "min-cancel": s.minEdit = null; break;
      case "min-save": { const m = s.minEdit; s.minEdit = null; this._call("set_min", { valve: m.id, pct: m.val }); return; }
      case "min-reset": { const id = Number(el.dataset.v); s.minEdit = null; this._call("set_min", { valve: id, pct: null }); return; }
      case "knx-save": {
        const id = Number(el.dataset.v);
        const val = (s.knx ?? valve(id).knx ?? "").trim(); s.knx = null; s.edit = null;
        this._call("set_knx", { valve: id, entity: val }); return;
      }
      case "steps-save": {
        const val = (s.steps ?? d.settings.learn_steps.join(", ")).trim(); s.steps = null;
        this._call("set_settings", { settings: { learn_steps: val } }); return;
      }
      case "soll": {
        const r = d.rooms.find((x) => x.slug === el.dataset.room);
        const cur = r.soll ?? 20;
        const next = el.dataset.v === "set" ? 20 : cur + Number(el.dataset.v);
        this._call("set_soll", { room: r.slug, value: Math.min(26, Math.max(14, next)) });
        return;
      }
      case "done": this._call("set_valve", { valve: Number(el.dataset.v), deg: valve(Number(el.dataset.v)).target }); return;
      case "apply": this._call("apply_room", { room: el.dataset.v }); return;
      case "evaluate": this._call("evaluate_room", { room: el.dataset.v }); return;
      case "edit": {
        const id = Number(el.dataset.v);
        s.knx = null;
        if (s.edit === id) { s.edit = null; break; }
        s.edit = id; s.editVal = valve(id).pos; break;
      }
      case "step": {
        const max = d.settings.travel_deg;
        s.editVal = Math.min(max, Math.max(0, s.editVal + Number(el.dataset.v) * STEP));
        break;
      }
      case "save": {
        const id = s.edit; s.edit = null;
        this._call("set_valve", { valve: id, deg: s.editVal }); return;
      }
      case "cancel": s.edit = null; s.editSet = null; s.knx = null; break;
      case "pause": {
        const r = d.rooms.find((x) => x.slug === el.dataset.v);
        this._call("set_pause", { room: r.slug, paused: !r.paused, why: el.dataset.why || "" }); return;
      }
      case "keep-flow": this._call("set_settings", { settings: { keep_flow: !d.settings.keep_flow } }); return;
      case "pv-save": {
        const val = (s.pv ?? d.settings.pv_entity ?? "").trim(); s.pv = null;
        this._call("set_settings", { settings: { pv_entity: val } }); return;
      }
      case "foreign": {
        const r = d.rooms.find((x) => x.slug === el.dataset.v);
        this._call("set_foreign", { room: r.slug, foreign: !r.foreign }); return;
      }
      case "exclude": {
        const id = Number(el.dataset.v);
        this._call("set_excluded", { valve: id, excluded: !valve(id).excluded }); return;
      }
      case "range": s.range = Number(el.dataset.v); break;
      case "export": this._download(); return;
      case "note-save": {
        const t = s.note.trim(); s.note = "";
        if (t) this._call("note", { text: t }); else this._render();
        return;
      }
      case "set-edit": s.editSet = el.dataset.v; s.editVal = d.settings[el.dataset.v]; break;
      case "set-step": {
        const k = s.editSet;
        const inc = k === "travel_deg" ? STEP : k === "tolerance" ? 0.1 : k.startsWith("learn_") ? 10 : 6;
        s.editVal = Math.round((s.editVal + Number(el.dataset.v) * inc) * 10) / 10;
        break;
      }
      case "set-save": {
        const k = s.editSet; s.editSet = null;
        this._call("set_settings", { settings: { [k]: s.editVal } }); return;
      }
      case "reset":
        if (!s.confirmReset) { s.confirmReset = true; break; }
        s.confirmReset = false;
        this._call("reset_learning"); return;
      default: return;
    }
    this._render();
  }

  // ------------------------------------------------------------ helpers

  _roomsSorted() {
    return [...this._s.data.rooms].sort((a, b) => STATUS[a.status][2] - STATUS[b.status][2]);
  }

  _circText(r) {
    const ids = r.valves.map((v) => "V" + v);
    let t = ids.length > 1 ? `${ids.length} Kreise: ${ids.join(" · ")}` : ids[0];
    if (r.spread_min !== null && r.spread_min !== undefined) {
      t += r.spread_min === r.spread_max
        ? ` · Spreizung ${num(r.spread_min)} K`
        : ` · Spreizung ${num(r.spread_min)}–${num(r.spread_max)} K`;
    }
    return t;
  }

  _statusText(r) {
    if (r.status === "auto") {
      const a = r.auto || {};
      const vs = r.valves.map((id) => this._s.data.valves.find((v) => v.id === id)).filter((v) => v.knx);
      const pct = vs.length ? vs.map((v) => num(v.pct, 0) + " %").join(" · ") : "";
      return `Automatik · ${pct}${a.pred !== undefined && a.pred !== null ? " · Prognose " + num(a.pred) + "°" : ""}${r.zone ? " · Zone " + r.zone : ""}`;
    }
    if (r.status === "knx") {
      const run = r.valves.map((id) => this._s.data.valves.find((v) => v.id === id)).filter((v) => v.learn);
      if (run.length) return `Lernlauf läuft: ${run.map((v) => `V${v.id} bei ${v.learn.pct} %`).join(" · ")}`;
      return "Stellantrieb, Stellwert in Prozent";
    }
    if (r.status === "paused") return `Pausiert${r.paused && r.paused.why ? ": " + r.paused.why : ""}`;
    if (r.airing && r.status !== "adjust" && r.status !== "setup") return "Lüften erkannt, Messung pausiert";
    if (r.status === "measuring") {
      return `Messung läuft (${num(r.phase_hours, 0)} von ${num(this._s.data.settings.phase_hours, 0)} h)`;
    }
    return STATUS[r.status][0];
  }

  // ------------------------------------------------------------ views

  _roomList() {
    return `<div class="group">${this._roomsSorted().map((r) => `
      <button class="row room ${this._s.room === r.slug && this._desktop ? "sel" : ""}" data-a="room" data-v="${r.slug}">
        <div class="grow">
          <div class="t">${esc(r.name)}</div>
          <div class="sub" style="color:${STATUS[r.status][1]}">${esc(this._statusText(r))}</div>
          <div class="fine">${esc(this._circText(r))}</div>
        </div>
        <div class="right">
          <div class="val">${num(r.ist)}°</div>
          <div class="fine">${r.soll === null ? "kein Soll" : "Soll " + num(r.soll) + "°"}</div>
        </div>
        ${CHEV}
      </button>`).join("")}</div>`;
  }

  _tiles() {
    const d = this._s.data;
    const tile = (l, v) => `<div class="tile"><div class="fine">${l}</div><div class="val">${v}</div></div>`;
    return `<div class="tiles">${tile("Außen", num(d.outdoor) + "°")}${tile("Vorlauf", num(d.vl) + "°")}${tile("Betrieb", d.heating ? "Heizen" : "Pause")}</div>`;
  }

  _home() {
    const d = this._s.data;
    const next = this._roomsSorted().find((r) => r.status === "adjust");
    const todo = next ? next.valves.map((id) => d.valves.find((v) => v.id === id)).filter((v) => v.move) : [];
    const hint = next ? `
      <button class="hint" data-a="room" data-v="${next.slug}">
        <div class="grow"><div class="t">${esc(next.name)}: ${todo.length === 1 ? "1 Ventil" : todo.length + " Ventile"} anpassen</div>
        <div class="sub">${esc(todo.map((v) => `V${v.id} auf ${v.target_txt}`).join(" · "))}</div></div>
        <span class="pill">Öffnen</span>
      </button>` : "";
    return `${this._tiles()}${hint}${this._curveHint()}${this._curveEval()}<div class="cap">Räume</div>${this._roomList()}
      <div class="foot">Messung alle 5 min. Lüften, Abtauung, Warmwasser und pausierte Räume zählen nicht.</div>`;
  }

  // Mehrere Räume bei offenen Ventilen zu kalt: das ist die Heizkurve, kein Ventil.
  _curveHint() {
    const c = this._s.data.curve_hint || [];
    if (!c.length) return "";
    return `<div class="card"><div class="lbl" style="color:var(--amb)">Heizkurve</div>
      <div>${c.length} Räume sind zu kalt, obwohl ihre Ventile offen sind.</div>
      <div class="sub">${esc(c.map((x) => `${x.name} ${num(x.diff)} K`).join(" · "))}</div>
      <div class="sub">Mehr als offen geht nicht. Entweder Heizkurve etwas steiler stellen oder Wunschtemperatur senken.</div></div>`;
  }

  // Heizkurve am Leitraum bewertet: der Raum, der am meisten braucht, soll offen sein und gerade sein Soll erreichen.
  _curveEval() {
    const d = this._s.data;
    const e = d.curve_eval || {};
    if (!e.verdict) return "";
    const col = e.verdict === "passt" ? "var(--ink)" : "var(--amb)";
    const head = e.verdict === "hoch" ? `Heizkurve: Vorlauf etwa ${num(e.dvl)} K senken` : e.verdict === "tief" ? "Heizkurve: etwas anheben" : "Heizkurve passt";
    const name = (k) => (d.units.find((u) => u.key === k) || {}).name || k;
    const units = (e.units || []).slice().sort((a, b) => b.u - a.u);
    return `<div class="card"><div class="lbl" style="color:${col}">${esc(head)}</div>
      <div class="sub">${esc(e.text)}</div>
      ${units.length ? units.map((u) => `<div class="line sub"><span>${u.unit === e.leit ? "<b>" + esc(u.name) + "</b> · Leitraum" : esc(u.name)}</span><span>${Math.round(u.u * 100)} % Wirkung · ${u.dev > 0 ? "+" : ""}${num(u.dev)} K</span></div>`).join("") : ""}
      <div class="sub">Mittel der letzten 24 h Heizbetrieb. ${d.leitraum ? "Fester Leitraum: " + esc(name(d.leitraum)) + "." : "Leitraum wird erkannt (Einstellungen)."} Nur ein Vorschlag, die Heizkurve stellst du an der Wärmepumpe.</div></div>`;
  }

  // Drehscheibe: 0° oben, im Uhrzeigersinn = zudrehen. Zeigt Stellung jetzt, Ziel und den Drehweg.
  _dial(from, to) {
    const C = 100, R = 70;
    const pt = (deg, r) => {
      const a = ((deg % 360) - 90) * Math.PI / 180;
      return [(C + r * Math.cos(a)).toFixed(1), (C + r * Math.sin(a)).toFixed(1)];
    };
    const diff = to - from;
    const closing = diff > 0;
    const col = "var(--acc)";
    let ticks = "";
    for (let i = 0; i < 16; i++) {
      const d = i * 22.5, major = i % 4 === 0;
      const [x1, y1] = pt(d, R + 4), [x2, y2] = pt(d, R + (major ? 14 : 9));
      ticks += `<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="var(--mut)" stroke-width="${major ? 2 : 1}"/>`;
    }
    const labels = [[0, "0°"], [90, "90°"], [180, "180°"], [270, "270°"]].map(([d, t]) => {
      const [x, y] = pt(d, R + 24);
      return `<text x="${x}" y="${y}" font-size="11" text-anchor="middle" dominant-baseline="central" fill="var(--mut)">${t}</text>`;
    }).join("");
    let arc = "";
    const span = Math.min(Math.abs(diff), 359.9);
    if (span > 0) {
      const [sx, sy] = pt(from, R);
      const end = from + (closing ? span : -span);
      const [ex, ey] = pt(end, R);
      arc = `<path d="M ${sx} ${sy} A ${R} ${R} 0 ${span > 180 ? 1 : 0} ${closing ? 1 : 0} ${ex} ${ey}" fill="none" stroke="${col}" stroke-width="10" stroke-linecap="butt"/>`;
      // Pfeilspitze am Ziel, in Drehrichtung
      const tip = pt(end + (closing ? 7 : -7), R), b1 = pt(end, R - 10), b2 = pt(end, R + 10);
      arc += `<polygon points="${tip[0]},${tip[1]} ${b1[0]},${b1[1]} ${b2[0]},${b2[1]}" fill="${col}"/>`;
    }
    const [fx, fy] = pt(from, R - 16), [tx, ty] = pt(to, R - 16);
    const hand = (x, y, c, w, dash) => `<line x1="${C}" y1="${C}" x2="${x}" y2="${y}" stroke="${c}" stroke-width="${w}" stroke-linecap="round" ${dash ? 'stroke-dasharray="4 4"' : ""}/>`;
    const turns = Math.floor(Math.abs(diff) / 360);
    const mid = span === 0 ? "bleibt" : fmtU(Math.abs(diff));
    const dir = span === 0 ? "" : (closing ? "zudrehen ↻" : "aufdrehen ↺");
    return `<div class="dial"><svg viewBox="-14 -6 228 212" width="200" height="186" role="img" aria-label="Drehweg: ${mid} ${dir}">
      <circle cx="${C}" cy="${C}" r="${R}" fill="none" stroke="var(--hair)" stroke-width="10"/>
      ${ticks}${labels}${arc}
      ${hand(fx, fy, "var(--mut)", 3, true)}
      ${span === 0 ? "" : hand(tx, ty, col, 4, false)}
      <circle cx="${C}" cy="${C}" r="5" fill="var(--ink)"/>
    </svg>
    <div class="dialtxt"><div class="big" style="color:${span === 0 ? "var(--ink)" : col}">${mid}</div>
      <div class="t">${dir}</div>
      ${turns ? `<div class="sub">davon ${turns} volle Umdrehung${turns > 1 ? "en" : ""}</div>` : ""}
      <div class="sub">gestrichelt: jetzt ${fmtU(from)}</div>
      ${span === 0 ? "" : `<div class="sub">Zeiger: Ziel ${fmtU(to)}</div>`}</div></div>`;
  }

  _stateChip(v) {
    if (!v.state) return "";
    const c = v.state === "zu" ? "var(--mut)" : v.state === "gedrosselt" ? "var(--amb)" : "var(--ink)";
    return ` <span class="chipst" style="color:${c}">gemessen: ${v.state}</span>`;
  }

  _curveTable(steps) {
    if (!steps || !steps.length) return "";
    return steps.map((r) => `<div class="line sub"><span class="nw">${r.pct} %</span><span class="rt">RL ${num(r.rl)} °C · Spreizung ${num(r.sp)} K · ${r.min} min${r.steady ? "" : " · nicht ruhig"}</span></div>`).join("");
  }

  // Kennlinie: Stellwert (x) gegen Wirkung (y). Linie = aktiv, gestrichelt = Vorschlag, Punkte = Schätzung aus dem Lernlauf.
  _curveSvg(vc) {
    const W = 260, H = 110, L = 30, B = 20, T = 8, R = 8;
    const x = (p) => L + (p / 100) * (W - L - R), y = (u) => T + (1 - u) * (H - T - B);
    const fn = (c) => (p) => { if (p <= 0) return 0; if (p >= c.p1) return 1; if (p <= c.p0) return 0.02; return Math.max(0.02, Math.min(1, Math.pow((p - c.p0) / (c.p1 - c.p0), c.g))); };
    const path = (c) => { const f = fn(c); let d = ""; for (let p = 0; p <= 100; p += 1) d += `${p ? "L" : "M"}${x(p).toFixed(1)},${y(f(p)).toFixed(1)}`; return d; };
    const grid = [0, 25, 50, 75, 100].map((p) => `<line x1="${x(p)}" y1="${T}" x2="${x(p)}" y2="${H - B}" stroke="var(--hair)"/><text x="${x(p)}" y="${H - 6}" font-size="9" text-anchor="middle" fill="var(--mut)">${p}</text>`).join("");
    const ylab = [0, 0.5, 1].map((u) => `<text x="${L - 4}" y="${y(u) + 3}" font-size="9" text-anchor="end" fill="var(--mut)">${u * 100}</text>`).join("");
    const pts = (vc.pts || []).map(([p, q]) => `<circle cx="${x(p)}" cy="${y(Math.min(1.1, q))}" r="3" fill="var(--amb)"/>`).join("");
    return `<svg viewBox="0 0 ${W} ${H}" width="100%" style="max-width:340px" role="img" aria-label="Kennlinie: Stellwert gegen Wirkung">
      ${grid}${ylab}
      ${vc.cand ? `<path d="${path(vc.cand)}" fill="none" stroke="var(--amb)" stroke-width="2" stroke-dasharray="4 3"/>` : ""}
      <path d="${path(vc.active)}" fill="none" stroke="var(--acc)" stroke-width="2.5"/>${pts}</svg>
      <div class="fine">x: Stellwert % · y: Wirkung % · Linie aktiv${vc.cand ? " · gestrichelt Vorschlag" : ""}${vc.pts && vc.pts.length ? " · Punkte: Schätzung je Lernstufe" : ""}</div>`;
  }

  _curveBox(v) {
    const vc = v.vcurve;
    if (!vc) return "";
    const notes = [vc.why, vc.check, vc.room_check].filter((x) => x);
    return `<div class="lbl" style="margin-top:12px">Kennlinie</div>
      ${this._curveSvg(vc)}
      <div class="sub">${esc(vc.text)}</div>
      ${vc.cand ? `<div class="sub" style="color:var(--amb)">Vorschlag: ${esc(vc.cand_text)}. Wird übernommen, sobald die Raumreaktion ihn bestätigt.</div>
        <div class="acts"><button class="btn pri" data-a="curve" data-v="${v.id}" data-do="accept">Vorschlag jetzt übernehmen</button></div>` : ""}
      ${notes.map((t) => `<div class="sub">${esc(t)}</div>`).join("")}
      ${vc.active.src !== "Annahme" ? `<div class="acts"><button class="btn" data-a="curve" data-v="${v.id}" data-do="reset">Zurück auf die Annahme</button></div>` : ""}`;
  }

  // Ventil mit Stellantrieb: Stellwert in Prozent, Lernlauf.
  _knxRow(v) {
    const s = this._s;
    const L = v.learn;
    let body;
    if (L) {
      body = `
        <div class="lbl" style="margin-top:10px;color:var(--acc)">Lernlauf · Stufe ${L.i + 1} von ${L.n} · ${L.pct} %</div>
        <div class="sub">${L.min} min in dieser Stufe, davon ${L.calm} min Heizbetrieb. Weiter nach ${L.lo} min, sobald der Rücklauf ruhig ist, spätestens nach ${L.hi} min.</div>
        <div class="sub">Stufen: ${L.steps.map((p, i) => (i === L.i ? `<b>${p}</b>` : p)).join(" → ")} %, danach zurück auf ${num(L.prev, 0)} %.</div>
        ${this._curveTable(L.res)}
        <div class="acts"><button class="btn" data-a="learn" data-v="${v.id}" data-run="0">Lernlauf stoppen</button></div>`;
    } else if (s.pct && s.pct.id === v.id) {
      body = `
        <div class="editor">
          <button class="sq" data-a="pct-step" data-v="-5" aria-label="5 Prozent weniger">−</button>
          <div class="ev"><div class="big">${s.pct.val} %</div><div class="sub">0 % = zu · 100 % = dauernd offen</div></div>
          <button class="sq" data-a="pct-step" data-v="5" aria-label="5 Prozent mehr">+</button>
        </div>
        <div class="acts half"><button class="btn" data-a="pct-step" data-v="-1">−1 %</button><button class="btn" data-a="pct-step" data-v="1">+1 %</button></div>
        <div class="acts"><button class="btn pri" data-a="pct-save">Setzen</button><button class="btn" data-a="pct-cancel">Abbrechen</button></div>`;
    } else {
      const c = v.curve;
      const when = c ? new Date(c.t).toLocaleString("de-DE", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) : "";
      body = `
        <div class="acts">
          <button class="btn" data-a="pct-edit" data-v="${v.id}">Stellwert ändern</button>
          <button class="btn pri" data-a="learn" data-v="${v.id}" data-run="1">Lernlauf starten</button>
        </div>
        ${c && c.steps.length ? `<div class="lbl" style="margin-top:12px">Lernlauf vom ${when}${c.done ? "" : " (abgebrochen)"}</div>${this._curveTable(c.steps)}` : ""}
        ${this._curveBox(v)}`;
    }
    return `
      <div class="card valve">
        <div class="line"><span class="t">V${v.id} <span class="sub">${esc(v.schild)}</span></span><span class="val">${v.pct === null ? "–" : num(v.pct, 0) + " %"}</span></div>
        <div class="line sub"><span>Stellantrieb</span><span>${v.pct === null ? "Regler liefert keinen Wert" : ""}</span></div>
        ${s.minEdit && s.minEdit.id === v.id ? `
          <div class="lbl" style="margin-top:10px">Mindest-Stellwert</div>
          <div class="editor"><button class="sq" data-a="min-step" data-v="-1" aria-label="1 Prozent weniger">−</button>
            <div class="ev"><div class="big">${s.minEdit.val} %</div><div class="sub">darunter stellt die App nie</div></div>
            <button class="sq" data-a="min-step" data-v="1" aria-label="1 Prozent mehr">+</button></div>
          <div class="acts"><button class="btn pri" data-a="min-save">Speichern</button><button class="btn" data-a="min-reset" data-v="${v.id}">Aus dem Abgleich</button><button class="btn" data-a="min-cancel">Abbrechen</button></div>`
        : `<button class="line sub linkrow" data-a="min-edit" data-v="${v.id}"><span>Mindest-Stellwert</span><span>${num(v.min_pct, 0)} % · ${v.min_own ? "eigener Wert" : "aus dem Abgleich"} ›</span></button>`}
        ${v.base_pct !== null && v.base_pct !== undefined ? `<div class="line sub"><span>Grundstellung</span><span>${num(v.base_pct, 0)} %${v.pct !== null ? " · jetzt " + (v.pct - v.base_pct > 0 ? "+" : v.pct - v.base_pct < 0 ? "−" : "") + num(Math.abs(v.pct - v.base_pct), 0) + " %" : ""}</span></div>` : ""}
        <div class="line sub"><span>Rücklauf ${num(v.rl)} °C · Spreizung ${num(v.spread)} K</span><span>${v.effect === null ? "" : "Wirkung " + Math.round(v.effect * 100) + " %"}</span></div>
        ${body}
      </div>`;
  }

  // Automatik je Raum oder Zone: Schalter, Grundstellung, Prognose, Modellgüte, letzter Grund.
  _autoCard(r) {
    const u = r.unit_view || {};
    const a = u.auto || { on: false };
    const m = u.model;
    const quality = !m ? "noch kein Raummodell" : m.ok
      ? `Raummodell gut (Güte ${num(m.r2, 2)}, Totzeit ${m.tau} h, ${m.n} Stunden)`
      : `Raummodell noch unsicher (Güte ${num(m.r2, 2)}, ${m.n} Stunden). Bis dahin nach Raumtrend.`;
    const trend = u.trend === null || u.trend === undefined ? "–" : (u.trend > 0 ? "+" : "") + num(u.trend, 2);
    const next = a.base_next ? new Date(a.base_next).toLocaleString("de-DE", { weekday: "short", hour: "2-digit", minute: "2-digit" }) : "";
    return `<div class="card">
      <div class="line"><span class="lbl" style="margin:0">Automatik${u.zone ? " · Zone " + esc(u.name) : ""}</span>
        <button class="btn ${a.on ? "" : "pri"}" data-a="auto" data-v="${r.slug}" data-on="${a.on ? 0 : 1}">${a.on ? "Ausschalten" : "Einschalten"}</button></div>
      ${u.zone ? `<div class="sub">${esc(r.zone_text)}: geregelt wird das Mittel aller Räume der Zone.</div>` : ""}
      ${a.on && a.base_txt ? `<div class="line sub"><span>Grundstellung${a.base_fixed ? " (Leitraum, bleibt offen)" : ""}</span><span>${esc(a.base_txt)}</span></div>
        <div class="line sub"><span>Korrektur jetzt</span><span>${a.corr === null || a.corr === undefined ? "–" : (a.corr > 0 ? "+" : "") + Math.round(a.corr * 100) + " % Wirkung"}</span></div>
        ${a.base_fixed ? "" : `<div class="line sub"><span>Nachführen</span><span>ab ${esc(next)}, höchstens 10 %</span></div>`}` : ""}
      ${a.on ? `<div class="line sub"><span>${a.mode === "Modell" ? "Prognose" : "Erwartet"}</span><span>${a.pred === undefined ? "–" : num(a.pred, 2) + " °C"}</span></div>` : ""}
      <div class="line sub"><span>Trend jetzt</span><span>${trend} K/h</span></div>
      <div class="line sub"><span>Schritt höchstens / Korrektur bis</span><span>${Math.round(u.max_du * 100)} % / ± ${Math.round(u.corr_max * 100)} %</span></div>
      <div class="sub">${esc(quality)}</div>
      ${a.on && a.why ? `<div class="sub">${esc(a.why)}</div>` : ""}
      ${a.on ? "" : `<div class="sub">${r.soll === null ? "Erst eine Wunschtemperatur festlegen." : "Aus: der Stellwert bleibt, wie er ist."}</div>`}
    </div>`;
  }

  // Reserve und Zone für jeden Raum: warum die App vorsichtig oder mutig stellt.
  _designCard(r) {
    const d = r.design || {};
    const res = r.reserve === null || r.reserve === undefined ? "keine (Heizlast negativ: wird mitgeheizt)" : `${num(r.reserve, 1)} · ${r.reserve_class}`;
    const meaning = { knapp: "Fußboden reicht gerade: kaum drosseln, Mindest-Stellwert mindestens 30 %.", mittel: "normal drosseln.", viel: "viel Fläche für die Heizlast: tiefer starten, größere Schritte.", unbekannt: "" }[r.reserve_class] || "";
    return `<div class="card"><div class="line sub"><span>Reserve laut Heizlast</span><span>${esc(res)}</span></div>
      <div class="fine">${esc(d.quelle || "")}${meaning ? " · " + esc(meaning) : ""}</div>
      ${d.note ? `<div class="sub" style="color:var(--amb)">${esc(d.note)}</div>` : ""}
      ${r.zone && !r.unit_knx ? `<div class="sub">Teil der Zone ${esc(r.zone)}: ${esc(r.zone_text)}. Bewertet wird das Mittel der Zone, empfohlen wird ein Ventil der ganzen Zone.</div>` : ""}</div>`;
  }

  _valveRow(v) {
    const s = this._s;
    if (v.knx) return this._knxRow(v);
    let right;
    if (v.excluded) right = `<span class="muted">bewusst zu</span>`;
    else right = `<span class="val">${v.target_closed ? "zu · " : ""}${esc(v.target_txt)}</span>`;
    const move = v.move === null ? "" : `<span style="color:${v.move === 0 ? "var(--mut)" : "var(--acc)"}">${esc(v.move_txt)}</span>`;
    const actions = s.edit === v.id ? this._editor() : `
      <div class="acts">
        ${v.move ? `<button class="btn pri" data-a="done" data-v="${v.id}">Erledigt</button>` : ""}
        <button class="btn" data-a="edit" data-v="${v.id}">Anders eingestellt</button>
      </div>`;
    return `
      <div class="card valve">
        <div class="line"><span class="t">V${v.id} <span class="sub">${esc(v.schild)}</span></span>${right}</div>
        <div class="line sub"><span>jetzt ${esc(v.pos_txt)}</span>${move}</div>
        <div class="line sub"><span>Rücklauf ${num(v.rl)} °C · Spreizung ${num(v.spread)} K</span>${this._stateChip(v)}</div>
        ${v.move && s.edit !== v.id ? this._dial(v.pos, v.target) : ""}
        ${actions}
      </div>`;
  }

  _editor() {
    const s = this._s;
    const cur = s.data.valves.find((v) => v.id === s.edit);
    return `
      ${cur ? this._dial(cur.pos, s.editVal) : ""}
      <div class="editor">
        <button class="sq" data-a="step" data-v="-1" aria-label="22,5 Grad auf">−</button>
        <div class="ev"><div class="big">${fmtU(s.editVal)}</div><div class="sub">${num(s.editVal, 2).replace(/,?0+$/, "")}° ab offen</div></div>
        <button class="sq" data-a="step" data-v="1" aria-label="22,5 Grad zu">+</button>
      </div>
      <div class="acts half">
        <button class="btn" data-a="step" data-v="-0.5">½ Raste auf</button>
        <button class="btn" data-a="step" data-v="0.5">½ Raste zu</button>
      </div>
      <div class="acts">
        <button class="btn pri" data-a="save">Speichern</button>
        <button class="btn" data-a="cancel">Abbrechen</button>
      </div>`;
  }

  _room() {
    const d = this._s.data;
    const r = d.rooms.find((x) => x.slug === this._s.room) || this._roomsSorted()[0];
    const vs = r.valves.map((id) => d.valves.find((v) => v.id === id));
    const pending = vs.filter((v) => v.move).length;
    const soll = r.soll === null
      ? `<button class="btn pri wide" data-a="soll" data-room="${r.slug}" data-v="set">Wunschtemperatur festlegen (20 °C)</button>`
      : `<div class="stepper">
          <button class="sq" data-a="soll" data-room="${r.slug}" data-v="-0.5" aria-label="0,5 Grad weniger">−</button>
          <div class="soll">${num(r.soll)} °C</div>
          <button class="sq" data-a="soll" data-room="${r.slug}" data-v="0.5" aria-label="0,5 Grad mehr">+</button>
        </div>`;
    const canEval = r.soll !== null && !pending && r.status !== "nocalc" && !r.knx && r.ist !== null && !r.airing && !r.paused;
    const since = r.paused ? new Date(r.paused.t).toLocaleString("de-DE", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) : "";
    const pause = r.paused
      ? `<div class="card"><div class="fine">Pausiert seit ${since}${r.paused.why ? " · " + esc(r.paused.why) : ""}</div>
          <div class="sub">Werte dieses Raums zählen nicht. Empfehlungen gibt es erst nach dem Fortsetzen.</div>
          <button class="btn pri wide" data-a="pause" data-v="${r.slug}">Fortsetzen</button></div>`
      : `<div class="card"><div class="fine">Raum pausieren, wenn Messwerte nichts über die Heizung sagen</div>
          <div class="chips">${["Fenster gekippt", "Gäste", "Anderes"].map((w) => `<button class="chip" data-a="pause" data-v="${r.slug}" data-why="${w}">${w}</button>`).join("")}</div></div>`;
    return `
      ${this._desktop ? "" : `<button class="back" data-a="view" data-v="home"><svg aria-hidden="true" width="10" height="16" viewBox="0 0 10 16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M8 1L2 8l6 7"/></svg>Übersicht</button>`}
      <div class="hero">
        <h2>${esc(r.name)}</h2>
        <div class="temp">${num(r.ist)}°</div>
        <div class="sub" style="color:${STATUS[r.status][1]}">${esc(this._statusText(r))}</div>
        <div class="fine">Außen ${num(d.outdoor)} °C · Vorlauf ${num(d.vl)} °C</div>
        ${r.zone ? `<div class="fine">Zone ${esc(r.zone)}: bewertet zusammen mit ${esc((r.zone_rooms || []).filter((x) => x !== r.slug).map((x) => (d.rooms.find((y) => y.slug === x) || {}).name || x).join(", "))}</div>` : ""}
      </div>
      <div class="card"><div class="fine">Wunschtemperatur</div>${soll}</div>
      ${r.unit_knx ? this._autoCard(r) : ""}
      ${r.note ? `<div class="card dark"><div class="fine">Grund</div><div>${esc(r.note)}</div></div>` : ""}
      <div class="cap">Ventile${r.knx ? "" : vs.length > 1 ? ` · ${vs.length} Kreise, pro Schritt wird eines verstellt` : ""}</div>
      ${vs.map((v) => this._valveRow(v)).join("")}
      ${pending > 1 ? `<button class="btn pri wide" data-a="apply" data-v="${r.slug}">Alle wie angezeigt eingestellt</button>` : ""}
      ${pending && !r.knx ? `<button class="btn wide" data-a="reject" data-v="${r.slug}">Empfehlung ablehnen</button>` : ""}
      ${canEval ? `<button class="btn ${pending ? "" : "pri"} wide" data-a="evaluate" data-v="${r.slug}">Jetzt bewerten</button>` : ""}
      ${this._designCard(r)}
      ${pause}
      <label class="chk"><input type="checkbox" data-a="foreign" data-v="${r.slug}" ${r.foreign ? "checked" : ""}> Raum wird fremdbeheizt (Durchleitungen, Geräte). Zu warm bei geschlossenen Ventilen ist dann kein Fehler.</label>
      ${r.status === "knx" || r.status === "auto" ? `<div class="foot">Ventile mit Stellantrieb bekommen einen Stellwert in Prozent. Der Aktor taktet: bei 50 % ist der Antrieb die halbe Zeit bestromt. Der Lernlauf fährt die Stufen ab und misst je Stufe den Rücklauf. Abtauung und Warmwasser zählen nicht zur Stufenzeit. Die Automatik hat eine Grundstellung je Raum, mit der er im Mittel auf Soll bleibt. Sie wird höchstens einmal am Tag um bis zu 10 % nachgeführt. Darum herum korrigiert die Automatik kurz: sie rechnet vor, wo der Raum in einigen Stunden steht, und wählt die kleinste Änderung, die ihn ans Soll bringt. Gerechnet wird in Wirkung, die Kennlinie je Antrieb macht daraus den Stellwert. Nie unter dem Mindest-Stellwert, nie unter die Sicherheitsgrenze für den Gesamtdurchfluss. Ein Handeingriff pausiert sie für 4 Stunden.</div>` : ""}
      <div class="foot">Stellung immer ab offen (Stift berührt). Bis 0 U + 292,5° sind die Ventile praktisch offen, geregelt wird ab 0 U + 315° in Schritten von 22,5°, eintragen lassen sich auch halbe Rasten. Ob ein Ventil offen, gedrosselt oder zu ist, misst die App am Rücklauf, sobald er nach dem Drehen ruhig ist. Lüften und Abtauung werden erkannt und nicht bewertet. Alles wird protokolliert.</div>`;
  }

  _valves() {
    const d = this._s.data;
    const roomName = (slug) => d.rooms.find((r) => r.slug === slug).name;
    return `
      <h2>Ventilstellungen</h2>
      <div class="sub">0 U + 0° = offen (Stift berührt). Anschlag = ${fmtU(d.settings.travel_deg)}. Zu sind die Ventile je nach Ventil zwischen 0 U + 315° und 1 U + 0°. Ventile mit Stellantrieb zeigen den Stellwert in Prozent. Antippen zum Ändern.</div>
      <div class="group">
      ${d.valves.map((v) => `
        <div class="vrow">
          <button class="row" data-a="edit" data-v="${v.id}">
            <div class="grow"><div class="t">V${v.id} <span class="sub">${esc(v.schild)}</span></div>
            <div class="sub">${esc(roomName(v.room))}${v.knx ? " · Stellantrieb" + (v.learn ? " · Lernlauf" : "") : `${v.excluded ? " · bewusst zu" : ""}${v.dir ? " · zuletzt " + v.dir + "gedreht" : ""}${this._stateChip(v)}`}</div></div>
            <div class="right"><div class="t">${v.knx ? (v.pct === null ? "– %" : num(v.pct, 0) + " %") : esc(v.pos_txt)}</div><div class="fine">RL ${num(v.rl)} °C</div></div>
            ${CHEV}
          </button>
          ${this._s.edit === v.id ? `${v.knx ? `<div class="sub knxnote">Handstellung am Ventil: ${esc(v.pos_txt)}. Sie wird nur notiert, gestellt wird über den Antrieb.</div>` : ""}${this._editor()}
            ${v.knx ? "" : `<label class="chk"><input type="checkbox" data-a="exclude" data-v="${v.id}" ${v.excluded ? "checked" : ""}> bewusst zu (keine Empfehlung)</label>`}
            <div class="knxbox">
              <div class="lbl">Stellantrieb (KNX)</div>
              <input type="text" data-a="knx" value="${esc(this._s.knx ?? v.knx ?? "")}" placeholder="number.v${v.id}_stellgrosse" autocapitalize="off" autocomplete="off" spellcheck="false" aria-label="Regler für den Stellantrieb von V${v.id}">
              <button class="btn wide" data-a="knx-save" data-v="${v.id}">${v.knx ? "Regler speichern" : "Als Ventil mit Stellantrieb führen"}</button>
              <div class="sub">Der Regler aus Home Assistant, der den Stellwert in Prozent setzt. Leer speichern = wieder Handventil.</div>
            </div>` : ""}
        </div>`).join("")}
      </div>`;
  }

  _log() {
    const s = this._s;
    const d = s.data;
    const ranges = [[7, "7 Tage"], [30, "30 Tage"], [90, "90 Tage"], [0, "Alles"]];
    const color = (t) => (t === "Auffällig" || t === "Grenze" || t === "Schließpunkt" || t === "Lüften" || t === "Heizkurve" || t === "Sicherheit" ? "var(--amb)" : t === "Empfehlung" || t === "Lernlauf" || t === "Automatik" || t === "Kennlinie" ? "var(--acc)" : "var(--ink)");
    const time = (iso) => new Date(iso).toLocaleString("de-DE", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
    return `
      <h2>Protokoll</h2>
      <div class="card">
        <div class="lbl">Exportieren</div>
        <div class="chips">${ranges.map(([v, l]) => `<button class="chip ${s.range === v ? "on" : ""}" data-a="range" data-v="${v}">${l}</button>`).join("")}</div>
        <button class="btn pri wide" data-a="export">Protokoll als CSV</button>
        <div class="sub">Eine Datei: alle Änderungen und Hinweise plus Messwerte alle 5 min, auch von der Wärmepumpe. Trennzeichen „;“, öffnet direkt in Excel.</div>
      </div>
      <div class="card">
        <div class="lbl">Notiz</div>
        <textarea data-a="note" rows="2" placeholder="z. B. Fenster Schlafzimmer offen">${esc(s.note)}</textarea>
        <button class="btn wide" data-a="note-save">Notiz speichern</button>
      </div>
      <div class="group">
        ${d.log.map((e) => `<div class="entry"><div class="fine">${time(e.t)} · ${esc(e.typ)}${e.raum ? " · " + esc(e.raum) : ""}</div>
          <div style="color:${color(e.typ)}">${esc(e.text)}</div></div>`).join("")}
      </div>`;
  }

  _settingRow(key, label, value) {
    const s = this._s;
    if (s.editSet === key) {
      const shown = key === "travel_deg" ? `${fmtU(s.editVal)} = ${num(s.editVal, 1)}°` : key === "tolerance" ? `${num(s.editVal)} K` : key.startsWith("learn_") ? `${num(s.editVal, 0)} min` : `${num(s.editVal, 0)} h`;
      return `<div class="card"><div class="lbl">${label}</div>
        <div class="editor"><button class="sq" data-a="set-step" data-v="-1">−</button>
        <div class="ev"><div class="big">${shown}</div></div>
        <button class="sq" data-a="set-step" data-v="1">+</button></div>
        <div class="acts"><button class="btn pri" data-a="set-save">Speichern</button><button class="btn" data-a="cancel">Abbrechen</button></div></div>`;
    }
    return `<button class="row card" data-a="set-edit" data-v="${key}"><div class="grow"><div class="fine">${label}</div><div class="val">${value}</div></div>${CHEV}</button>`;
  }

  _safetyCard() {
    const s = this._s;
    const d = s.data;
    const sf = d.settings.safety || {};
    const notes = Object.entries((d.safety || {}).notes || {});
    const total = s.totalEdit !== null ? `
        <div class="editor"><button class="sq" data-a="total-step" data-v="-5" aria-label="5 Prozent weniger">−</button>
          <div class="ev"><div class="big">${s.totalEdit} %</div><div class="sub">der Auslegung, nie darunter</div></div>
          <button class="sq" data-a="total-step" data-v="5" aria-label="5 Prozent mehr">+</button></div>
        <div class="acts"><button class="btn pri" data-a="total-save">Speichern</button><button class="btn" data-a="total-cancel">Abbrechen</button></div>`
      : `<button class="line sub linkrow" data-a="total-edit"><span>Gesamtdurchfluss mindestens</span><span>${num(sf.min_total, 0)} % · jetzt ${num((d.safety || {}).total, 0)} % ›</span></button>`;
    return `<div class="card"><div class="lbl">Sicherheit</div>
      ${total}
      <div class="sub">Geschätzter Durchfluss aller Kreise als Anteil der Auslegung aus dem Abgleich. Eigene Grenze der App, kein Herstellerwert. Gilt für Automatik, Lernlauf und Stellwerte aus der App. Öffnen geht immer.</div>
      <div class="lbl" style="margin-top:12px">Volumenstrom der Wärmepumpe (optional)</div>
      <input type="text" data-a="flow" value="${esc(s.flow ?? sf.flow_entity ?? "")}" placeholder="sensor.wp_volumenstrom" autocapitalize="off" autocomplete="off" spellcheck="false" aria-label="Sensor Volumenstrom">
      <input type="text" data-a="flow-min" value="${esc(s.flowMin ?? (sf.flow_min ?? ""))}" placeholder="Grenze, gleiche Einheit wie der Sensor" inputmode="decimal" autocomplete="off" aria-label="Grenze Volumenstrom" style="margin-top:8px">
      <button class="btn wide" data-a="flow-save">Speichern</button>
      <div class="sub">Ist ein Sensor eingetragen und meldet er keinen Wert oder liegt unter der Grenze, drosselt die App gar nicht mehr. Die Grenze ist der Wert aus der Anleitung der Wärmepumpe.${d.safety && d.safety.flow !== null && d.safety.flow !== undefined ? " Jetzt: " + num(d.safety.flow, 0) + "." : ""}</div>
      ${notes.length ? notes.map(([k, t]) => `<div class="sub" style="color:var(--amb)">${esc(k)}: ${esc(t)}</div>`).join("") : ""}
      <div class="sub">Den Mindestdurchfluss der Wärmepumpe sichert die Hydraulik (Überströmventil, Puffer oder Kreise ohne Antrieb), nicht die App. Für Ausfälle von Home Assistant im Aktor den Notbetrieb einstellen.</div></div>`;
  }

  _leitCard() {
    const d = this._s.data;
    const e = d.curve_eval || {};
    const cur = d.leitraum || "";
    const chips = [["", "Erkennen"], ...d.units.map((u) => [u.key, u.name])];
    return `<div class="card"><div class="lbl">Leitraum</div>
      <div class="chips wrapchips">${chips.map(([k, l]) => `<button class="chip ${cur === k ? "on" : ""}" data-a="leit" data-v="${k}">${esc(l)}</button>`).join("")}</div>
      <div class="sub">Der Raum, der am meisten braucht. Fest gewählt bleibt seine Grundstellung ganz offen, die Automatik korrigiert dort nur kurz. „Erkennen“: die App zeigt den Leitraum nur an${e.leit ? ` (jetzt ${esc((d.units.find((u) => u.key === e.leit) || {}).name || e.leit)})` : ""}. Am Leitraum bewertet sie die Heizkurve.</div></div>`;
  }

  _settings() {
    const s = this._s;
    const d = s.data;
    const roomName = (slug) => d.rooms.find((r) => r.slug === slug).name;
    return `
      <h2>Einstellungen</h2>
      ${this._settingRow("travel_deg", "Stellweg (offen bis Anschlag)", `${fmtU(d.settings.travel_deg)} = ${num(d.settings.travel_deg, 0)}°`)}
      ${this._settingRow("tolerance", "Toleranz Raumtemperatur", `± ${num(d.settings.tolerance)} K`)}
      ${this._settingRow("phase_hours", "Dauer einer Messphase", `${num(d.settings.phase_hours, 0)} h`)}
      <div class="card">
        <label class="chk"><input type="checkbox" data-a="keep-flow" ${d.settings.keep_flow ? "checked" : ""}> Kreise nie ganz schließen. Der letzte Schritt bleibt eine halbe Raste vor zu, damit immer Wasser fließt.</label>
      </div>
      <div class="card">
        <div class="lbl">PV-Leistung fürs Protokoll (optional)</div>
        <input type="text" data-a="pv" value="${esc(s.pv ?? d.settings.pv_entity ?? "")}" placeholder="sensor.pv_leistung" autocapitalize="off" autocomplete="off" spellcheck="false" aria-label="Sensor für PV-Leistung">
        <button class="btn wide" data-a="pv-save">Speichern</button>
        <div class="sub">Wird nur mitgeschrieben, nicht geregelt. Leer lassen, wenn nicht gewünscht.</div>
      </div>
      <div class="cap">Lernlauf (Ventile mit Stellantrieb)</div>
      <div class="card">
        <div class="lbl">Stufen in Prozent</div>
        <input type="text" data-a="steps" value="${esc(s.steps ?? d.settings.learn_steps.join(", "))}" placeholder="100, 70, 50, 30" inputmode="numeric" autocomplete="off" aria-label="Stufen des Lernlaufs in Prozent">
        <button class="btn wide" data-a="steps-save">Speichern</button>
        <div class="sub">In dieser Reihenfolge. Gilt für den nächsten Lernlauf.</div>
      </div>
      ${this._settingRow("learn_min", "Je Stufe mindestens (Heizbetrieb)", `${num(d.settings.learn_min, 0)} min`)}
      ${this._settingRow("learn_max", "Je Stufe höchstens", `${num(d.settings.learn_max, 0)} min`)}
      <div class="cap">Sicherheit und Heizkurve</div>
      ${this._safetyCard()}
      ${this._leitCard()}
      <div class="card"><div class="lbl">Raummodell</div><div class="sub">${d.hist_hours} Stundenwerte gesammelt (bis 240). Jede volle Stunde wird das Modell je Raum neu berechnet: Vorlauf, Außentemperatur, PV und Durchfluss gegen die Raumtemperatur.</div></div>
      <div class="cap">Handventile</div>
      <div class="card">
        <div class="lbl">Schließpunkt je Ventil</div>
        <div class="sub">Ab dieser Stellung ist das Ventil zu. „gemessen“ = am Rücklauf erkannt, sonst Annahme.</div>
        ${d.valves.map((v) => `<div class="line sub"><span>V${v.id} ${esc(roomName(v.room))}</span><span>${esc(v.close_txt)} · ${v.close_learned ? "gemessen" : "Annahme"}</span></div>`).join("")}
        <div class="sub">Rücklauf eines geschlossenen Kreises: ${num(d.amb)} °C</div>
      </div>
      <div class="card">
        <div class="lbl">Abgleich (bestimmt die Reihenfolge)</div>
        <div class="sub">Kreise mit wenig Bedarf werden zuerst gedrosselt, Kreise mit viel Bedarf zuerst geöffnet.</div>
        ${d.valves.map((v) => `<div class="line sub"><span>V${v.id} ${esc(roomName(v.room))}</span><span>${v.q === null ? "kein Wert" : num(v.q, 2) + " l/min"}</span></div>`).join("")}
      </div>
      <button class="btn wide ${s.confirmReset ? "warn" : ""}" data-a="reset">${s.confirmReset ? "Wirklich zurücksetzen? Nochmal tippen" : "Gemessene Schließpunkte zurücksetzen"}</button>
      <div class="foot">Version ${esc(d.version)}</div>`;
  }

  // ------------------------------------------------------------ render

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
    let body = "";
    if (!d) {
      body = `<div class="pad">${s.error ? `<div class="err">${esc(s.error)}</div>` : "Lädt …"}</div>`;
    } else if (desk) {
      if (!s.room) s.room = (this._roomsSorted().find((r) => r.status === "adjust") || this._roomsSorted()[0]).slug;
      const tabs = [["rooms", "Räume"], ["valves", "Ventile"], ["log", "Protokoll"], ["settings", "Einstellungen"]];
      const tabBar = `<nav class="tabs">${tabs.map(([v, l]) => `<button class="${s.tab === v ? "on" : ""}" data-a="tab" data-v="${v}">${l}</button>`).join("")}</nav>`;
      let content;
      if (s.tab === "rooms") {
        content = `<div class="cols"><div class="col">${this._tiles()}<div class="cap">Räume</div>${this._roomList()}</div><div class="col detail">${this._room()}</div></div>`;
      } else {
        content = `<div class="narrowcol">${s.tab === "valves" ? this._valves() : s.tab === "log" ? this._log() : this._settings()}</div>`;
      }
      body = `${tabBar}<div class="pad">${s.error ? `<div class="err">${esc(s.error)}</div>` : ""}${content}</div>`;
    } else {
      const v = s.view;
      const content = v === "room" ? this._room() : v === "valves" ? this._valves() : v === "log" ? this._log() : v === "settings" ? this._settings() : this._home();
      const nav = [["home", "Räume"], ["valves", "Ventile"], ["log", "Protokoll"], ["settings", "Mehr"]];
      body = `<div class="pad mob">${s.error ? `<div class="err">${esc(s.error)}</div>` : ""}${content}</div>
        <nav class="bottom">${nav.map(([k, l]) => `<button class="${v === k || (v === "room" && k === "home") ? "on" : ""}" data-a="view" data-v="${k}">${icon(k)}${l}</button>`).join("")}</nav>`;
    }
    const scrollY = root.querySelector(".scroll")?.scrollTop || 0;
    const act = root.activeElement && root.activeElement.dataset ? root.activeElement.dataset.a : "";
    const focus = ["note", "pv", "knx", "steps", "flow", "flow-min"].includes(act) ? act : "";
    root.innerHTML = `<style>${CSS}</style><div class="wrap">${header}<div class="scroll">${body}</div></div>`;
    const sc = root.querySelector(".scroll");
    if (sc) sc.scrollTop = scrollY;
    const mb = root.querySelector("ha-menu-button");
    if (mb) { mb.hass = this._hass; mb.narrow = this._narrow; }
    if (focus) { const t = root.querySelector(`[data-a="${focus}"]`); if (t) { t.focus(); t.selectionStart = t.selectionEnd = t.value.length; } }
  }
}

const CSS = `
:host{--acc:#0066cc;--acc-focus:#0071e3;--ink:#1d1d1f;--mut:#6e6e73;--bg:#f5f5f7;--card:#ffffff;--hair:#e0e0e0;--amb:#b25000;--err:#b3261e;
  --chip:rgba(210,210,215,.64);--pearl:#fafafc;--tile:#272729;--tile-ink:#ffffff;--tile-mut:#cccccc;--bar:rgba(245,245,247,.8);
  display:block;height:100%;background:var(--bg);color:var(--ink);
  font:400 1.0625rem/1.47 system-ui,-apple-system,BlinkMacSystemFont,"Inter",sans-serif;letter-spacing:-.022em}
:host(.dark){--acc:#2997ff;--acc-focus:#2997ff;--ink:#f5f5f7;--mut:#a1a1a6;--bg:#000000;--card:#1c1c1e;--hair:#38383a;--amb:#ff9f0a;--err:#ff6961;
  --chip:rgba(118,118,128,.36);--pearl:#2a2a2c;--tile:#2a2a2c;--tile-ink:#ffffff;--tile-mut:#cccccc;--bar:rgba(22,22,23,.8)}
.wrap{display:flex;flex-direction:column;height:100%}
header{display:flex;align-items:center;gap:12px;padding:10px 16px;min-height:60px;box-sizing:border-box;background:var(--bar);
  -webkit-backdrop-filter:saturate(180%) blur(20px);backdrop-filter:saturate(180%) blur(20px);border-bottom:1px solid var(--hair);color:var(--ink)}
header h1{font-size:1.3125rem;font-weight:600;line-height:1.19;letter-spacing:-.01em;margin:0}
.seg{display:flex;background:var(--chip);border-radius:9999px;padding:3px;gap:2px}
.seg button{border:0;background:transparent;color:var(--ink);font-size:.75rem;padding:6px 12px;border-radius:9999px;min-height:32px}
.seg button.on{background:var(--card);font-weight:600}
.scroll{flex:1;overflow:auto}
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
`;

if (!customElements.get("fbh-balance-panel")) customElements.define("fbh-balance-panel", FbhBalancePanel);
