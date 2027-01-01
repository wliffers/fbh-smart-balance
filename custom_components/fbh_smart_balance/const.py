"""Constants and house-specific defaults for FBH Smart Balance (Südwall 84)."""
from __future__ import annotations

DOMAIN = "fbh_smart_balance"
VERSION = "0.7.2"

CONF_VL = "vl_entity"
CONF_OUTDOOR = "outdoor_entity"
CONF_HEATING = "heating_entity"

DEFAULT_VL = "sensor.wh_warmepumpe_evoblock_vorlauftemperatur_prazise_summenvorlauf_b7"
DEFAULT_OUTDOOR = "sensor.wh_system_evoblock_aussentemperatur"
DEFAULT_HEATING = "sensor.wh_warmepumpe_evoblock_betrieb"

PANEL_URL_PATH = "fbh-balance"
PANEL_ELEMENT = "fbh-balance-panel"
PANEL_TITLE = "FBH Balance"
PANEL_ICON = "mdi:heating-coil"

SAMPLE_MINUTES = 5          # Messintervall
DATA_LOG_MINUTES = 5        # Messzeile im Protokoll
LOG_KEEP = 400              # Einträge im Speicher für die Anzeige (CSV behält alles)
FILE_DIR = "fbh_smart_balance"
FILE_LOG = "protokoll.csv"  # eine Datei: Ereignisse und Messwerte

STEP_DEG = 22.5             # Schrittweite der Empfehlungen
FINE_DEG = 11.25            # halbe Raste: feinste Stellung, die eingetragen werden kann
BAND_START = 292.5          # bis hierhin sind alle Ventile praktisch offen (gemessen 06./07.12.2026)
DEFAULT_CLOSE = 360.0       # Annahme Schließpunkt, bis er je Ventil gemessen ist
OPEN_MAX = 292.5            # bis hierhin gilt ein Ventil als offen (Vergleichswert für die Spreizung)
AMB_DEFAULT = 20.0          # Rücklauf eines geschlossenen Kreises (Temperatur am Verteiler)

AIR_DROP_K = 0.5            # so schnell fällt ein Raum nur beim Lüften ...
AIR_WINDOW_MIN = 20         # ... innerhalb dieser Zeit
AIR_RECOVER_K = 0.2         # bis auf diesen Abstand zum Wert vor dem Lüften zurück = vorbei
AIR_MAX_HOURS = 6.0         # bis 0.6.5: so lange galt Lüften höchstens (ab 0.6.6: AIR_MAX_MIN)
WINDOW_DEBOUNCE_MIN = 2      # Fensterkontakt: so lange offen = Lüften
PROBE_IDLE_H = 3            # Tastschritt: so lange muss ein Raum unverändert stehen
PROBE_STEP_MIN = 90         # ... so lange bleibt jede der zwei Stufen
PROBE_EVERY_H = 12          # ... frühestens so oft je Raum oder Zone
PROBE_PARALLEL = 4          # ... so viele Räume gleichzeitig
PROBE_STEP_PCT = 5          # ... um so viele Prozentpunkte
PROBE_MAX_DEV_K = 0.3       # ... nur wenn der Raum so nah am Soll ist (0.6.5: enger, kein Tasten bei Abweichung)
PROBE_ABORT_K = 0.5         # ... Abbruch, wenn er sich so weit entfernt (0.6.5: früher abbrechen)
PASSIVE_LEVELS = 3          # so viele Stufen braucht die Kennlinie aus dem Betrieb
FAST_DEV_K = 0.5            # so weit daneben und nicht auf dem Weg zum Soll: schneller und größer nachstellen
FAST_STEP_MIN = 60          # ... nächster Schritt in dieselbe Richtung schon nach so vielen Minuten
FAST_STEP_FACTOR = 1.5      # ... Schrittweite mal so viel
AIR_SHORT_K = 0.3           # Stoßlüften: so wenig gefallen = nach dem Schließen gleich wieder regeln
# ab 0.6.6: nichts darf hängen bleiben, Unterschwingen vermeiden
AIR_MAX_MIN = 45            # Lüften ohne offenen Fensterkontakt: spätestens dann regelt die Automatik wieder
CATCH_PEAK_K = 0.5          # Abfang: so weit muss der Raum über Soll gewesen sein (echtes Hoch, kein Pendeln)
COLD_STEP_MIN = 45          # zu kalt: nächster Öffnungsschritt schon nach so vielen Minuten
STEADY_MAX_AGE_H = 48       # so lange gilt die Stellung, mit der der Raum zuletzt ruhig am Soll stand
STEADY_TREND_K = 0.1        # ... ruhig heißt: Trend kleiner als das (K/h)
STEADY_HOLD_MIN = 120       # ... und seit so vielen Minuten kein Schritt (ein Wert im Vorbeigehen zählt nicht)
CATCH_OWN_MIN = 360         # Hoch so kurz nach einem Öffnungsschritt = von der Heizung selbst, kein Abfang
BASE_SKIP_HOT_H = 18        # Grundstellung lernt nicht aus einem Hoch über Soll (Sonne, Gäste), solange es kürzer ist als das
STUCK_HOURS = 4             # Wächter: so lange außerhalb der Toleranz ohne Schritt = nächster Schritt wird erzwungen
MISMATCH_MIN = 30           # Aktor meldet so lange etwas anderes als gesendet: gemeldeten Wert übernehmen
NO_HEAT_HOURS = 3           # so lange kein Heizbetrieb gemeldet: Automatik stellt trotzdem (Fühler der Wärmepumpe weg?)
NAG_HOURS = 6               # derselbe Hinweis höchstens so oft
PROBE_MAX_H = 6             # ein Tastschritt, der länger läuft, wird beendet
ZONE_TRIM_PER_K = 0.4       # Zone: je Kelvin wärmer als der Zonenschnitt bekommt ein Raum so viel weniger Anteil
ZONE_TRIM_MIN = 0.6
ZONE_TRIM_MAX = 1.4
BASE_DAY_MAX_FAR = 0.20     # Grundstellung: so viel je Tag, wenn die Automatik dauerhaft weit daneben korrigiert
BASE_FAR = 0.20
SAFETY_MIN_TOTAL = 30       # mit hydraulischer Weiche hat die Wärmepumpe ihren eigenen Durchfluss
WEATHER_ENTITY = "weather.forecast_home"
FORECAST_HOURS = (3, 6, 12, 24)
PV_FORECAST = [("pv_prognose_heute", "sensor.solcast_pv_forecast_prognose_heute"),
               ("pv_prognose_morgen", "sensor.solcast_pv_forecast_prognose_morgen")]
