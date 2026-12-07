# FBH Smart Balance

Abgleich-Helfer für die Fußbodenheizung Südwall 84 (16 Kreise, Ventile von Hand gedreht, keine Durchflussmesser).

## Wie es arbeitet

- Stellung immer **ab offen** (Stift berührt = 0 U + 0°), Anzeige als **„n U + r°“**.
- Messung am 06./07.12.2026: Bis 0 U + 292,5° sind die Ventile praktisch offen, zu sind sie je nach Ventil zwischen 0 U + 315° und 1 U + 0°. Der Rest bis zum Anschlag (1 U + 270°) ist Leerweg. Geregelt wird deshalb nur zwischen **0 U + 315°** und dem Schließpunkt, in Schritten von 22,5°.
- Der **Schließpunkt** liegt bei jedem Ventil etwas anders. Die App misst ihn am Rücklauf (ca. 40 min nach dem Drehen im Heizbetrieb) und merkt ihn sich je Ventil. Die Stellung bleibt dabei, der Kreis gilt dann als zu.
- **Wirkung je Schritt:** 20 bis 40 min nach jedem Drehen steht im Protokoll, wie sich der eigene Rücklauf geändert hat. Reagiert stattdessen ein anderer Fühler, meldet die App eine falsche Zuordnung, auch bei einem Schritt von 22,5°.
- **Lüften:** Fällt ein Raum um 0,5 K oder mehr in 20 min, zählen seine Werte nicht, bis er wieder warm ist (höchstens 2 h). Ein gekipptes Fenster über Stunden wird so nicht erkannt, dafür gibt es die Notiz.
- **Abtauung und Warmwasser:** Messwerte zählen nur im Heizbetrieb. Liegt der Vorlauf 3 K oder mehr unter dem Üblichen der letzten 90 min, gilt das als Abtauung, egal was die Wärmepumpe meldet.
- **Fremdbeheizt:** Räume, die bei geschlossenen Ventilen zu warm bleiben (Durchleitungen, Geräte), lassen sich in der Raumansicht markieren. Sie werden angezeigt, aber nicht mehr als Fehler gemeldet und nicht in die Heizkurven-Abweichung eingerechnet.
- **Wunschtemperatur je Raum:** Nach jeder Messphase (24 h, davon 12 h Heizbetrieb) vergleicht die App Ist und Soll und verstellt **ein** Ventil des Raums um einen Schritt. „Jetzt bewerten“ macht denselben Schritt sofort, mit dem Mittel der letzten 60 min. Der Grund für die letzte Empfehlung oder Grenze steht in der Raumansicht.
- **Abgleich:** Kreise mit wenig Bedarf (l/min laut Abgleich) werden zuerst gedrosselt, Kreise mit viel Bedarf zuerst geöffnet. Bei einer Neuinstallation starten Kreise unter der Hälfte des offenen Durchflusses bei 0 U + 315°.
- **Heizkurve:** Sind alle Räume zu warm (auch der mit dem höchsten Bedarf) oder alle zu kalt, wird dieser gemeinsame Anteil herausgerechnet. Die Ventile gleichen nur die Unterschiede aus.
- **Protokoll:** eine Datei `/config/fbh_smart_balance/protokoll.csv`. Jede Zeile (Änderung, Empfehlung, Hinweis, Messung alle 10 min) enthält alle Raumtemperaturen, Rückläufe, Spreizungen, Stellungen und Ziele. Export als CSV (Excel, Trennzeichen `;`) aus der App.
- Eigene Seite „FBH Balance“ in der Seitenleiste, Ansicht für Handy und PC. Eigenes, ruhiges Erscheinungsbild (Systemschrift, ein Akzentblau, Karten ohne Schatten), hell oder dunkel je nach Home-Assistant-Thema.

## Installation (HACS)

1. HACS → ⋮ → **Benutzerdefinierte Repositories** → URL dieses Repos, Typ **Integration** → Hinzufügen.
2. „FBH Smart Balance“ suchen → **Herunterladen**.
3. Home Assistant neu starten.
4. Einstellungen → Geräte & Dienste → **Integration hinzufügen** → „FBH Smart Balance“ → **Absenden** (alles vorbelegt).
5. In der Seitenleiste erscheint **FBH Balance**.

## Update

HACS → FBH Smart Balance → ⋮ → **Erneut herunterladen** → Home Assistant neu starten. Stellungen, Wunschtemperaturen und Gelerntes bleiben erhalten.

## Daten

- Einstellungen und Gelerntes: Home-Assistant-Speicher (`.storage/fbh_smart_balance_v2`).
- Protokoll: `/config/fbh_smart_balance/protokoll.csv`. Die Dateien `einstellungen.csv` und `messwerte.csv` aus Version 0.2 bleiben liegen, werden aber nicht mehr geschrieben.
