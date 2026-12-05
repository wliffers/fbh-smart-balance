# FBH Smart Balance

Abgleich-Helfer für die Fußbodenheizung Südwall 84 (16 Kreise, Ventile von Hand gedreht).

- Wunschtemperatur je Raum eingeben → die App zeigt für jedes Ventil, wie es stehen soll, immer als **„n U + r°“** (z. B. „1 U + 90°“).
- Grundlage: hydraulischer Abgleich (Durchfluss je Kreis). Räume mit mehreren Kreisen werden gemeinsam berechnet.
- Lernt selbst:
  - **Raumfaktor:** Nach jeder Messphase (24 h, davon 12 h Heizbetrieb) bei eingestellten Ventilen wird die Empfehlung an die tatsächliche Raumtemperatur angepasst.
  - **Ventilkennlinie:** Aus der Spreizung vor und ca. 30 min nach jeder Ventiländerung. Ab 5 Messpunkten wird die Kennlinie berechnet, danach bei jedem 5. Punkt neu.
- Sind die meisten Räume gleichzeitig zu warm oder zu kalt, ist das Sache der Heizkurve. Die App meldet das als Hinweis und gleicht mit den Ventilen nur die Unterschiede zwischen den Räumen aus.
- Die Empfehlung hängt nicht vom aktuellen Wetter ab (feste Bezugstemperatur 5 °C), damit sie nicht täglich springt.
- Erkennt falsche Zuordnung: reagiert nach einer Änderung ein anderer Rücklauf statt des eigenen, gibt es einen Eintrag „Auffällig“.
- Alles wird protokolliert. Export als CSV (Excel, Trennzeichen `;`) direkt aus der App.
- Eigene Seite „FBH Balance“ in der Seitenleiste, Ansicht für Handy und PC.

## Installation (HACS)

1. HACS → ⋮ → **Benutzerdefinierte Repositories** → URL dieses Repos, Typ **Integration** → Hinzufügen.
2. „FBH Smart Balance“ suchen → **Herunterladen**.
3. Home Assistant neu starten.
4. Einstellungen → Geräte & Dienste → **Integration hinzufügen** → „FBH Smart Balance“ → **Absenden** (alles vorbelegt).
5. In der Seitenleiste erscheint **FBH Balance**.

## Erste Schritte

1. Raum antippen → Wunschtemperatur einstellen.
2. Ventile so drehen wie angezeigt → **Erledigt** (oder **Anders eingestellt**, wenn es anders steht).
3. Nach 24 h wertet die App aus und passt die Empfehlung an, falls nötig.

0 U + 0° = offen (Stift berührt). Ganz zu = 1 U + 270° (630°). V8 und V12 sind als „bewusst zu“ vorbelegt.

## Daten

- Einstellungen und Gelerntes: Home-Assistant-Speicher (`.storage/fbh_smart_balance_v2`), bleibt bei Updates erhalten.
- Protokolle: `/config/fbh_smart_balance/einstellungen.csv` und `messwerte.csv` (alle 10 min).