ACT_BAND_K = 0.3            # messen/loggen ab 0,1 K, aber erst ab hier wirklich stellen (ruhigere Regelung)
WARM_EXTRA_K = 0.2          # 0.6.9: über Soll erst ab Toleranz + diesem Wert drosseln (Boden nicht auskühlen);
#                             unter Soll bleibt es bei der engen Toleranz. Auskühlen ist schlimmer als Überwärmen.
# 0.6.10: nicht wegen eines winzigen hochgerechneten Trends drosseln, und mildes Überschwingen flach lassen
SHALLOW_THROTTLE_K = 0.25   # mildes Überschwingen: höchstens so weit unter die Grundstellung drosseln (Boden geladen)
SHALLOW_DEV_K = 0.7         # mild = bis Toleranz + Warmband + so viel über Soll; darüber (Fremdwärme) voll drosseln
# 0.6.11: je Schritt ein Ventil höchstens so weit zu (Prozentpunkte). Ein Sprung 60 → 17 % nahm der Zone und der
# Wärmepumpe für Stunden die Leistung (18./19.12.). Öffnen bleibt unbegrenzt: Auskühlen ist schlimmer.
MAX_DOWN_PCT = 10.0
# 0.6.12: nach einem Drosselschritt so lange nicht weiter zu. Das Raummodell durfte alle 30 min drosseln und umging damit
# die Schrittgrenze (23.12.: 50 → 22 % in einer Stunde, nachts 21,6 °C). Öffnen wartet nie darauf.
THROTTLE_GAP_MIN = 120
CATCH_DEV_K = 0.1           # Abfang erst, wenn der Raum höchstens so weit über Soll liegt (nicht schon bei +0,3 oder +1 K)
# 0.6.12: "voll offen" ist nur eine Aussage der Kennlinie. Bleibt der Raum dabei zu kalt, wird weiter geöffnet und gemessen.
OVER_AFTER_MIN = 120        # so lange zu kalt bei laut Kennlinie voll offenen Ventilen, dann beginnt der Versuch
OVER_STEP_PCT = 10.0        # ... je Schritt so viele Prozentpunkte
OVER_STEP_MIN = 120         # ... und so lange Abstand (der Estrich braucht Zeit)
OVER_JUDGE_H = 6            # ... so lange nach dem letzten Schritt wird spätestens entschieden
OVER_RISE_K = 0.2           # ... so viel wärmer = mehr Öffnung hilft, die Kennlinie war zu kurz
OVER_PV_KW = 0.3            # ... mit so viel PV scheint die Sonne: dann beweist ein wärmerer Raum nichts
OVER_SUN_H = 4              # ... und so lange danach auch nicht
OVER_BLOCK_H = 24           # ohne Wirkung: so lange kein neuer Versuch
OVER_KEEP_DAYS = 14         # so lange gilt das gelernte "voll erst ab" als Untergrenze für neue Kennlinien
# 0.7.2: Am 29.12. hielt der Versuch den verspäteten Anstieg nach dem vorigen Öffnen für seine Wirkung (ELW bis 90 %).
OVER_SETTLE_MIN = 360       # Versuch erst, wenn der letzte Schritt so lange her ist (ohne gelernte Antwortzeit)
OVER_SETTLE_LOW = 240       # ... mit gelernter Antwortzeit: diese, aber nie kürzer als das
OVER_SETTLE_HIGH = 720      # ... und nie länger
OVER_FLAT_K = 0.05          # ... und nur, wenn der Raum nicht schon so schnell steigt (K/h)
OVER_PROOF_MIN = 60         # "mehr Öffnung hilft" frühestens so lange nach dem Schritt (ein Sprung am Fühler zählt nicht)
# 0.7.2: Drosseln nach dem Tagestief. Ein Hoch, das am kühlsten Punkt der letzten 24 h wieder weg war, ist Tagesgang
# (Sonne, Kochen, Bewohner). Dagegen zu drosseln wirkt erst Stunden später, wenn der Raum die Wärme braucht.
# Die Ventile halten deshalb ihre mittlere Öffnung des letzten Tages, verschoben um das Tagestief. Das gilt, solange
# ein Raum noch keine berechnete Haltestellung hat (siehe unten); WARM_SHARE_PROVEN, WARM_GAIN_MIN und WARM_REFILL_U
# gelten nur dort.
WARM_LOW_H = 24             # Tagestief über so viele Stunden
WARM_LOW_MIN_H = 12         # ... mit mindestens so vielen Stundenwerten (sonst gilt die Regel noch nicht)
WARM_FREE_K = 0.7           # so viel Hoch über Soll bleibt ohne Drosseln, darüber wird der Rest sofort gedrosselt
WARM_SHARE = 0.5            # so viel des Überschusses wird über die Ventile weggenommen (Rest über die Grundstellung)
WARM_SHARE_PROVEN = 0.7     # ... mit bewährter Raumantwort
WARM_GAIN_DEFAULT = 4.0     # K je 1,0 Öffnung, solange die Raumantwort nicht bewährt ist
WARM_GAIN_MIN = 2.5
WARM_GAIN_MAX = 8.0
WARM_PUSH_MAX_K = 0.5       # lag der Raum am kühlsten Punkt unter Soll: höchstens so viel davon wird ausgeglichen
WARM_REFILL_U = 0.03        # so weit unter der Drosselgrenze wird wieder geöffnet (der Boden lädt nach)
WARM_REFILL_GAP_MIN = 60    # ... frühestens so lange nach dem letzten Schritt
# 0.7.2: Haltestellung. Aus den Tagen berechnet (learn.halt_*), Ziel in beide Richtungen. Mit ihr gelten WARM_FREE_K,
# WARM_SHARE und WARM_PUSH_MAX_K für das, was die letzten 24 h an ihr korrigieren (learn.halt_want).
HALT_RETURN_O = 0.03        # stehen die Ventile so viel Öffnung darüber und der Raum ist wieder am Soll, gehen sie zurück
HALT_REFILL_O = 0.01        # stehen sie so viel darunter, öffnen sie wieder. Bewusst enger als nach oben: mit 0,02
                            # blieb der Raum in der Nachrechnung auf Dauer 0,1 K unter Soll stehen
