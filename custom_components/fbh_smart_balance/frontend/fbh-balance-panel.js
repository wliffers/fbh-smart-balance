/* FBH Smart Balance – Seitenleisten-Panel für Home Assistant */
const DOMAIN = "fbh_smart_balance";
const STEP = 22.5;

const esc = (s) =>
  String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const num = (v, d = 1) => (v === null || v === undefined || Number.isNaN(v) ? "–" : Number(v).toFixed(d).replace(".", ","));
const fmtU = (deg) => {
  if (deg === null || deg === undefined) return "–";
  const d = Math.round(Math.abs(deg) / STEP) * STEP;
  const u = Math.floor(d / 360);
  const r = d - u * 360;
  return `${u} U + ${String(r).replace(".", ",")}°`;
};
const STATUS = {
  adjust: ["Ventile anpassen", "var(--warning-color, #f59e0b)", 1],
  setup: ["Wunschtemperatur fehlt", "var(--secondary-text-color)", 2],
  measuring: ["Messung läuft", "var(--info-color, #3b82f6)", 3],
  nocalc: ["Keine Berechnung", "var(--secondary-text-color)", 5],
  ok: ["Passt", "var(--success-color, #22c55e)", 4],
};

class FbhBalancePanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._s = {
      data: null, view: "home", room: null, layout: "auto", range: 7,
      edit: null, editVal: 0, note: "", error: "", tab: "rooms", confirmReset: false, editSet: null,
    };
    try { this._s.layout = localStorage.getItem("fbh_balance_layout") || "auto"; } catch (e) { /* ignore */ }
    this.shadowRoot.addEventListener("click", (ev) => this._onClick(ev));
    this.shadowRoot.addEventListener("input", (ev) => {
      if (ev.target.dataset.a === "note") this._s.note = ev.target.value;
    });
  }

  set hass(h) {
    const first = !this._hass;
    this._hass = h;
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

  _load() { if (this._s.edit === null && this._s.editSet === null) this._call("state"); }

  async _download(which) {
    try {
      const res = await this._hass.fetchWithAuth(`/api/${DOMAIN}/export/${which}?tage=${this._s.range}`);
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `fbh_${which}${this._s.range ? "_" + this._s.range + "tage" : ""}.csv`;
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
      case "view": s.view = el.dataset.v; s.edit = null; s.editSet = null; s.confirmReset = false; break;
      case "tab": s.tab = el.dataset.v; s.edit = null; s.editSet = null; s.confirmReset = false; break;
      case "room": s.room = el.dataset.v; s.view = "room"; s.tab = "rooms"; s.edit = null; break;
      case "soll": {
        const r = d.rooms.find((x) => x.slug === el.dataset.room);
        const cur = r.soll ?? 20;
        const next = el.dataset.v === "set" ? 20 : cur + Number(el.dataset.v);
        this._call("set_soll", { room: r.slug, value: Math.min(26, Math.max(14, next)) });
        return;
      }
      case "done": this._call("set_valve", { valve: Number(el.dataset.v), deg: valve(Number(el.dataset.v)).target }); return;
      case "apply": this._call("apply_room", { room: el.dataset.v }); return;
      case "edit": {
        const id = Number(el.dataset.v);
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
      case "cancel": s.edit = null; s.editSet = null; break;
      case "exclude": {
        const id = Number(el.dataset.v);
        this._call("set_excluded", { valve: id, excluded: !valve(id).excluded }); return;
      }
      case "range": s.range = Number(el.dataset.v); break;
      case "export": this._download(el.dataset.v); return;
      case "note-save": {
        const t = s.note.trim(); s.note = "";
        if (t) this._call("note", { text: t }); else this._render();
        return;
      }
      case "set-edit": s.editSet = el.dataset.v; s.editVal = d.settings[el.dataset.v]; break;
      case "set-step": {
        const k = s.editSet;
        const inc = k === "travel_deg" ? STEP : k === "tolerance" ? 0.1 : 6;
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
    if (r.status === "measuring") {
      return `Messung läuft (${num(r.phase_hours, 0)} von ${num(this._s.data.settings.phase_hours, 0)} h)`;
    }
    return STATUS[r.status][0];
  }

  // ------------------------------------------------------------ views

  _roomList() {
    return this._roomsSorted().map((r) => `
      <button class="row room ${this._s.room === r.slug && this._desktop ? "sel" : ""}" data-a="room" data-v="${r.slug}">
        <div class="grow">
          <div class="t">${esc(r.name)}</div>
          <div class="sub" style="color:${STATUS[r.status][1]}">● ${esc(this._statusText(r))}</div>
          <div class="sub">${esc(this._circText(r))}</div>
        </div>
        <div class="right">
          <div class="t">${num(r.ist)} °C</div>
          <div class="sub">${r.soll === null ? "kein Soll" : "Soll " + num(r.soll)}</div>
        </div>
      </button>`).join("");
  }

  _home() {
    const d = this._s.data;
    const next = this._roomsSorted().find((r) => r.status === "adjust");
    const hint = next ? `
      <button class="hint" data-a="room" data-v="${next.slug}">
        <div class="grow"><div class="t">${esc(next.name)}: Ventile anpassen</div>
        <div class="sub">${next.valves.length > 1 ? next.valves.length + " Kreise gemeinsam" : "1 Kreis"}</div></div>
        <div class="chev">›</div>
      </button>` : "";
    return `${hint}<div class="list">${this._roomList()}</div>
      <div class="foot">Außen ${num(d.outdoor)} °C · Vorlauf ${num(d.vl)} °C · ${d.heating ? "Heizbetrieb" : "kein Heizbetrieb"}</div>`;
  }

  _valveRow(v) {
    const s = this._s;
    let right;
    let sub;
    if (v.excluded) {
      right = `<span class="muted">bewusst zu</span>`;
      sub = `jetzt ${esc(v.pos_txt)}`;
    } else if (v.target === null) {
      right = `<span class="muted">kein Abgleichwert</span>`;
      sub = `jetzt ${esc(v.pos_txt)}`;
    } else {
      right = `<span class="big">${esc(v.target_txt)}</span>`;
      sub = `jetzt ${esc(v.pos_txt)}`;
    }
    const move = v.move === null ? "" : `<span style="color:${v.move === 0 ? "var(--success-color,#22c55e)" : "var(--warning-color,#f59e0b)"}">${esc(v.move_txt)}</span>`;
    const actions = s.edit === v.id ? this._editor() : `
      <div class="acts">
        ${v.move ? `<button class="btn pri" data-a="done" data-v="${v.id}">Erledigt</button>` : ""}
        <button class="btn" data-a="edit" data-v="${v.id}">Anders eingestellt</button>
      </div>`;
    return `
      <div class="card valve">
        <div class="line"><span class="t">V${v.id} <span class="sub">${esc(v.schild)}</span></span>${right}</div>
        <div class="line sub"><span>${sub} · Spreizung ${num(v.spread)} K</span>${move}</div>
        ${actions}
      </div>`;
  }

  _editor() {
    const s = this._s;
    return `
      <div class="editor">
        <button class="sq" data-a="step" data-v="-1" aria-label="22,5 Grad auf">−</button>
        <div class="ev"><div class="big">${fmtU(s.editVal)}</div><div class="sub">${num(s.editVal, 1)}° ab offen</div></div>
        <button class="sq" data-a="step" data-v="1" aria-label="22,5 Grad zu">+</button>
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
    const pending = vs.some((v) => v.move);
    const soll = r.soll === null
      ? `<button class="btn pri wide" data-a="soll" data-room="${r.slug}" data-v="set">Wunschtemperatur festlegen (20 °C)</button>`
      : `<div class="stepper">
          <button class="sq" data-a="soll" data-room="${r.slug}" data-v="-0.5" aria-label="0,5 Grad weniger">−</button>
          <div class="soll">${num(r.soll)} °C</div>
          <button class="sq" data-a="soll" data-room="${r.slug}" data-v="0.5" aria-label="0,5 Grad mehr">+</button>
        </div>`;
    const kl = d.kennlinie;
    return `
      ${this._desktop ? "" : `<button class="back" data-a="view" data-v="home">‹ Übersicht</button>`}
      <h2>${esc(r.name)}</h2>
      <div class="sub">Ist ${num(r.ist)} °C · Außen ${num(d.outdoor)} °C · Vorlauf ${num(d.vl)} °C</div>
      <div class="sub" style="color:${STATUS[r.status][1]};margin-top:4px">● ${esc(this._statusText(r))}</div>
      <div class="card"><div class="lbl">Wunschtemperatur</div>${soll}</div>
      <div class="lbl">So einstellen${vs.length > 1 ? ` <span class="sub">· ${vs.length} Kreise gemeinsam</span>` : ""}</div>
      ${vs.map((v) => this._valveRow(v)).join("")}
      ${pending ? `<button class="btn pri wide" data-a="apply" data-v="${r.slug}">Alle wie angezeigt eingestellt</button>` : ""}
      ${r.status === "nocalc" ? `<div class="sub">Für diesen Raum gibt es keine Empfehlung (kein Abgleichwert oder Ventil bewusst zu). Protokolliert wird trotzdem.</div>` : ""}
      <div class="foot">Basis: Abgleich · Raumfaktor ${num(r.factor, 2)} · Kennlinie: ${kl.fitted ? `gelernt aus ${kl.points} Punkten` : `Startannahme, ${kl.points} Punkte`}. Jede Änderung wird protokolliert.</div>`;
  }

  _valves() {
    const d = this._s.data;
    const roomName = (slug) => d.rooms.find((r) => r.slug === slug).name;
    return `
      <h2>Ventilstellungen</h2>
      <div class="sub">0 U + 0° = offen (Stift berührt). Ganz zu = ${fmtU(d.settings.travel_deg)}. Antippen zum Ändern.</div>
      <div class="list">
      ${d.valves.map((v) => `
        <div class="vrow">
          <button class="row" data-a="edit" data-v="${v.id}">
            <div class="grow"><div class="t">V${v.id} <span class="sub">${esc(v.schild)}</span></div>
            <div class="sub">${esc(roomName(v.room))}${v.excluded ? " · bewusst zu" : ""}</div></div>
            <div class="right"><div class="t">${esc(v.pos_txt)}</div><div class="sub">RL ${num(v.rl)} °C</div></div>
          </button>
          ${this._s.edit === v.id ? `${this._editor()}
            <label class="chk"><input type="checkbox" data-a="exclude" data-v="${v.id}" ${v.excluded ? "checked" : ""}> bewusst zu (keine Empfehlung)</label>` : ""}
        </div>`).join("")}
      </div>`;
  }

  _log() {
    const s = this._s;
    const d = s.data;
    const ranges = [[7, "7 Tage"], [30, "30 Tage"], [90, "90 Tage"], [0, "Alles"]];
    const color = (t) => (t === "Auffällig" ? "var(--warning-color,#f59e0b)" : t === "Gelernt" || t === "Messphase" ? "var(--success-color,#22c55e)" : "var(--primary-text-color)");
    const time = (iso) => new Date(iso).toLocaleString("de-DE", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
    return `
      <h2>Protokoll</h2>
      <div class="card">
        <div class="lbl">Exportieren</div>
        <div class="chips">${ranges.map(([v, l]) => `<button class="chip ${s.range === v ? "on" : ""}" data-a="range" data-v="${v}">${l}</button>`).join("")}</div>
        <button class="btn pri wide" data-a="export" data-v="einstellungen">Einstellungen als CSV</button>
        <button class="btn wide" data-a="export" data-v="messwerte">Messwerte als CSV (alle 10 min)</button>
        <div class="sub">Trennzeichen „;“, öffnet direkt in Excel.</div>
      </div>
      <div class="card">
        <div class="lbl">Notiz</div>
        <textarea data-a="note" rows="2" placeholder="z. B. Fenster Schlafzimmer offen">${esc(s.note)}</textarea>
        <button class="btn wide" data-a="note-save">Notiz speichern</button>
      </div>
      <div class="list">
        ${d.log.map((e) => `<div class="entry"><div class="sub">${time(e.t)} · ${esc(e.typ)}${e.raum ? " · " + esc(e.raum) : ""}</div>
          <div style="color:${color(e.typ)}">${esc(e.text)}</div></div>`).join("")}
      </div>`;
  }

  _settingRow(key, label, value) {
    const s = this._s;
    if (s.editSet === key) {
      const shown = key === "travel_deg" ? `${fmtU(s.editVal)} = ${num(s.editVal, 1)}°` : key === "tolerance" ? `${num(s.editVal)} K` : `${num(s.editVal, 0)} h`;
      return `<div class="card"><div class="lbl">${label}</div>
        <div class="editor"><button class="sq" data-a="set-step" data-v="-1">−</button>
        <div class="ev"><div class="big">${shown}</div></div>
        <button class="sq" data-a="set-step" data-v="1">+</button></div>
        <div class="acts"><button class="btn pri" data-a="set-save">Speichern</button><button class="btn" data-a="cancel">Abbrechen</button></div></div>`;
    }
    return `<button class="row card" data-a="set-edit" data-v="${key}"><div class="grow"><div class="lbl">${label}</div><div class="big">${value}</div></div><div class="chev">›</div></button>`;
  }

  _curve() {
    const k = this._s.data.kennlinie;
    const max = this._s.data.settings.travel_deg;
    const W = 320, H = 130, L = 30, B = 110;
    const pts = k.curve.map(([deg, f]) => `${(L + (deg / max) * (W - L - 10)).toFixed(1)},${(B - f * 100).toFixed(1)}`).join(" ");
    return `<svg viewBox="0 0 ${W} ${H}" width="100%" height="130" role="img" aria-label="Durchfluss über Ventilstellung">
      <line x1="${L}" y1="${B}" x2="${W - 10}" y2="${B}" stroke="var(--divider-color)"/>
      <line x1="${L}" y1="10" x2="${L}" y2="${B}" stroke="var(--divider-color)"/>
      <polyline points="${pts}" fill="none" stroke="var(--primary-color)" stroke-width="2.5" ${k.fitted ? "" : 'stroke-dasharray="6 5"'}/>
      <text x="${L}" y="125" font-size="10" fill="var(--secondary-text-color)">0°</text>
      <text x="${L + (360 / max) * (W - L - 10) - 8}" y="125" font-size="10" fill="var(--secondary-text-color)">1 U</text>
      <text x="${W - 70}" y="125" font-size="10" fill="var(--secondary-text-color)">${fmtU(max)}</text>
      <text x="0" y="16" font-size="10" fill="var(--secondary-text-color)">100%</text>
    </svg>`;
  }

  _settings() {
    const s = this._s;
    const d = s.data;
    const k = d.kennlinie;
    const roomName = (slug) => d.rooms.find((r) => r.slug === slug).name;
    return `
      <h2>Einstellungen</h2>
      ${this._settingRow("travel_deg", "Stellweg (offen bis ganz zu)", `${fmtU(d.settings.travel_deg)} = ${num(d.settings.travel_deg, 0)}°`)}
      ${this._settingRow("tolerance", "Toleranz Raumtemperatur", `± ${num(d.settings.tolerance)} K`)}
      ${this._settingRow("phase_hours", "Dauer einer Messphase", `${num(d.settings.phase_hours, 0)} h`)}
      <div class="card">
        <div class="line"><span class="lbl">Ventilkennlinie</span><span class="sub">${k.fitted ? "gelernt" : "Startannahme"}</span></div>
        ${this._curve()}
        <div class="sub">${k.points} Messpunkte${k.fitted ? `, Abweichung ${num(k.rms, 2)}` : ` (ab ${k.min_points} Punkten wird gelernt)`}. Exponent ${num(k.k_exp, 2)}, kein Durchfluss ab ${esc(k.k_range_txt)}.</div>
        <div class="sub">Ein Punkt entsteht ca. 40 min nach jeder Ventiländerung im Heizbetrieb aus der Spreizung vorher und nachher. Neu berechnet wird bei jedem ${k.fit_every}. Punkt.</div>
      </div>
      <div class="card">
        <div class="lbl">Raumfaktoren (gelernt)</div>
        ${d.rooms.map((r) => `<div class="line sub"><span>${esc(r.name)}</span><span>${num(r.factor, 2)}</span></div>`).join("")}
      </div>
      <div class="card">
        <div class="lbl">Grundwerte aus dem Abgleich</div>
        ${d.valves.map((v) => `<div class="line sub"><span>V${v.id} ${esc(roomName(v.room))}</span><span>${v.q === null ? "kein Wert" : num(v.q, 2) + " l/min"}</span></div>`).join("")}
      </div>
      <button class="btn wide ${s.confirmReset ? "warn" : ""}" data-a="reset">${s.confirmReset ? "Wirklich zurücksetzen? Nochmal tippen" : "Gelerntes zurücksetzen"}</button>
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
      <h1>Heizungsabgleich</h1>${toggle}</header>`;
    let body = "";
    if (!d) {
      body = `<div class="pad">${s.error ? `<div class="err">${esc(s.error)}</div>` : "Lädt …"}</div>`;
    } else if (desk) {
      if (!s.room) s.room = (this._roomsSorted().find((r) => r.status === "adjust") || this._roomsSorted()[0]).slug;
      const tabs = [["rooms", "Räume"], ["valves", "Ventile"], ["log", "Protokoll"], ["settings", "Einstellungen"]];
      const tabBar = `<nav class="tabs">${tabs.map(([v, l]) => `<button class="${s.tab === v ? "on" : ""}" data-a="tab" data-v="${v}">${l}</button>`).join("")}</nav>`;
      let content;
      if (s.tab === "rooms") {
        content = `<div class="cols"><div class="col list">${this._roomList()}</div><div class="col detail">${this._room()}</div></div>`;
      } else {
        content = `<div class="narrowcol">${s.tab === "valves" ? this._valves() : s.tab === "log" ? this._log() : this._settings()}</div>`;
      }
      body = `${tabBar}<div class="pad">${s.error ? `<div class="err">${esc(s.error)}</div>` : ""}${content}</div>`;
    } else {
      const v = s.view;
      const content = v === "room" ? this._room() : v === "valves" ? this._valves() : v === "log" ? this._log() : v === "settings" ? this._settings() : this._home();
      const nav = [["home", "Übersicht"], ["valves", "Ventile"], ["log", "Protokoll"], ["settings", "Einstellungen"]];
      body = `<div class="pad mob">${s.error ? `<div class="err">${esc(s.error)}</div>` : ""}${content}</div>
        <nav class="bottom">${nav.map(([k, l]) => `<button class="${v === k || (v === "room" && k === "home") ? "on" : ""}" data-a="view" data-v="${k}">${l}</button>`).join("")}</nav>`;
    }
    const scrollY = root.querySelector(".scroll")?.scrollTop || 0;
    const focusNote = root.activeElement && root.activeElement.dataset && root.activeElement.dataset.a === "note";
    root.innerHTML = `<style>${CSS}</style><div class="wrap">${header}<div class="scroll">${body}</div></div>`;
    const sc = root.querySelector(".scroll");
    if (sc) sc.scrollTop = scrollY;
    const mb = root.querySelector("ha-menu-button");
    if (mb) { mb.hass = this._hass; mb.narrow = this._narrow; }
    if (focusNote) { const t = root.querySelector("textarea"); if (t) { t.focus(); t.selectionStart = t.selectionEnd = t.value.length; } }
  }
}

const CSS = `
:host{display:block;height:100%;background:var(--primary-background-color);color:var(--primary-text-color);font-family:var(--paper-font-body1_-_font-family, Roboto, system-ui, sans-serif)}
.wrap{display:flex;flex-direction:column;height:100%}
header{display:flex;align-items:center;gap:12px;padding:8px 16px;min-height:56px;box-sizing:border-box;background:var(--app-header-background-color, var(--primary-color));color:var(--app-header-text-color, #fff)}
header h1{flex:1;font-size:20px;font-weight:500;margin:0}
.seg{display:flex;background:rgba(0,0,0,.18);border-radius:10px;padding:3px;gap:2px}
.seg button{border:0;background:transparent;color:inherit;font:inherit;font-size:13px;padding:6px 10px;border-radius:8px;cursor:pointer;min-height:32px}
.seg button.on{background:rgba(255,255,255,.25);font-weight:600}
.scroll{flex:1;overflow:auto}
.pad{padding:16px;max-width:1280px;margin:0 auto;box-sizing:border-box}
.pad.mob{padding-bottom:90px;max-width:560px}
h2{font-size:24px;margin:4px 0 4px}
button{font:inherit;color:inherit}
.row{display:flex;align-items:center;gap:12px;width:100%;text-align:left;background:transparent;border:0;border-bottom:1px solid var(--divider-color);padding:12px 4px;min-height:48px;cursor:pointer}
.row.sel{background:var(--secondary-background-color);border-radius:12px}
.grow{flex:1;min-width:0}
.right{text-align:right}
.t{font-size:16px;font-weight:500}
.sub{font-size:13px;color:var(--secondary-text-color)}
.big{font-size:20px;font-weight:700}
.muted{color:var(--secondary-text-color);font-size:14px}
.lbl{font-size:15px;font-weight:600;margin:6px 0}
.card{background:var(--card-background-color);border-radius:14px;padding:12px 14px;margin:12px 0;box-shadow:var(--ha-card-box-shadow,none);border:1px solid var(--divider-color);box-sizing:border-box;width:100%}
button.card{cursor:pointer;text-align:left}
.line{display:flex;justify-content:space-between;align-items:baseline;gap:8px;padding:2px 0}
.hint{display:flex;align-items:center;gap:12px;width:100%;text-align:left;border:0;border-radius:14px;padding:14px 16px;margin:12px 0;background:color-mix(in srgb, var(--warning-color,#f59e0b) 18%, var(--card-background-color));cursor:pointer}
.chev{font-size:24px;color:var(--secondary-text-color)}
.stepper,.editor{display:flex;align-items:center;justify-content:space-between;gap:8px;margin:6px 0}
.soll{font-size:36px;font-weight:700}
.ev{text-align:center}
.sq{width:52px;height:52px;border-radius:12px;border:0;background:var(--secondary-background-color);font-size:26px;cursor:pointer}
.acts{display:flex;gap:8px;margin-top:8px;flex-wrap:wrap}
.btn{border:1px solid var(--divider-color);background:var(--secondary-background-color);border-radius:12px;padding:10px 14px;min-height:44px;cursor:pointer;font-size:15px}
.btn.pri{background:var(--primary-color);color:var(--text-primary-color,#fff);border-color:transparent;font-weight:600}
.btn.warn{background:var(--error-color,#ef4444);color:#fff}
.btn.wide{width:100%;margin:8px 0}
.back{border:0;background:transparent;color:var(--secondary-text-color);font-size:15px;padding:8px 0;min-height:44px;cursor:pointer}
.foot{font-size:12px;color:var(--secondary-text-color);margin:16px 0;line-height:1.5}
.chips{display:flex;gap:6px;margin:6px 0}
.chip{flex:1;border:1px solid var(--divider-color);background:transparent;border-radius:10px;min-height:36px;cursor:pointer;font-size:13px}
.chip.on{background:var(--primary-color);color:var(--text-primary-color,#fff);border-color:transparent}
textarea{width:100%;box-sizing:border-box;border-radius:10px;border:1px solid var(--divider-color);background:var(--primary-background-color);color:inherit;font:inherit;padding:8px}
.entry{padding:10px 0;border-bottom:1px solid var(--divider-color);font-size:14px}
.err{background:var(--error-color,#ef4444);color:#fff;border-radius:10px;padding:10px 12px;margin-bottom:12px}
.chk{display:flex;gap:8px;align-items:center;padding:8px 0 12px;font-size:14px}
.chk input{width:20px;height:20px}
.vrow{border-bottom:1px solid var(--divider-color)}
.vrow .row{border-bottom:0}
nav.bottom{position:fixed;left:0;right:0;bottom:0;display:flex;background:var(--card-background-color);border-top:1px solid var(--divider-color);padding-bottom:env(safe-area-inset-bottom)}
nav.bottom button{flex:1;border:0;background:transparent;min-height:56px;font-size:13px;color:var(--secondary-text-color);cursor:pointer}
nav.bottom button.on{color:var(--primary-color);font-weight:600}
nav.tabs{display:flex;gap:4px;padding:8px 16px 0;max-width:1280px;margin:0 auto;box-sizing:border-box}
nav.tabs button{border:0;background:transparent;padding:10px 14px;border-bottom:3px solid transparent;cursor:pointer;font-size:15px;color:var(--secondary-text-color)}
nav.tabs button.on{border-bottom-color:var(--primary-color);color:var(--primary-text-color);font-weight:600}
.cols{display:grid;grid-template-columns:380px 1fr;gap:24px;align-items:start}
.col.detail{background:var(--card-background-color);border:1px solid var(--divider-color);border-radius:18px;padding:8px 20px}
.narrowcol{max-width:720px}
`;

if (!customElements.get("fbh-balance-panel")) customElements.define("fbh-balance-panel", FbhBalancePanel);
