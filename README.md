# FBH Smart Balance

Abgleich-Helfer für die Fußbodenheizung Südwall 84 (16 Kreise, Ventile von Hand gedreht, keine Durchflussmesser).

## Wie es arbeitet

- Stellung immer **ab offen** (Stift berührt = 0 U + 0°), Anzeige als **„n U + r°“**.
- Messung am 06./07.12.2026: Bis 0 U + 292,5° sind die Ventile praktisch offen, zu sind sie je nach Ventil zwischen 0 U + 315° und 1 U + 0°. Der Rest bis zum Anschlag (1 U + 270°) ist Leerweg. Geregelt wird deshalb nur zwischen **0 U + 315°** und dem Schließpunkt, in Schritten von 22,5°. Eintragen lassen sich auch **halbe Rasten** (11,25°), weil manche Ventile zwischen zwei Rasten von offen auf zu springen.
- Der **Schließpunkt** liegt bei jedem Ventil etwas anders. Die App misst ihn am Rücklauf und merkt ihn sich je Ventil, aber erst, wenn das Ventil eine Stunde steht und der Rücklauf seit 30 min ruhig ist. Ein langsamer Kreis, der gerade erst warm wird, gilt so nicht als zu. Stellt sich ein gemerkter Schließpunkt als falsch heraus, wird er korrigiert. Die Stellung bleibt dabei immer.
- **Kreise nie ganz schließen** (Einstellung, an): Der letzte Drosselschritt bleibt eine halbe Raste vor zu, damit immer Wasser fließt.
- Die App merkt sich, aus welcher **Richtung** eine Stellung angefahren wurde. Die Ventile haben Spiel: gleiche Gradzahl von zu her lässt weniger durch als von offen her.
- **Wirkung je Schritt:** 20 bis 40 min nach jedem Drehen steht im Protokoll, wie sich der eigene Rücklauf geändert hat. Fällt eine Abtauung oder Warmwasser in dieses Fenster, wartet die App bis zu 90 min auf ruhigen Heizbetrieb. Kommt nach dem Öffnen erst kälteres Wasser, steht dabei, dass das kein Drosseln ist. Reagiert stattdessen ein anderer Fühler, meldet die App eine falsche Zuordnung, auch bei einem Schritt von 22,5°.
- **Lüften:** Fällt ein Raum um 0,5 K oder mehr in 20 min, zählen seine Werte nicht, bis er wieder warm ist (höchstens 2 h). Ein gekipptes Fenster über Stunden wird so nicht erkannt. Dafür lässt sich ein Raum **pausieren** (Fenster gekippt, Gäste): seine Werte zählen nicht, bis er fortgesetzt wird.
- **Abtauung und Warmwasser:** Messwerte zählen nur im Heizbetrieb. Liegt der Vorlauf 3 K oder mehr unter dem Üblichen der letzten 90 min, gilt das als Abtauung, egal was die Wärmepumpe meldet. Die 15 min danach zählen für Vergleiche am Rücklauf ebenfalls nicht.
- **Fremdbeheizt:** Räume, die bei geschlossenen Ventilen zu warm bleiben (Durchleitungen, Geräte), lassen sich in der Raumansicht markieren. Sie werden angezeigt, aber nicht mehr als Fehler gemeldet und nicht in die Heizkurven-Abweichung eingerechnet.
- **Wunschtemperatur je Raum:** Nach jeder Messphase (24 h, davon 12 h Heizbetrieb) vergleicht die App Ist und Soll und verstellt **ein** Ventil des Raums um einen Schritt. Bewertet wird nach den letzten 6 Stunden, nicht nach dem Tagesmittel. Bewegt sich der Raum noch auf das Soll zu, wird die Bewertung verschoben.
- **Heizkurve:** Sind mehrere Räume zu kalt, obwohl ihre Ventile seit mindestens 12 h offen sind, meldet die App das auf der Übersicht als Sache der Heizkurve. „Jetzt bewerten“ macht denselben Schritt sofort, mit dem Mittel der letzten 60 min. Der Grund für die letzte Empfehlung oder Grenze steht in der Raumansicht.
- **Abgleich:** Kreise mit wenig Bedarf (l/min laut Abgleich) werden zuerst gedrosselt, Kreise mit viel Bedarf zuerst geöffnet. Bei einer Neuinstallation starten Kreise unter der Hälfte des offenen Durchflusses bei 0 U + 315°.
- **Heizkurve:** Sind alle Räume zu warm (auch der mit dem höchsten Bedarf) oder alle zu kalt, wird dieser gemeinsame Anteil herausgerechnet. Die Ventile gleichen nur die Unterschiede aus.
- **Protokoll:** eine Datei `/config/fbh_smart_balance/protokoll.csv`. Jede Zeile (Änderung, Empfehlung, Hinweis, Messung alle 5 min) enthält alle Raumtemperaturen, Rückläufe, Spreizungen, Stellungen und Ziele. Dazu Werte der Wärmepumpe (Wärmeleistung, Strom, Leistungsanforderung, Rücklauf, Spreizung, Vorlauf-Soll, Verdampfung, Warmwasser), ein zweiter Außenfühler, optional PV-Leistung, je Raum Luftfeuchte, Status, Pause, Lüften und Mittel der Messphase, je Ventil gemessener Zustand, Schließpunkt und Drehrichtung sowie Rechenwerte der App. Neue Spalten stehen immer hinten, ältere Zeilen bleiben unverändert. Export als CSV (Excel, Trennzeichen `;`) aus der App.
- Eigene Seite „FBH Balance“ in der Seitenleiste, Ansicht für Handy und PC. Eigenes, ruhiges Erscheinungsbild (Systemschrift, ein Akzentblau, Karten ohne Schatten), hell oder dunkel je nach Home-Assistant-Thema.