HALT_RETURN_DEV_K = 0.05    # "am Soll" heißt: höchstens so weit darunter
HALT_RETURN_TREND = 0.05    # ... und der Raum fällt nicht schneller als das (K/h)
HALT_STEP_OVER_U = 0.08     # stehen sie darunter und der Schritt wäre kleiner als MIN_STEP_PCT: höchstens so weit darüber
SHALLOW_MAX_H = 4           # flach drosseln nur so lange nach Beginn eines Sonnen-/Fremdwärme-Hochs; danach voll (Grundstellung zu hoch)
MIN_STEP_PCT = 3.0         # kleiner als das wird ein Ventil nicht verfahren (schont die thermischen Antriebe)
OVERSHOOT_LOOK_H = 3.0     # Trend so weit vorausgedacht, damit die Automatik vor dem Soll bremst
BASE_INTERVAL_FAST_H = 6   # Grundstellung früher nachziehen, wenn die Korrektur dauerhaft am Anschlag hängt
BASE_SAT_FRAC = 0.7        # ... so groß muss der Anteil der Prüfungen am Anschlag sein
FOREIGN_MIN_PCT = 5.0       # fremdbeheizte Räume dürfen bis hierher schließen (kein Dauerdurchfluss)
PASSIVE_SETTLE_MIN = 45     # Lernen im Betrieb: so lange muss ein Stellwert stehen, bevor seine Messwerte zählen
PASSIVE_MIN_N = 6           # ... und so viele ruhige Messungen braucht eine Stufe
PASSIVE_CHECK_H = 6         # ... so oft wird daraus eine Kennlinie gerechnet
DEFROST_DROP_K = 3.0        # Vorlauf so weit unter dem Üblichen = Abtauung, Messwert zählt nicht
EVAL_MEAN_MIN = 60          # "Jetzt bewerten" nimmt das Mittel dieser Zeit
EVAL_HOURS = 6              # eine Messphase wird nach den letzten Stunden bewertet, nicht nach dem 24-h-Mittel
TREND_MIN = 0.03            # K/h: bewegt sich der Raum noch so schnell auf Soll zu, wird die Bewertung verschoben
TREND_WAIT_HOURS = 2        # ... um diese Zeit
TREND_MAX_WAITS = 12        # ... höchstens so oft
STEADY_K = 0.3              # Rücklauf gilt als ruhig, wenn er sich in 30 min um weniger ändert
CURVE_HINT_ROOMS = 2        # so viele Räume mit offenen Ventilen zu kalt = Hinweis auf die Heizkurve
LEARN_STEADY_K = 0.1        # Lernlauf: Spreizung gilt als ruhig, wenn sich ihr Mittel so wenig ändert ...
LEARN_WINDOW_MIN = 15       # ... zwischen zwei aufeinanderfolgenden Fenstern dieser Länge
HIST_KEEP_HOURS = 480       # Stundenwerte für Raummodell und Wärmebilanz (20 Tage; bis 0.6.14: 10)
AUTO_CHECK_MIN = 15         # Automatik prüft so oft
AUTO_HOLD_HOURS = 4         # nach einem Handeingriff pausiert die Automatik so lange
RESEND_MIN = 15             # Stellwerte so oft neu senden (für den Notbetrieb im Aktor)
BASE_INTERVAL_H = 24        # Grundstellung höchstens so oft anpassen
BASE_MIN_CHECKS = 48        # ... und nur mit so vielen Prüfungen im Heizbetrieb seitdem (48 × 15 min = 12 h)
BASE_DAY_MAX = 0.10         # ... um höchstens so viel Wirkung je Anpassung
TREND_SAME_DIR_MIN = 180    # Trend-Modus: noch ein Schritt in dieselbe Richtung frühestens nach so vielen Minuten
TREND_OTHER_DIR_MIN = 120   # ... ein Schritt zurück frühestens nach so vielen
TREND_TURN_K = 0.03         # K/h: bewegt sich der Raum schon so schnell Richtung Soll, kein weiterer Schritt
CURVE_CHECK_H = 24          # Kennlinien aus der Raumreaktion so oft prüfen
EVAL_DAY_HOURS = 24         # Heizkurve: Mittel über so viele Stunden
EVAL_DAY_MIN_HOURS = 12     # ... davon mindestens so viele mit Heizbetrieb je Raum
EVAL_SOLL_SETTLE_H = 6      # 0.6.13: so viele Stunden nach einer geänderten Wunschtemperatur zählen nicht mit
EVAL_RECENT_H = 6           # 0.7.0: so viele letzte Heizstunden entscheiden, ob gerade ein Raum offen zu kalt ist
EVAL_RECENT_COLD = 4        # ... in so vielen davon muss er unter dem Regelband gelegen haben
EVAL_SOLL_JUMP_K = 0.2      # ... ab dieser Änderung des Stundenmittels
WINDOW_UNKNOWN_MIN = 10     # Fensterkontakt so lange ohne Zustand: Hinweis im Protokoll (nicht bei jedem Neustart)
DEFAULT_PV = "sensor.gesamt_pv_erzeugniss"

