"""Constants and house-specific defaults for FBH Smart Balance (Südwall 84)."""
from __future__ import annotations

DOMAIN = "fbh_smart_balance"
VERSION = "0.2.0"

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
DATA_LOG_MINUTES = 10       # Zeile in der Messwerte-CSV
LOG_KEEP = 400              # Einträge im Speicher für die Anzeige (CSV behält alles)
FILE_DIR = "fbh_smart_balance"
FILE_SETTINGS = "einstellungen.csv"
FILE_DATA = "messwerte.csv"

STEP_DEG = 22.5
DESIGN_INDOOR = 20.0        # Auslegung laut Abgleich (innen)

DEFAULT_SETTINGS: dict = {
    "travel_deg": 630.0,        # Stellweg: Stift berührt (offen) bis ganz zu = 1 U + 270°
    "q_open": 2.3,              # l/min eines ganz offenen Ventils (Bezug der Kennlinie)
    "k_exp": 1.5,               # Kennlinie Startannahme: Anteil = (1 - Winkel/Bereich) ^ Exponent
    "k_range": 360.0,           # ab diesem Winkel praktisch kein Durchfluss
    "ref_outdoor": 5.0,         # feste Bezugs-Außentemperatur, damit Empfehlungen nicht mit dem Wetter springen
    "tolerance": 0.3,           # K
    "phase_hours": 24.0,        # Mindestdauer einer Messphase
    "phase_heating_hours": 12.0,  # davon Stunden mit Heizbetrieb
    "excluded": [8, 12],        # bewusst zu, bekommen keine Empfehlung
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

SETTINGS_HEADER = [
    "zeit", "typ", "raum", "ventil", "schild", "vorher_grad", "nachher_grad", "vorher", "nachher",
    "empfohlen_grad", "empfohlen", "wie_empfohlen", "soll", "ist", "aussen", "vorlauf",
    "ruecklauf", "spreizung", "betrieb", "text",
]