## Ventile mit Stellantrieb (ab 0.4.0)

Ein Ventil mit Stellantrieb (z. B. thermischer Antrieb an einem KNX-Heizungsaktor) wird in Prozent gestellt statt von Hand gedreht.

- Voraussetzung: In Home Assistant gibt es je Ventil einen Regler (`number.…`), der den Stellwert 0–100 % an den Aktor schickt und dessen Status zurückliest.
- Unter **Ventile** das Ventil antippen und bei **Stellantrieb (KNX)** die `entity_id` des Reglers eintragen. Leer speichern macht es wieder zum Handventil.
- Im Raum zeigt das Ventil dann den Stellwert. **Stellwert ändern** setzt ihn, **Lernlauf starten** fährt die eingestellten Stufen ab (Standard 100 → 70 → 50 → 30 %).
- Je Stufe wird gewartet, bis der Rücklauf ruhig ist: mindestens 40, höchstens 120 Minuten Heizbetrieb. Abtauung und Warmwasser zählen nicht. Danach steht wieder der Stellwert von vorher.
- Ergebnis je Stufe: Rücklauf, Spreizung, Raumtemperatur und deren Trend. Es steht im Raum, im Protokoll und im Export (`V…_modus`, `V…_stellwert`, `V…_lernstufe`).
- Räume, deren Ventile alle einen Stellantrieb haben, bekommen keine Hand-Empfehlungen mehr. Geregelt wird in dieser Version noch nicht.

## Automatik (ab 0.4.1)

Für Räume, deren Ventile alle einen Stellantrieb haben.

- Im Raum **Automatik → Einschalten**. Voraussetzung: Wunschtemperatur gesetzt.
- Die App sammelt Stundenwerte (Raumtemperatur, Durchfluss-Anteil, Vorlauf, Außentemperatur, PV) und rechnet daraus je Raum ein Modell mit Totzeit des Estrichs. Beim ersten Start werden die Stunden aus dem vorhandenen Protokoll übernommen. Das Modell wird jede volle Stunde neu berechnet.
- Alle 15 Minuten rechnet sie vor, wo der Raum nach Totzeit + 3 h steht, für jeden Stellwert in 1-%-Schritten, und nimmt den, der am nächsten an Soll landet. Jede Änderung kostet etwas: weit weg vom Soll großer Schritt, nah dran 1 % oder keiner.
- Solange das Modell zu unsicher ist (Güte unter 0,25 oder weniger als 24 Stunden), regelt sie vorsichtig nach dem Raumtrend.
- **Mindest-Stellwert** je Ventil: 15 % + 10 % × Durchfluss laut Abgleich ÷ größter Durchfluss (15–25 %). Je Ventil änderbar. Darunter stellt die App nie: Dauerdurchfluss.
- Keine Entscheidung bei Abtauung, Warmwasser, Lüften, Pause oder während eines Lernlaufs. Ein Handeingriff (Regler in HA oder App) pausiert die Automatik für 4 Stunden.
- Stellwerte werden alle 15 Minuten neu gesendet. Dann kann im Aktor der Notbetrieb eingeschaltet werden (Ausfall nach 30 min → fester Stellwert).
- Jede Entscheidung steht mit Grund im Protokoll. Export: `…_automatik`, `…_prognose`, `…_durchfluss`, `…_modell_r2`, `…_modell_totzeit`, `V…_mindest`.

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