DEFAULT_SETTINGS: dict = {
    "travel_deg": 630.0,        # Stellweg: Stift berührt (offen) bis Anschlag = 1 U + 270°
    "q_open": 2.3,              # l/min eines ganz offenen Ventils (nur für die Startstellung)
    "tolerance": 0.3,           # K
    "phase_hours": 24.0,        # Mindestdauer einer Messphase
    "phase_heating_hours": 12.0,  # davon Stunden mit Heizbetrieb
    "excluded": [8, 12],        # nur für Handventile; mit Stellantrieben (ab 0.6.0) wird jeder Kreis geregelt
    "foreign": [],              # Räume mit Fremdwärme (Durchleitungen, Geräte)
    "keep_flow": True,          # Kreise nie ganz schließen: letzter Schritt bleibt eine halbe Raste vor zu
    "pv_entity": "",            # optional: PV-Leistung oder Einstrahlung für das Protokoll
    "knx": {},                  # Ventil -> Regler in Home Assistant (number.…), der den Stellantrieb in % stellt
    "min_pct": {},              # Ventil -> eigener Mindest-Stellwert, sonst aus dem Abgleich
    "learn_steps": [100, 70, 50, 30],  # Lernlauf: Stellwerte in dieser Reihenfolge
    "learn_min": 60,            # Minuten Heizbetrieb je Stufe mindestens
    "learn_max": 120,           # ... und höchstens, wenn der Rücklauf nicht zur Ruhe kommt
    "auto_learn": True,         # jedes Ventil ohne gelernte Kennlinie bekommt von selbst einen Lernlauf
    "windows": {},              # Raum -> Fensterkontakte (binary_sensor.…), leer = Vorgabe aus WINDOWS
    "leitraum": "",             # Raum oder Zone, deren Grundstellung immer ganz offen bleibt ("" = keiner)
    "safety": {                 # gilt für Automatik, Lernlauf und Stellwerte aus der App
        "min_total": 50.0,      # geschätzter Gesamtdurchfluss nie unter so viel % der Auslegung (eigene Grenze)
        "flow_entity": "",      # optional: Volumenstrom der Wärmepumpe in Home Assistant
        "flow_min": None,       # ... und die Grenze dafür (Einheit wie der Sensor, Herstellerwert)
    },
}

# Gemessene Schließpunkte (Test 06.12.2026). Weitere lernt die App selbst.
CLOSE_SEED: dict[int, float] = {6: 315.0}

# Spreizung je Kreis bei offenem Ventil, als Abstand zum Mittel aller offenen Kreise (K).
# Startwerte aus der Nacht 05./06.12.2026, werden laufend nachgeführt.
SPREAD_OFFSET_SEED: dict[int, float] = {
    1: 0.0, 2: -0.2, 3: -0.7, 4: -0.1, 5: -1.1, 6: 0.2, 7: 0.4, 8: 0.1,
    9: -0.1, 10: 0.0, 11: -1.8, 12: 2.3, 13: 2.8, 14: 0.8, 15: 0.3, 16: 0.2,
}

# Ventile V1–V16 von links nach rechts. Rücklauffühler S01–S16 sitzen am gleichen Ventil.
# q = Durchfluss laut hydraulischem Abgleich v2 (l/min), None = kein Wert.
VALVES: dict[int, dict] = {
    1: {"schild": "1 Essen", "room": "diele_wohnzimmer", "q": 0.43, "rl": "sensor.esphome_fbh_rl_s01_diele_wohnzimmer"},
    2: {"schild": "2 Wohnen I", "room": "wohnzimmer_elw", "q": 0.66, "rl": "sensor.esphome_fbh_rl_s02_wohnzimmer_elw"},
    3: {"schild": "2 Wohnen I", "room": "wohnzimmer_elw", "q": 0.64, "rl": "sensor.esphome_fbh_rl_s03_wohnzimmer_elw"},
    4: {"schild": "4 Wohnen III", "room": "wohnzimmer_elw", "q": 2.68, "rl": "sensor.esphome_fbh_rl_s04_wohnzimmer_elw"},
    5: {"schild": "12 Bad", "room": "bad_elw", "q": 1.32, "rl": "sensor.esphome_fbh_rl_s05_bad_elw"},
    6: {"schild": "10 Kind", "room": "buero_fia", "q": 1.55, "rl": "sensor.esphome_fbh_rl_s06_buro_fia"},
    7: {"schild": "11 Kind", "room": "thea", "q": 1.55, "rl": "sensor.esphome_fbh_rl_s07_thea"},
    8: {"schild": "9 Diele", "room": "diele_wohnzimmer", "q": 0.08, "rl": "sensor.esphome_fbh_rl_s08_diele_wohnzimmer"},
    9: {"schild": "7 Eltern II", "room": "schlafzimmer", "q": 0.78, "rl": "sensor.esphome_fbh_rl_s09_schlafzimmer"},
    10: {"schild": "6 Eltern I", "room": "schlafzimmer", "q": 0.78, "rl": "sensor.esphome_fbh_rl_s10_schlafzimmer"},
    11: {"schild": "8 Bad", "room": "badezimmer", "q": 2.22, "rl": "sensor.esphome_fbh_rl_s11_badezimmer"},
    12: {"schild": "13 Wohnen I", "room": "wohnzimmer", "q": 2.27, "rl": "sensor.esphome_fbh_rl_s12_wohnzimmer"},
    13: {"schild": "5 Küche", "room": "kueche", "q": 2.44, "rl": "sensor.esphome_fbh_rl_s13_kuche"},
    14: {"schild": "14 Wohnen II", "room": "wohnzimmer", "q": 1.70, "rl": "sensor.esphome_fbh_rl_s14_wohnzimmer"},
    15: {"schild": "9 Diele", "room": "diele_og", "q": None, "rl": "sensor.esphome_fbh_rl_s15_diele_og"},
    16: {"schild": "1 Essen", "room": "wohnzimmer", "q": 0.43, "rl": "sensor.esphome_fbh_rl_s16_wohnzimmer"},
}

# Regler in Home Assistant je Stellantrieb (KNX number, Prozent). Fest hinterlegt, nichts einzustellen.
KNX_NAMES: dict[int, str] = {
    1: "v1_diele_wz", 2: "v2_wz_elw", 3: "v3_wz_elw", 4: "v4_wz_elw", 5: "v5_bad_elw", 6: "v6_buro_fia",
    7: "v7_thea", 8: "v8_diele_wz", 9: "v9_schlafen", 10: "v10_schlafen", 11: "v11_bad", 12: "v12_wohnzimmer",
    13: "v13_kuche", 14: "v14_wohnzimmer", 15: "v15_diele_og", 16: "v16_wohnzimmer",
}
KNX_DEFAULT: dict[int, str] = {v: f"number.{n}_stellgrosse" for v, n in KNX_NAMES.items()}

# Fensterkontakte: offen = Lüften, die Werte des Raums zählen nicht. Beide ELW-Kontakte wirken auf beide ELW-Räume
# (offener Grundriss). Der Kontakt im Schlafbereich der ELW zählt bewusst nicht.
_ELW_WINDOWS = [
    "binary_sensor.hmip_shutter_contact_tur",
    "binary_sensor.hmip_fenster_und_turkontakt_dachfenster_elw_tur",
]
WINDOWS: dict[str, list[str]] = {"wohnzimmer_elw": list(_ELW_WINDOWS), "bad_elw": list(_ELW_WINDOWS)}

ROOMS: list[dict] = [
    {"slug": "wohnzimmer", "name": "Wohnzimmer", "valves": [12, 14, 16],
     "temp": "sensor.hmip_wandthermostat_wohnzimmer_temperature"},
    {"slug": "diele_wohnzimmer", "name": "Diele Wohnzimmer", "valves": [1, 8],
     "temp": "sensor.hmip_temperatur_und_luftfeuchtigkeitssensor_diele_wozi_temperature"},
    {"slug": "kueche", "name": "Küche", "valves": [13],
     "temp": "sensor.hmip_wandthermostat_kuche_temperature"},
    {"slug": "schlafzimmer", "name": "Schlafzimmer", "valves": [9, 10],
     "temp": "sensor.hmip_temperatur_und_luftfeuchtigkeitssensor_schlafzimmer_temperature"},
    {"slug": "badezimmer", "name": "Badezimmer", "valves": [11],
     "temp": "sensor.hmip_wandthermostat_badezimmer_temperature"},
    {"slug": "buero_fia", "name": "Büro Fia", "valves": [6],
     "temp": "sensor.hmip_wandthermostat_buro_fia_temperature"},
    {"slug": "thea", "name": "Thea", "valves": [7],
     "temp": "sensor.hmip_wandthermostat_katzenwohnzimmer_temperature"},
    {"slug": "diele_og", "name": "Diele OG", "valves": [15],
     "temp": "sensor.hmip_temperatur_und_luftfeuchtigkeitssensor_diele_temperature"},
    {"slug": "wohnzimmer_elw", "name": "Wohnzimmer ELW", "valves": [2, 3, 4],
     "temp": "sensor.hmip_wandthermostat_wohnzimmer_elw_temperature"},
    {"slug": "bad_elw", "name": "Bad ELW", "valves": [5],
     "temp": "sensor.hmip_wall_mounted_thermostat_basic_humidity_temperature"},
]

ROOM_BY_SLUG = {r["slug"]: r for r in ROOMS}

# Reserve je Raum aus Heizlast (01.10.2026) und Abgleich v2: Normleistung der Fußbodenheizung 50/40 °C geteilt
# durch die Raumheizlast (Spalte Qhk/Qr). Räume aus mehreren Heizlast-Räumen nach Heizlast gewichtet.
ROOM_DESIGN: dict[str, dict] = {
    "wohnzimmer": {"reserve": 1.41, "last": 2760, "quelle": "Wohnzimmer EG 1,3 und halbes Essen 2,1"},
    "diele_wohnzimmer": {"reserve": 6.15, "last": 452, "quelle": "Diele EG 33,7 und halbes Essen 2,1"},
    "kueche": {"reserve": 1.1, "last": 751, "quelle": "Küche EG"},
    "schlafzimmer": {"reserve": 1.7, "last": 1112, "quelle": "Eltern OG"},
    "badezimmer": {"reserve": 1.1, "last": 679, "quelle": "Bad OG, Auslegung 24 °C"},
    "buero_fia": {"reserve": 1.4, "last": 1009, "quelle": "Kind rechts"},
    "thea": {"reserve": 2.0, "last": 804, "quelle": "Kind links"},
    "diele_og": {"reserve": None, "last": -111, "quelle": "Diele OG: Heizlast negativ, wird von den Nachbarräumen mitgeheizt"},
    "wohnzimmer_elw": {"reserve": 2.13, "last": 2011, "quelle": "Wohnraum/Küche DG 2,9 und Schlafen DG 1,0"},
    "bad_elw": {"reserve": 1.1, "last": 810, "quelle": "Bad DG, Auslegung 24 °C",
                "note": "zusätzlich ein Heizkörper mit Thermostatventil: zwei Wärmequellen"},
}

# Räume ohne Wand dazwischen: werden als eine Einheit bewertet und geregelt
ZONES: dict[str, dict] = {
    "eg_offen": {"name": "Wohnzimmer", "rooms": ["wohnzimmer", "diele_wohnzimmer"],
                 "reserve": 2.08, "text": "Wohnzimmer, Diele und Essen sind offen zueinander"},
}
ZONE_OF: dict[str, str] = {slug: key for key, z in ZONES.items() for slug in z["rooms"]}

# Homematic-Raumregler je Raum: die Wunschtemperatur gilt in beide Richtungen. Die ELW fehlt mit Absicht,
# dort bleibt die Wunschtemperatur der App (immer 22 °C), ein Dreh am Thermostat ändert nichts.
CLIMATE: dict[str, str] = {
    "wohnzimmer": "climate.hmip_wohnzimmer",
    "diele_wohnzimmer": "climate.hmip_diele_wohnzimmer",
    "kueche": "climate.hmip_kuche",
    "schlafzimmer": "climate.hmip_schlafzimmer",
    "badezimmer": "climate.hmip_badezimmer",
    "buero_fia": "climate.hmip_buro_fia",
    "thea": "climate.hmip_katzenwohnzimmer",
    "diele_og": "climate.hmip_diele",
}

# Feuchte, wo der Name nicht zum Temperatursensor passt
HUMIDITY: dict[str, str] = {
    "wohnzimmer_elw": "sensor.hmip_wall_mounted_thermostat_basic_humidity_humidity_2",
    "bad_elw": "sensor.hmip_wall_mounted_thermostat_basic_humidity_humidity",
    "thea": "sensor.hmip_wandthermostat_katzenwohnzimmer_humidity",
}

# Zusätzliche Messwerte nur für das Protokoll: (Spalte, Sensor, Nachkommastellen). Fehlt ein Sensor, bleibt die Spalte leer.
EXTRA_SENSORS: list[tuple[str, str, int]] = [
    ("wp_waermeleistung", "sensor.wh_warmepumpe_evoblock_warmeleistung", 0),
    ("heizung_strom", "sensor.heizung_gesamtleistung", 0),
    ("wp_anforderung", "sensor.wh_warmepumpe_evoblock_leistungsanforderung", 0),
    ("wp_ruecklauf", "sensor.wh_warmepumpe_evoblock_rucklauftemperatur", 1),
    ("wp_spreizung", "sensor.wh_warmepumpe_evoblock_spreizung", 1),
    ("wp_vorlauf_soll", "sensor.wh_heizkreis_evoblock_hz_vorlaufsolltemperatur", 1),
    ("wp_verdampfung", "sensor.wh_warmepumpe_evoblock_verdampfungstemperatur", 1),
    ("wp_warmwasser", "sensor.wh_warmwasser_evoblock_warmwassertemperatur", 1),
    ("aussen_fein", "sensor.hmip_temperatur_und_luftfeuchtigkeitssensor_aussen_temperature", 1),
]
# ab 0.4.1, hinten angehängt
EXTRA_SENSORS_2: list[tuple[str, str, int]] = [
    ("sonne_hoehe", "sensor.sun_solar_elevation", 1),
    ("pv_prognose_stunde", "sensor.solcast_pv_forecast_prognose_nachste_stunde", 0),
]
# ab 0.6.4, für die späteren Raummodelle (Sonne/Wetter je Raum)
EXTRA_SENSORS_3: list[tuple[str, str, int]] = [
    ("sonne_azimut", "sensor.sun_solar_azimuth", 1),
    ("pv_nordost", "sensor.pv_sudwall_nordost", 2),
    ("pv_sudwest", "sensor.pv_sudwall_sudwest", 2),
]
# ab 0.6.9: alle restlichen Werte der Weishaupt und des Systems, damit jede Auswertung vollständig ist
EXTRA_SENSORS_4: list[tuple[str, str, int]] = [
    ("weiche", "sensor.wh_warmepumpe_evoblock_weichentemperatur", 1),        # echte Temperatur, die in den Boden geht
    ("ww_soll", "sensor.wh_warmwasser_evoblock_warmwassersolltemperatur", 1),
    ("az_heute", "sensor.wh_statistik_evoblock_tagesarbeitszahl_heute", 2),
    ("strom_heute", "sensor.wh_statistik_evoblock_elektr_energie_heute", 2),
    ("waerme_heute", "sensor.wh_statistik_evoblock_gesamt_energie_heute", 2),
    ("abtauen_heute", "sensor.wh_statistik_evoblock_abtauen_energie_heute", 2),
    ("akku_prozent", "sensor.battery_level_nominal", 0),
    ("akku_leistung", "sensor.battery_power_2", 0),
]
# Zustände (Text/an-aus), die sich nicht als Zahl loggen lassen
EXTRA_STATES: list[tuple[str, str]] = [
    ("stoerung", "sensor.wh_system_evoblock_fehlerfrei"),
    ("heizstab", "sensor.wh_2_warmeerzeuger_evoblock_status_2_wez"),
]
# ab 0.6.14, aus der Entitäten-Liste vom 27.12.2026: was die Weishaupt sonst noch meldet. Vor allem die Einstellung der
# Heizkurve (Steilheit und Raumsoll der Wärmepumpe), damit jede Bewertung weiß, mit welcher Kurve gefahren wurde.
EXTRA_SENSORS_5: list[tuple[str, str, int]] = [
    ("heizkennlinie", "number.wh_heizkreis_evoblock_heizkennlinie", 2),
    ("wp_raumsoll", "sensor.wh_heizkreis_evoblock_raumsolltemperatur", 1),
    ("wp_raumsoll_normal", "number.wh_heizkreis_evoblock_raumsolltemperatur_normal", 1),
    ("wp_raumsoll_absenk", "number.wh_heizkreis_evoblock_raumsolltemperatur_absenk", 1),
    ("wp_sommer_winter", "number.wh_heizkreis_evoblock_sommer_winter_umschaltung", 1),
    ("wp_vorlauf", "sensor.wh_warmepumpe_evoblock_vorlauftemperatur", 1),
    ("wp_sauggas", "sensor.wh_warmepumpe_evoblock_verdichtersauggastemp", 1),
    ("wp_luftansaug", "sensor.wh_system_evoblock_luftansaugtemperatur", 1),
    ("waerme_heizen_heute", "sensor.wh_statistik_evoblock_heizen_energie_heute", 0),
    ("waerme_ww_heute", "sensor.wh_statistik_evoblock_warmwasser_energie_heute", 0),
    ("az_monat", "sensor.wh_statistik_evoblock_monatsarbeitszahl", 2),
    ("heizung_kwh_heute", "sensor.heizung_verbrauch_tag", 2),              # eigener Stromzähler der Heizung
    ("pumpe_soll_heizen", "sensor.wh_warmepumpe_evoblock_sollwert_pumpe_leistung_heizen", 0),
    ("volumenstrom_soll_heizen", "sensor.wh_warmepumpe_evoblock_sollwert_volumenstrom_heizen", 2),   # Sollwert, keine Messung
    ("sg_ready_1", "sensor.wh_eingange_ausgange_evoblock_sg_ready_1", 0),
    ("sg_ready_2", "sensor.wh_eingange_ausgange_evoblock_sg_ready_2", 0),
    ("heizstab_schaltspiele_1", "sensor.wh_2_warmeerzeuger_evoblock_schaltspiele_e_heizung_1", 0),
    ("heizstab_schaltspiele_2", "sensor.wh_2_warmeerzeuger_evoblock_schaltspiele_e_heizung_2", 0),
    ("heizstab_stunden_1", "sensor.wh_2_warmeerzeuger_evoblock_betriebsstunden_e1", 0),
    ("heizstab_stunden_2", "sensor.wh_2_warmeerzeuger_evoblock_betriebsstunden_e2", 0),
    ("esp_vorlauf_fbh", "sensor.esphome_heizungskeller_vorlauf_fu_bodenheizung", 1),   # am 27.12. nicht erreichbar
]
EXTRA_STATES_2: list[tuple[str, str]] = [
    ("wp_betriebsanzeige", "sensor.wh_system_evoblock_betriebsanzeige"),
    ("wp_stoermeldung", "sensor.wh_warmepumpe_evoblock_stormeldung"),
    ("wp_fehler", "sensor.wh_system_evoblock_fehler"),
    ("wp_warnung", "sensor.wh_system_evoblock_warnung"),
    ("wp_ruhemodus", "sensor.wh_warmepumpe_evoblock_ruhemodus"),
    ("wp_systembetriebsart", "select.wh_system_evoblock_systembetriebsart"),
    ("wp_hk_betriebsart", "select.wh_heizkreis_evoblock_betriebsart"),
    ("wp_pause_party", "select.wh_heizkreis_evoblock_pause_party"),
    ("heizstab_1", "sensor.wh_2_warmeerzeuger_evoblock_status_e_heizung_1"),
    ("heizstab_2", "sensor.wh_2_warmeerzeuger_evoblock_status_e_heizung_2"),
    # Kontakte, die es gibt, die aber keinem Raum zugeordnet sind: nur mitgeschrieben, die Regelung beachtet sie nicht
    ("kontakt_schlafbereich_elw", "binary_sensor.hmip_shutter_contact_tur_2"),
    ("kontakt_terrasse", "binary_sensor.hmip_shutter_contact_invisible"),
    ("kontakt_haustuer", "binary_sensor.hmip_turkontakt_haustur"),
]
# Verdichter: die Weishaupt hat keinen Startzähler, und ihre eigenen Werte kommen nur alle 5 min. Der Stromzähler der
# Heizung meldet sofort. Drei Wochen Protokoll (5686 Messungen): läuft ab 450 W, steht bei 38–111 W, dazwischen nichts.
COMP_POWER = "sensor.heizung_gesamtleistung"
COMP_ON_W = 300.0           # ab hier läuft der Verdichter
COMP_OFF_W = 200.0          # bis hier steht er
COMP_DEBOUNCE_S = 60        # kürzer unter der Schwelle: Messfehler, kein Stopp
COMP_GAP_MAX_S = 900        # länger ohne Messwert zählt nicht als Laufzeit (Neustart, Zähler weg)
# 0.6.14: eine Kennlinie aus der Raumreaktion nur übernehmen, wenn das Raummodell wenigstens die Hälfte des Verlaufs
# erklärt. 21 Übernahmen vom 14. bis 27.12. hatten alle Güte 0,14–0,37 und widersprachen sich von Tag zu Tag.
CURVE_ROOM_MIN_R2 = 0.5

EVENT_HEADER = ["zeit", "typ", "raum", "ventil", "text", "vorher", "nachher", "empfohlen"]
