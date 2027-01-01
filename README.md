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
- Je Stufe wird gewartet, bis die Spreizung ruhig ist: mindestens 60, höchstens 120 Minuten Heizbetrieb. Abtauung und Warmwasser zählen nicht. Danach steht wieder der Stellwert von vorher.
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

## Grundstellung, Zone, Kennlinie, Sicherheit, Heizkurve (ab 0.5.0)

**Grundstellung + Korrektur.** Jeder Raum (oder jede Zone) mit Automatik hat eine Grundstellung: die Wirkung, mit der er im Mittel auf Soll bleibt. Start ist der Stellwert beim Einschalten. Höchstens einmal in 24 h, und nur nach mindestens 12 h Heizbetrieb, wird sie um höchstens 10 % Wirkung Richtung Mittel des tatsächlich Gebrauchten verschoben. Darum herum korrigiert die Automatik kurz; Korrekturen ziehen wieder zur Grundstellung zurück. Ergebnis: Dauerdurchfluss statt Auf und Zu.

**Wartezeit.** Mit Raummodell rechnet die Prognose die schon gesendete, noch nicht angekommene Wärme mit. Ohne Modell (Trend) kommt ein weiterer Schritt in dieselbe Richtung frühestens nach 180 min und nur, wenn der Raum sich nicht schon Richtung Soll bewegt; ein Schritt zurück nach 120 min. Entschieden wird nur, wenn der Aktor den letzten Stellwert bestätigt hat.

**Reserve laut Heizlast** (Normleistung Fußbodenheizung ÷ Raumheizlast, Heizlast 01.10.2026):

| Reserve | Räume | Startwert | Schritt | Korrektur | Mindest-Stellwert |
|---|---|---|---|---|---|
| knapp (< 1,25) | Küche, Badezimmer, Bad ELW | 60 % | 8 % | ± 25 % | mindestens 30 % |
| mittel | Schlafzimmer, Büro Fia | 45 % | 12 % | ± 35 % | aus dem Abgleich |
| viel (≥ 1,8) | Thea, Wohnzimmer ELW, Zone EG offen (Wohnzimmer 1,4 und Diele Wohnzimmer zusammen 2,1) | 35 % | 15 % | ± 50 % | aus dem Abgleich |

Diele OG hat eine negative Heizlast (wird mitgeheizt) und zählt nicht für die Heizkurve. Bad ELW hat zusätzlich einen Heizkörper.

**Zone EG offen.** Wohnzimmer und Diele Wohnzimmer (mit Essen) sind offen zueinander. Bewertet wird das Mittel der Abweichungen beider Räume, empfohlen wird ein Ventil der ganzen Zone (Handventile), geregelt wird die Zone als eine Einheit (sobald alle Ventile Antriebe haben).

**Kennlinie je Stellantrieb.** Stellwert → Wirkung mit drei Zahlen: Wirkung ab p0 %, voll ab p1 %, Form g. Annahme bis gelernt: 5 / 50 / 1. Gerechnet wird in Wirkung, die Kennlinie macht daraus je Ventil den Stellwert; im Plateau wird nicht bewegt.
- Nach einem Lernlauf: Vorschlag aus Rücklauf, Spreizung und Raumtemperatur (Schätzung, kein gemessener Durchfluss). Übernommen wird er erst, wenn das Raummodell mit ihm mindestens gleich gut ist (oder von Hand). Liegt der Rücklauf weniger als 1,5 K über der Raumtemperatur (Küche), sagt die Spreizung nichts: dann kommt die Kennlinie aus der Raumreaktion.
- Einmal am Tag sucht die App die Kennlinie, mit der das Raummodell den Raum am besten erklärt. Ist sie deutlich besser (Güte + 0,03), wird sie übernommen. Voraussetzung: 48 Heizstunden mit Stellantrieb und ein Stellwert, der sich bewegt hat.

**Sicherheit.** Gilt für Automatik, Lernlauf und Stellwerte aus der App. Der geschätzte Gesamtdurchfluss aller Kreise fällt nie unter die eingestellte Grenze (Standard 50 % der Auslegung, eigene Grenze der App). Optional ein Volumenstrom-Sensor der Wärmepumpe mit Grenze: fehlt der Wert oder liegt er darunter, drosselt die App nicht weiter. Öffnen geht immer. Den Mindestdurchfluss der Wärmepumpe sichert die Hydraulik, nicht die App.

**Heizkurve am Leitraum.** Jede Stunde über die letzten 24 h Heizbetrieb: der Raum mit der höchsten Wirkung ist der Leitraum. Leitraum offen und zu kalt → Heizkurve anheben. Alle Räume gedrosselt (Leitraum unter 75 %) oder selbst der offene Leitraum zu warm, und kein Raum zu kalt → Vorschlag „Vorlauf etwa X K senken“. Ein fester Leitraum (Einstellungen) behält seine Grundstellung ganz offen.

Export ab 0.5.0: `app_leitraum`, `app_heizkurve`, `app_vorlauf_senken`, `app_gesamtdurchfluss`, `eg_offen_ist`, `eg_offen_automatik`, `…_grundstellung`, `…_korrektur`, `V…_kennlinie`, `V…_wirkung`, `V…_grundstellung`.

## Alles mit Stellantrieb (ab 0.6.0)

Alle 16 Kreise haben einen KNX-Stellantrieb. Es gibt nichts mehr einzustellen:

- **Regler fest hinterlegt:** `number.v1_diele_wz_stellgrosse` bis `number.v16_wohnzimmer_stellgrosse`.
- **Automatik ab Start** für jeden Raum mit Wunschtemperatur. Laufende Automatiken, Raummodelle, Kennlinien und
  Stundenwerte bleiben erhalten.
- **Grundstellung aus dem hydraulischen Abgleich:** Jeder Kreis bekommt als Wirkung seinen Auslegungsdurchfluss
  geteilt durch den Durchfluss eines offenen Ventils (2,3 l/min). Die Automatik stellt je Raum einen Faktor auf
  diese Verteilung, das Verhältnis der Kreise bleibt erhalten. Erst wenn die großen Kreise ganz offen sind,
  ziehen die kleinen nach.
- **Start aus den Handstellungen:** von Hand gedrosselt = halber Anteil, von Hand zu = Mindest-Stellwert.
- **Lernen ab der ersten Minute:** Im Heizbetrieb merkt sich die App je Stellwert Rücklauf, Spreizung und
  Raumtemperatur und rechnet daraus alle 6 h die Kennlinie. Zusätzlich startet jedes Ventil ohne Kennlinie
  von selbst einen Lernlauf (100, 45, 35, 25 %), höchstens 3 gleichzeitig und einer je Raum oder Zone.
  Eine Kennlinie aus dem Lernlauf gilt sofort.
- **Fensterkontakte ELW:** Balkontür und Dachfenster wirken auf Wohnzimmer ELW und Bad ELW. Offen = Lüften, die
  Werte zählen nicht, die Automatik wartet. Vorbei ist es, wenn der Raum wieder bis auf 0,2 K warm ist,
  spätestens 6 h nach dem Schließen. Der Kontakt im Schlafbereich zählt nicht.
- **Trend:** kein Schritt gegen die aktuelle Abweichung.
- **Oberfläche:** Räume mit Balken je Ventil (Füllung = Stellwert, Strich = Grundstellung, schraffiert =
  Mindestwert), Verteiler mit allen 16 Kreisen, Protokoll mit Export.
- **Export:** neue Spalten `<raum>_fenster`, `V<n>_anteil`, `V<n>_lernpunkte`.

## Lernen im Betrieb (ab 0.6.1)

- **Keine Lernläufe von selbst mehr.** Jedes Ventil sammelt im Heizbetrieb je Stellwert Rücklauf, Spreizung und
  Raumtemperatur. Ab drei Stufen rechnet die App alle 6 h die Kennlinie, auch für Ventile mit einer Kennlinie
  aus einem Lernlauf. Maßstab ist der höchste gefahrene Stellwert. Liegt er unter 50 %, bleibt „voll offen ab
  50 %“ als Annahme, gelernt wird die Form darunter.
- **Tastschritte:** Steht ein Raum 3 h unverändert und nah am Soll (±0,5 K), stellt die App seine Ventile für
  je 90 min um 5 % nach oben und 5 % nach unten und danach zurück. Nie gegen die Abweichung des Raums,
  höchstens alle 12 h je Raum, höchstens 4 Räume gleichzeitig. Schalter „Selbst lernen“ unter Mehr.
- **Schneller bei klarer Abweichung:** Mehr als 0,5 K daneben und nicht auf dem Weg zum Soll: nächster Schritt
  nach 60 min statt 180, Schritt 1,5-fach, doppelter Korrekturbereich.
- **Fremdbeheizte Räume** dürfen bis 5 % schließen.
- **Automatik aus und an** behält die Grundstellung. Nach einem Lernlauf geht das Ventil auf den Wert der Automatik.
- **Zeichen am Raum:** Ventile voll offen und zu kalt, Ventile am Mindestwert und zu warm, Automatik wartet.
- **Fensterkontakte** je Raum eintragbar (Raum öffnen, Feld mit dem Fenster-Zeichen).
- **Export:** `V<n>_kennpunkte` (Stellwert:Wirkung) und `V<n>_messpunkte` (Stellwert:Rücklauf:Spreizung:Anzahl).

## Feinschliff (ab 0.6.2)

- **Stoßlüften:** Fällt der Raum bei offenem Fensterkontakt um weniger als 0,3 K, regelt die Automatik gleich nach
  dem Schließen wieder. Fällt er stärker, wartet sie wie bisher, bis er wieder warm ist.
- **Letzter Schritt:** Je Ventil ein Pfeil mit Betrag (▲ mehr, ▼ weniger) bei Raum, Ventil und im Verteiler.
- **Zone:** Der wärmere Raum einer Zone bekommt weniger vom gemeinsamen Durchfluss, der kühlere mehr.
- **Grundstellung:** bis 20 % je Tag, wenn die Automatik dauerhaft mehr als 20 % daneben korrigiert.
- **Mindest-Durchfluss 30 %** (vorher 50 %): die Wärmepumpe hat hinter der hydraulischen Weiche ihren eigenen Durchfluss.
- **Wettervorhersage:** Außentemperatur in 3, 6, 12 und 24 h aus `weather.forecast_home` und PV-Prognose heute und
  morgen aus Solcast stehen im Export. Gestellt wird danach noch nichts.
- **Verteiler:** drei Punkte je Ventil für den Lernfortschritt. **Heizkurve:** Vorschlag mit Zahl.
  **Protokoll:** Filter nach Art.
- **Export:** `prognose_aussen_…`, `pv_prognose_heute`, `pv_prognose_morgen`, `V<n>_schritt`.

## Homematic-Raumregler (ab 0.6.3)

- **Wunschtemperatur in beide Richtungen:** Ein Dreh am Wandthermostat oder in der Homematic-App gilt sofort in
  FBH Balance, + und − in FBH Balance stellen den Homematic-Regler. Es gilt immer die letzte Änderung.
  Fest hinterlegt: Wohnzimmer, Diele Wohnzimmer, Küche, Schlafzimmer, Badezimmer, Büro Fia, Thea, Diele OG.
- **ELW ausgenommen:** Wohnzimmer ELW und Bad ELW behalten die Wunschtemperatur der App.
- **Beim ersten Start** bekommen die Regler einmal die Werte der App. Taucht ein Regler nach einem Neustart mit
  einem anderen Wert auf, stellt die App ihn zurück.
- **Wohnzimmer und Diele Wohnzimmer sind ein Raum:** eine Karte „Wohnzimmer“ mit allen fünf Ventilen, eine
  Wunschtemperatur für beide Fühler.

## Ruhigere Regelung und Datengrundlage (ab 0.6.4)

- **Totband fürs Stellen:** gemessen und geloggt wird ab 0,1 K, gestellt erst ab 0,3 K. Das beruhigt die
  Regelung und schont die thermischen Antriebe.
- **Überschwingen dämpfen:** Läuft ein Raum schon Richtung Soll, wartet die Automatik die Reaktion ab, statt
  nachzulegen. Die Projektion über 3 h bremst vor dem Soll.
- **Weniger, größere Schritte:** Änderungen unter 3 % werden nicht gefahren.
- **Grundstellung früher nachziehen:** Hängt die Korrektur dauerhaft am Anschlag (wie die Küche bei −48 %),
  passt die App die Grundstellung schon nach 6 h an statt erst nach 24 h.
- **Lüften am Mittelwert:** Bei einem Raum mit zwei Fühlern (Wohnzimmer) zählt das Mittel. Ein Sprung an nur
  einem Fühler löst kein Lüften mehr aus.
- **Lüften von Hand beenden:** Tipp aufs Lüften-Zeichen → Rückfrage → beenden.
- **Verbindung:** kurze Aussetzer werden still behandelt, Hinweis „keine Verbindung“ erst nach über 2 min;
  echte Fehler als lesbarer Text statt „[object Object]“.
- **Tageskennzahl je Raum:** eine Zeile pro Tag im Protokoll (mittlere Abweichung, Zahl der Schritte, Vorlauf).
- **Datengrundlage:** Sonnen-Azimut, PV NordOst und PV SüdWest werden zusätzlich mitgeschrieben (für die
  späteren Raummodelle mit Sonne und Wetter).

## Pendeln raus (ab 0.6.5)

- **Fertig gelernte Ventile werden nicht mehr angetastet:** Hat ein Ventil eine saubere Kennlinie aus dem
  Betrieb (gut angepasst, genug Stützstellen), stößt die App es nicht mehr mit Tastschritten an. Das aktive
  Tasten war die Hauptquelle vom Pendeln — die gut eingeregelten Räume stehen jetzt einfach.
- **Weiter lernen ohne Wackeln:** Passive Messung (Rücklauf und Spreizung je Stellwert aus dem normalen
  Betrieb) und das Raummodell laufen unverändert weiter. Wird eine Kennlinie wieder unsicher, taktet die App
  gezielt nach — „fertig“ heißt nicht eingefroren.
- **Echte Änderungen wirken sofort:** Änderst du den Wunschwert, oder endet ein Lüften, springt das Ventil
  gleich auf die neue Stellung — ohne Wartezeit. Nur das ruhige Halten ist gebremst, nicht deine Eingriffe.
- **Tasten nur nah am Soll:** Ein Tastschritt startet erst, wenn der Raum höchstens 0,3 K daneben liegt
  (vorher 0,5 K), und bricht schon ab 0,5 K ab (vorher 0,7 K) — kein Lernen, das den Raum verzieht.

## Nichts bleibt hängen, kein Unterschwingen (ab 0.6.6)

Anlass war die Nacht 12./13.12.: Nach einem sonnigen Nachmittag stand das Wohnzimmer der ELW 9 h bei 20,9 °C, die
Ventile am Anschlag. Drei Dinge griffen ineinander, alle drei sind behoben.

- **Zu kleine Schritte verfallen nicht mehr:** Liegt ein Raum außerhalb der Toleranz und der errechnete Schritt ist
  kleiner als 3 %, geht die Automatik bis zum kleinsten Schritt weiter, den ein Antrieb wirklich fährt. Vorher
  rechnete sie jedes Mal denselben zu kleinen Schritt aus und blieb stehen.
- **Abfang nach einem Hoch:** Hat Sonne oder Belegung den Raum über Soll gehoben und er fällt wieder, geht die
  Automatik zurück auf die Stellung, die den Raum zuletzt gehalten hat, sobald er in 3 h absehbar am Soll ankommt.
  Sie wartet nicht, bis er darunter liegt. Ein Rücksprung je Hoch; ein Hoch kurz nach einem eigenen Öffnungsschritt
  zählt nicht (sonst würde der Raum pendeln).
- **Zu kalt hat Vorrang:** Öffnungsschritte folgen im Abstand von 45 min statt 60 bis 180, und nach oben begrenzt
  die Grundstellung nicht mehr. Überschwingen wird hingenommen, Unterschwingen nicht.
- **Lüften ohne offenen Fensterkontakt sperrt höchstens 45 min** (vorher 6 h). Ist der Raum dabei unter Soll und
  gedrosselt, gehen die Ventile sofort zurück. Bei offenem Kontakt bleibt alles stehen, solange das Fenster offen ist.
- **Grundstellung lernt nicht aus einem Hoch:** Stunden, in denen Sonne oder Gäste den Raum heizen, zählen nicht.
  Liegt ein Raum länger als 18 h über Soll, ist die Grundstellung wirklich zu hoch und wird wieder angepasst.
- **Wohnzimmer:** Der Fühler Wohnzimmer führt Regelung, Anzeige und Lüften-Erkennung. Der Fühler in der Diele
  springt nur ein, wenn der andere keinen Wert liefert.
- **Wächter:** Liegt ein Raum 4 h außerhalb der Toleranz, ohne dass gestellt wurde und ohne dass die Ventile am
  Anschlag sind, wird der nächste Schritt erzwungen und im Protokoll als „Auffällig“ vermerkt.
- **Weitere Sperren mit Zeitgrenze:** Meldet ein Aktor 30 min lang einen anderen Wert als gesendet, rechnet die
  Automatik mit dem gemeldeten weiter. Fehlt 3 h lang das Signal „Heizbetrieb“, stellt sie trotzdem. Ein Tastschritt
  endet nach spätestens 6 h. Ein Fehler in einem Raum hält die anderen nicht mehr an.
- **Protokoll:** neue Spalten `<raum>_grund` am Ende: warum die Automatik zuletzt gestellt oder gewartet hat.

Grenze, die bleibt: Sind alle Ventile eines Raums offen und er ist trotzdem zu kalt, hilft nur die Heizkurve.

## Öffnen auch während Warmwasser und Abtauen (ab 0.6.7)

- **Zu kalt öffnet sofort:** Liegt ein Raum unter der Toleranz, öffnet die Automatik auch dann, wenn die Wärmepumpe
  gerade Warmwasser macht oder abtaut. Die Wärme kommt an, sobald die Heizung wieder läuft. Vorher wartete jeder
  Raum bis zu einer Stunde auf das Ende der Warmwasserladung.
- **Schließen und Lernen warten weiter** auf Heizbetrieb: ein Raum, der in der Pause zu warm aussieht, kühlt von
  allein ab, und aus Werten ohne Heizung wird nichts gelernt.
- **Nach der Pause** werden alle Räume sofort geprüft, nicht erst bis zu 15 min später.

## Korrekturen (0.6.8)

- **Kein Schritt in die falsche Richtung:** Stand ein Raum über Soll am Mindest-Stellwert, konnte die Rechnung einen
  Öffnungsschritt vorschlagen. Er wurde zwar abgefangen, im Protokoll stand aber ein irreführender Grund („Kein
  Schritt gegen die Abweichung“ statt „Am Mindest-Stellwert“). Jetzt entsteht dieser Schritt gar nicht mehr.
- **Kein falscher Fühler-Alarm nach einem Neustart:** Die Meldung „Seit über 60 min kein Wert vom Raumfühler“ kam
  nach dem Update für fast alle Räume, obwohl die Fühler liefen. Die Zeitmarken gelten jetzt nur noch für einen Lauf.

## Asymmetrisch regeln und vollständiges Protokoll (0.6.9)

- **Über Soll wird später gedrosselt als unter Soll gegengesteuert.** Auskühlen ist schlimmer als Überwärmen,
  weil der Estrich Stunden zum Nachladen braucht. Unter Soll regelt die App weiter eng (Toleranz), über Soll erst
  ab Toleranz + 0,3 K. Leichtes Überschwingen durch Sonne bleibt also stehen, der Boden bleibt geladen.
- **Kein Drosseln im warmen Halteband:** Ein Raum knapp über Soll wird nicht heruntergeregelt. Erst ein echtes Hoch
  (Fremdwärme) oder ein absehbar zu warmer Raum löst Drosseln aus. Stark fremdbeheizte Räume (Schlafzimmer, Diele OG)
  gehen weiterhin bis zum Mindest-Stellwert.
- **Der Wächter greift nur noch auf der kalten Seite** — der gefährlichen. Die Fehlalarme bei leichtem Überschwingen
  (Büro +0,2, Thea +0,3) entfallen.
- **Vollständiges Protokoll:** Alle Werte der Wärmepumpe und des Systems werden jetzt in jedem Zyklus geschrieben,
  darunter die **Weichentemperatur** (die echte Temperatur, die in den Boden geht), Arbeitszahl, Strom, Wärme und
  Abtauen des Tages, Warmwasser-Soll, Akku-Stand und -Leistung sowie Störung und Heizstab. Grundlage dafür, je Raum
  den perfekten Haltepunkt in Abhängigkeit vom Wetter zu lernen.

## Kein Überdrosseln, Haltepunkte sammeln (0.6.10)

Anlass war der abendliche Abfall im Wohnzimmer. Zwei Ursachen, beide behoben.

- **Ein winziger Trend löst kein Drosseln mehr aus.** Am späten Nachmittag stand das Wohnzimmer bei +0,1 K mit
  einem Rest-Anstieg von +0,07 K/h. Über drei Stunden hochgerechnet reichte das knapp über das warme Band und löste
  ein tiefes Drosseln aus, obwohl der Raum real kaum über Soll lag. Jetzt darf eine Vorhersage nur drosseln, wenn der
  Raum wirklich steigt (ab 0,15 K/h) — ein Mini-Trend ist Rauschen.
- **Mildes Überschwingen wird nur flach gedrosselt.** Ein frisches Sonnen- oder Gäste-Hoch zieht die Ventile
  höchstens 25 % unter die Grundstellung, nicht bis zum Anschlag. So bleibt der Boden geladen und der Raum sackt
  abends nicht ab. Hält die Wärme länger als vier Stunden an, ist es kein Hoch mehr, sondern eine zu hohe
  Grundstellung — dann wird wieder voll gedrosselt. Stark fremdbeheizte Räume (Schlafzimmer, Diele OG) gehen
  weiterhin bis zum Mindest-Stellwert.

**Haltepunkte je Raum (Grundlage für die Heizkurve je Raum):** Steht ein Raum ruhig am Soll, merkt sich die App das
Tripel aus Außentemperatur, Weichentemperatur und haltender Ventilstellung, nach 1-°C-Stufen der Außentemperatur. Aus
diesen Punkten entsteht über die nächsten Tage die perfekte Ventilstellung je Raum als Funktion des Wetters. Ein neuer
Haltepunkt erscheint im Protokoll als eigener Eintrag. Das Anspringen dieses Punktes kommt, sobald genug Punkte über
verschiedene Außentemperaturen vorliegen.

## Sanfter drosseln, Heizkurve richtig bewerten (0.6.11)

Anlass waren der 18. und 19.12.: Das Wohnzimmer stand bei +0,1 K mit +0,15 K/h Anstieg, die Automatik fuhr drei
Ventile der Zone von 50–60 % auf 15–17 %. Die Wärmepumpe regelte darauf für Stunden auf rund 14 % Leistung herunter,
und der Raum lag abends bei 21,6–21,7 °C.

- **Im warmen Band wird nie auf Vorhersage gedrosselt.** Bis Toleranz + 0,2 K über Soll bleibt alles stehen, auch
  wenn der Trend steigt. Gedrosselt wird erst, wenn der Raum wirklich darüber liegt.
- **Höchstens 10 %-Punkte je Schritt zu.** Kein Ventil fährt mehr auf einmal 60 → 17 %. Weiteres Drosseln geht in
  den üblichen Abständen Schritt für Schritt. Öffnen bleibt unbegrenzt: Auskühlen ist schlimmer als Überwärmen.
- **Wächter schweigt bei voll offenen Ventilen.** Liegt die Wirkung schon bei 100 % und der Raum ist trotzdem zu
  kalt, gibt es kein „Auffällig“ mehr — mehr geht nur über die Heizkurve.
- **Leitraum der Heizkurve ist der kälteste offene Raum.** Vorher gewann bei gleicher Wirkung ein Raum, dessen
  Kennlinie schon bei 20 % voll ist und der am Mindest-Stellwert zu warm stand (Thea). Die Bewertung lautete dann
  „passt“, obwohl das Wohnzimmer voll offen zu kalt war.

## Langsamer zu, weiter auf als die Kennlinie sagt (0.6.12)

- **Zwei Stunden zwischen zwei Drosselschritten.** Das Raummodell durfte alle 30 Minuten drosseln und umging damit die
  Schrittgrenze aus 0.6.11: am 23.12. gingen zwei Ventile in einer Stunde von 50 auf 22 %, nachts lag das Wohnzimmer
  bei 21,6 °C. Öffnen wartet nie darauf.
- **Abfang erst ab +0,1 K.** Der Rücksprung nach einem Hoch kommt, wenn der Raum höchstens 0,1 K über Soll liegt, und
  nicht mehr auf Vorhersage. Nach dem Lüften täuschte der Trend: das Bad ging bei +0,3 K von 30 auf 60 %.
- **„Voll offen“ wird geprüft statt geglaubt.** Ist ein Raum zwei Stunden zu kalt, obwohl die Ventile laut Kennlinie
  voll offen sind, öffnet die Automatik alle zwei Stunden um 10 %-Punkte weiter. Steigt der Raum um 0,2 K, rückt
  „voll ab“ in der Kennlinie nach oben und gilt 14 Tage als Untergrenze. Kommt bis 100 % keine Reaktion, geht es in
  Schritten zurück, und mehr geht nur über die Heizkurve. Der nächste Versuch kommt frühestens nach einem Tag.
  Bei Sonne (PV über 0,3 kW, bis vier Stunden danach) und nach dem Lüften wird nichts daraus gelernt.
- **Räume am Mindest-Stellwert sind nie Leitraum** der Heizkurven-Bewertung. Thea stand bei 21 % und führte zur
  falschen Empfehlung, den Vorlauf zu senken.
- **Versionsmeldung:** nach einem Neustart erscheint kein alter Hinweis auf 0.6.10 mehr.

## Stellplan gemeinsam prüfen, ruhigeres Panel, ehrlichere Kennzahlen (0.6.13)

Aus einer Durchsicht von Code und Protokoll (Stand 27.12.2026). Im Haus hat keiner der Fehler bisher ausgelöst:
die Durchflussgrenze wurde in sieben Tagen nie erreicht, die Tageszeilen waren vollständig.

**Regelung**

- **Durchfluss für den ganzen Schritt prüfen.** Bisher wurde jedes Ventil einzeln gegen die Grenze für den
  Gesamtdurchfluss geprüft. Drosselten mehrere Kreise eines Raums im selben Schritt, rechnete jeder mit derselben
  Reserve, und zusammen konnten sie unter die Grenze fallen. Jetzt teilen sich alle Drosselungen eines Schritts die
  Reserve und werden im gleichen Verhältnis zurückgenommen. Das gilt auch für Tastschritte (Start, zweite Stufe,
  Rückweg), das Ende eines Lernlaufs und den Rückweg nach „Weiter öffnen“.
- **Eine Öffnung zählt erst, wenn der Aktor sie meldet.** Gesendet, aber noch nicht bestätigt, ist keine Reserve.
- **Tageszeile immer vollständig.** Legte ein Stellschritt die Tageszeile eines Raums an, fehlte ein Zähler. Die nächste
  Messung im Heizbetrieb brach dann ab, und die Automatik lief bis Mitternacht nicht mehr.
- **Fensterkontakt ohne Zustand ist kein geschlossenes Fenster.** Meldet ein Kontakt länger als 10 Minuten nichts,
  steht das einmal im Protokoll, im Panel und im Export (`?` in `<raum>_fenster`). Die Automatik wartet nicht
  darauf: Lüften wird dann am Temperaturabfall erkannt. Ein bestätigt offenes Fenster hat immer Vorrang.
- **Kontakte gelten für die ganze Zone.** Ein Kontakt, der nur an der Diele eingetragen war, wurde für die offene
  Zone Wohnzimmer/Diele nie ausgewertet.
- **Heizkurve: Soll von damals.** Der Rückblick über 24 Stunden rechnete mit der heutigen Wunschtemperatur. Nach
  22 → 21,5 °C war der Raum rückwirkend „0,5 K zu warm“. Jetzt zählt je Stunde das Soll, das damals galt, und die
  sechs Stunden nach einer Änderung zählen nicht mit.

**Kennzahlen und Export**

- **Tageszeile mit Zeit unter und über dem Regelband** und der längsten Kältephase. Ein Tagesmittel nahe 0 K
  verdeckt eine kalte Nacht. Unter dem Band heißt: mehr als die Toleranz unter Soll. Darüber: mehr als Toleranz
  + 0,2 K über Soll. Gezählt wird rund um die Uhr, außer beim Lüften.
- **Neue Spalten** am Ende: `grenze_durchfluss` (eingestellte Grenze in %) und `durchfluss_bestaetigt` (der
  Gesamtdurchfluss, mit dem die Prüfung rechnet).

**Panel**

- Abfragen nur, solange das Panel zu sehen ist. Beim Zurückkehren kommen sofort aktuelle Werte. Die Heizung misst
  und regelt unabhängig davon weiter.
- Solange eine Anfrage läuft, startet keine zweite. Eine verspätete Antwort überschreibt nichts Neueres.
- Während einer offenen Eingabe wird nichts neu gezeichnet.
- Bleibt die Anzeige gleich, wird nichts ersetzt: Scrollposition und Animationen bleiben stehen. Das Stylesheet wird
  nur noch einmal eingelesen.

Tests: `python -m pytest` und `node --test tests/fbh-panel.test.cjs`.

## Verdichter mitzählen, alle Werte der Wärmepumpe, ehrlichere Kennlinien (0.6.14)

Grundlage ist die Entitäten-Liste aus Home Assistant vom 27.12.2026.

- **Verdichter.** Die Weishaupt meldet weder Verdichterstarts noch Betriebsstunden, und ihre eigenen Werte kommen nur
  alle fünf Minuten. Die App zählt deshalb über den Stromzähler der Heizung (`sensor.heizung_gesamtleistung`), sobald
  er sich ändert: ab 300 W läuft der Verdichter, bis 200 W steht er. In drei Wochen Protokoll lag keine einzige
  Messung dazwischen (läuft ab 450 W, steht bei 38–111 W). Weniger als 60 Sekunden unter der Schwelle gelten als
  Messfehler. Jeden Tag eine Zeile: Starts, Laufzeit, kürzester Lauf, Abtauungen. Im Export: `verdichter`,
  `verdichter_starts_heute`, `verdichter_laufzeit_heute` (Minuten).
- **Alles, was die Wärmepumpe meldet, steht im Export.** Neu: die Einstellung der Heizkurve (`heizkennlinie`,
  `wp_raumsoll`, `wp_raumsoll_normal`, `wp_raumsoll_absenk`, `wp_sommer_winter`), `wp_vorlauf`, `wp_sauggas`,
  `wp_luftansaug`, Wärme getrennt nach Heizen und Warmwasser, `az_monat`, `heizung_kwh_heute`, Sollwerte von Pumpe und
  Volumenstrom, SG-Ready, Heizstab (Status, Schaltspiele, Stunden), Betriebsanzeige, Störmeldung, Fehler, Warnung,
  Betriebsarten. Einen gemessenen Volumenstrom gibt es nicht, nur den Sollwert.
- **Kontakte ohne Raum werden mitgeschrieben:** `kontakt_schlafbereich_elw`, `kontakt_terrasse`,
  `kontakt_haustuer`. Die Regelung beachtet sie nicht. Zuordnen lassen sie sich je Raum im Panel.
- **Kennlinie aus der Raumreaktion nur ab Modellgüte 0,5.** Vom 14. bis 27.12. wurden 21 Kennlinien bei Güte
  0,14 bis 0,37 übernommen und widersprachen sich von Tag zu Tag (Wohnzimmer „voll ab“ 40, dann 50 %, Thea 50, dann
  20 %, Wohnzimmer ELW 40, dann 30 %). Steht die Güte darunter, bleibt die bisherige Kennlinie, der Grund steht
  beim Ventil.
- **„Voll offen“ nie unter 50 %.** Gelernte Kennlinien nannten V2, V3, V4 und V7 schon bei 5 bis 31 % voll offen.
  Der Rücklauf zeigt das Drosseln dort nicht (V2: 23,5 °C bei 15 % wie bei 50 %), Räume und Wärmepumpe schon: über
  282 Heizstunden erklärt „voll ab 5 %“ die abgegebene Wärme am schlechtesten (R² 0,49), eine Wirkung, die bis 60 bis
  100 % weiter steigt, am besten (0,59 bis 0,62). Folge bisher: Thea 0,2 K zu kalt, V7 bei 21 %, die App meldete „voll
  offen“ und wartete zwei Stunden auf den Versuch. Jetzt nennt keine gelernte Kennlinie ein Ventil unter 50 % voll
  offen. Gespeicherte Kennlinien werden beim ersten Start einmal angehoben (Eintrag „Kennlinie“). Grundstellung und
  Haltepunkte werden dabei umgerechnet, sie meinen danach dieselben Stellwerte wie vorher; am Update selbst bewegt
  sich kein Ventil. Bis 50 % öffnet die normale Automatik, darüber entscheidet weiter „Weiter öffnen“ am Raum. Ein
  Lernlauf über den Rücklauf liefert damit meist keine Kennlinie mehr, der Grund steht beim Ventil. Der geschätzte
  Gesamtdurchfluss liest sich dadurch etwa 6 Punkte niedriger (27.12.: 59 → 53 %).
- **Kennzahlen können die Automatik nicht mehr anhalten.** Tageszeile und Verdichter-Statistik laufen abgesichert.

## Lernen mit Beweis, Bilanz, ehrlichere Heizkurven-Bewertung (0.7.0)

Grundlage sind alle Protokolle vom 6. bis 28.12.2026. Ziel: Die App entscheidet aus gelernten Werten, aber nur aus
solchen, die sich an neuen Daten bewährt haben.

**Was die Daten gezeigt haben**

- Das Raummodell (Temperaturänderung je Stunde) war nach drei Wochen in keinem Raum brauchbar: Güte 0,03 bis 0,19,
  nötig 0,25. Die Fühler lösen 0,1 K auf, die Änderung je Stunde ist meist 0 oder 0,1 K. Die Automatik regelte
  deshalb überall mit festen Zahlen.
- Kennlinien aus dem Rücklauf wurden ohne Prüfung übernommen: 37 neue in sieben Tagen. Geprüft an der Wärmeleistung
  der Wärmepumpe erklären sie nichts (Güte 0,26, genauso viel wie ganz ohne Ventile). Eine gemeinsame gerade
  Kennlinie von 0 bis 70 % erklärt 55 %, auf Stunden, die sie beim Rechnen nicht gesehen hat.
- Die Regelung machte viele kleine Schritte. Was ein Schritt im Raum bewirkt hat, hat sie nie nachgesehen.

**Neu: der Lernkern (`learn.py`, `learn_ha.py`)**

Jeder gelernte Wert sagt vorher, was passiert, und wird danach mit dem verglichen, was ohne ihn angenommen worden
wäre. Erst nach 20 Prüfungen über mindestens drei Tage und mit mindestens 10 % weniger Fehler entscheidet er mit.
Wird er auf den letzten 20 Prüfungen schlechter, fällt er zurück. Beides steht mit Zeit im Protokoll (Art
„Lernen“), der Stand unter „Mehr“.

- **Raumantwort.** Jeder Stellschritt wird drei Stunden später geprüft: Wie weit liegt der Raum neben dem, was sein
  Trend vorher erwarten ließ? Daraus lernt die App je Raum, wie viel Kelvin zehn Punkte Öffnung bringen und nach wie
  vielen Stunden (3, 6, 9 oder 12) ein Schritt ganz im Raum ist. Überlappende Schritte werden mitgerechnet, Lüften
  und Warmwasser zählen nicht. Hat sich die Antwort bewährt, bestimmt sie die Schrittgröße (zwischen halb und
  doppelt so groß wie die feste Zahl) und den Abstand zwischen zwei Drosselschritten (2 bis 4 Stunden). Öffnen bei
  zu kaltem Raum wartet nie länger als bisher. Probelauf auf den vorhandenen Daten: Das Wohnzimmer hätte am 26.12.
  bestanden (0,53 K je 10 Punkte, 9 Stunden, 21 % genauer als der Trend allein), die anderen Räume noch nicht.
  Jede Prüfung steht in der Protokoll-Datei (Art „Prüfung“), nicht im Protokoll der App.
- **Kennlinie aus der Wärmemenge.** Einmal am Tag rechnet die App, welche Kennlinie die Wärmeleistung auf
  ausgelassenen Zeitblöcken am besten erklärt (54 Formen, für alle Ventile gleich). Braucht 150 Heizstunden ohne
  Warmwasser über sieben Tage, die Stundenwerte dafür gibt es erst ab dieser Version. Ist die beste Kennlinie um
  0,03 Güte besser als die bisherigen, gilt sie für alle Ventile mit Stellantrieb. Liegen mehrere Formen gleichauf,
  gewinnt die einfachste. Grundstellungen und Haltepunkte werden umgerechnet, durch den Wechsel bewegt sich kein
  Ventil. Danach ersetzt der Rücklauf die Kennlinie nicht mehr, der Raumversuch („Weiter öffnen“) darf „voll offen“
  weiter nach oben schieben. Der geschätzte Gesamtdurchfluss liest sich nach dem Wechsel niedriger, die eingestellte
  Grenze bleibt: im Zweifel wird dann weniger gedrosselt.
- **Faktor je Raum** und **Haltepunkt nach Wetter** (mit Sonne) werden gelernt und geprüft, entscheiden in dieser
  Version aber noch nichts. Auf den vorhandenen Daten sind beide nicht besser als das Einfache: der Faktor je Raum
  erklärt neue Stunden schlechter (0,48 statt 0,55), der Haltepunkt trifft nicht genauer als der Mittelwert.

**Neu: Reiter „Bilanz“**

- „Aus Strom wird Wärme“: Strom der Heizung, Arbeitszahl, Wärme (Heizen und Warmwasser) und was die Wärmepumpe
  aus der Luft holt.
- „Woher kommt der Strom“: Anteil vom Dach (PV direkt oder aus dem Akku) und aus dem Netz, als Ring und als Verlauf.
- Umschalter 1d (heute bis jetzt, je Stunde), 7d und 30d (je Tag).
- Die App sammelt die Stundenwerte selbst und hebt 35 Tage auf. Strom aus `sensor.heizung_gesamtverbrauch`, Wärme aus
  dem Tageszähler der Weishaupt, Netzanteil je Messpunkt aus `sensor.import_power` / `sensor.load_power`. Fehlt der
  Netzanteil länger als 15 Minuten, zählt der Strom als Netz. Der Reiter füllt sich ab der Installation
  (ab 0.7.1 kommen die Tage davor aus der Statistik von Home Assistant, siehe unten).

**Heizkurven-Bewertung**

- Am 28.12. riet die App „Vorlauf 3,0 K senken“, weil das Wohnzimmer nach einem Sonnentag 24 Stunden gedrosselt war.
  Gehalten hat der Raum davor und danach nur voll offen. Jetzt zählt, was ein Raum laut gelernter Grundstellung
  braucht, nicht nur das Mittel des letzten Tages.
- War in vier der letzten sechs Stunden ein Raum zu kalt, obwohl seine Ventile (fast) voll offen waren, wird nie
  „senken“ geraten.
- Je Empfehlung höchstens 1 K, in beide Richtungen.

**Protokoll**

Neue Spalten am Ende: `netz_bezug`, `haus_leistung`, `netz_einspeisung`, `strom_zaehler`, `netzanteil`,
`bilanz_strom_heute`, `bilanz_netz_heute`, `bilanz_waerme_heute`, je Raum Öffnung, gelernte Antwort, Antwortzeit,
Prüfungen und Fehler mit und ohne Lerner, dazu der Stand der Kennlinie aus der Wärmemenge (`wm_…`). Stundenwerte
bleiben 20 statt 10 Tage im Speicher.

**Nichts davon kann die Automatik anhalten:** Bilanz und Lernkern laufen abgesichert neben ihr her.

## Bilanz mit den Tagen vor der Installation (0.7.1)

In 0.7.0 begann der Reiter „Bilanz“ bei null und füllte sich erst ab der Installation. Home Assistant führt für die
Sensoren der Bilanz aber selbst eine Langzeitstatistik mit Stundenwerten. Die holt die App jetzt einmalig nach.

- Beim ersten Start nach dem Update liest die App die Stundenwerte der letzten 30 Tage aus der Statistik von
  Home Assistant: Strom aus `sensor.heizung_gesamtverbrauch` (Ersatz: `sensor.heizung_verbrauch_tag`), Wärme aus
  `sensor.wh_statistik_evoblock_gesamt_energie_heute`, Netzanteil aus `sensor.import_power` / `sensor.load_power`.
- Gefüllt werden nur die Stunden, bevor die App selbst gezählt hat. Selbst gezählte Stunden bleiben. Einzige
  Ausnahme ist die erste eigene Stunde: sie wurde nur ab dem Moment der Installation gezählt und zeigt jetzt die
  ganze Stunde, wenn die Statistik dort mehr Strom ausweist.
- Der Netzanteil der alten Stunden ist das Stundenmittel Netzbezug / Hausverbrauch, also gröber als die
  5-Minuten-Werte ab der Installation. Fehlt er in der Statistik, zählt der Strom als Netz; wie viele kWh das
  betrifft, steht im Protokoll.
- Der Wärmezähler der Weishaupt zählt nur ganze kWh. Tageswerte stimmen, einzelne alte Stunden sind grob.
- Sprünge, die größer sind als die Heizung in der Zeit ziehen kann, zählen nicht (wie im laufenden Betrieb).
- Im Protokoll steht ein Eintrag „System“: wie viele Stunden übernommen wurden, ab wann, und die Summen für Strom
  und Wärme. Steht in der Statistik nichts Älteres, sagt der Eintrag das.
- Ist die Statistik nicht lesbar, versucht es die App fünfmal im Abstand von 30 Minuten und zählt dann ab der
  Installation weiter. Die Automatik läuft dabei unberührt.

## Vorgeschichte für die Lerner, Haltestellung je Raum, Hausnetz in der Bilanz (0.7.2)

Auswertung bis 31.12.: Wohnzimmer und Einliegerwohnung pendelten im Tagestakt. Das Wohnzimmer hielt nachts bei offenen
Ventilen 22,0 bis 22,1 °C und stieg tags auf 22,8 °C. Die App drosselte dagegen bis zum Abend von 100 auf 13 %
Wirkung; die Wirkung kam Stunden später an, als das Hoch vorbei war, und nachts holte der Abfang alles zurück. In der
ELW ging es nach +0,5 K Wunschtemperatur bis 90 % auf (+1,1 K), dann bis 17 % zu (−0,4 K). Dazu lernten die Lerner aus
0.7.0 erst seit dem Update, obwohl das Protokoll Wochen an Messwerten hält.

**Die Lerner nehmen die Vorgeschichte aus dem Protokoll**

- Einmalig nach dem Update liest die App ihr eigenes Protokoll (in einem Hintergrund-Thread) und trägt nach:
  Wärmeleistung, Weiche, Wunschtemperatur und Wirkung je Ventil für jede Stunde; alle Stellschritte je Raum mit dem,
  was der Raum drei Stunden danach gemacht hat; ruhige Sechs-Stunden-Blöcke als Haltepunkte.
- Geprüft wird wie im Betrieb: jede Vorhersage an dem, was danach kam. Nichts wird scharf, das sich nicht an neuen
  Daten bewährt hat.
- Nachgerechnet auf den Exporten vom 6. bis 31.12.: Die Kennlinie aus der Wärmemenge entscheidet sofort (statt
  nach etwa zwei Wochen eigener Stunden), die Raumantwort ist für Wohnzimmer ELW und Bad ELW bewährt.
- Eintrag „Lernen“ im Protokoll: wie viele Stunden und Stellschritte übernommen wurden. Ist das Protokoll nicht
  lesbar, versucht es die App dreimal im Abstand von 30 Minuten und lernt dann im Betrieb weiter.

**Kennlinie aus der Wärmemenge**

- Die Form unterhalb von „voll offen“ trennen die Daten nicht: auf 368 Heizstunden lagen bauchig (0,51), gerade
  (0,49) und gewölbt (0,53) so dicht beieinander, dass mit jeder Woche eine andere vorn war. Sicher zeigen sie nur,
  dass über 60 bis 70 % Stellwert keine Wärme mehr dazukommt. Deshalb gilt jetzt eine Gerade, solange sie nicht klar
  schlechter erklärt, und unter gleich guten Geraden die mit dem späteren „voll offen“.
- Was einmal gilt, weicht nur einer klar besseren Kennlinie. Sonst würde die App zwischen gleich guten Formen wechseln.
- „Voll erst ab“ aus den Raumversuchen (Stand 1.1.: ELW 80 bis 85 %, Bad ELW 90 %, Thea 100 %) entfällt beim Wechsel,
  wenn die Wärmemenge darüber nichts zeigt. Kein Ventil bewegt sich durch den Wechsel.
- Gegenprobe am Rücklauf (Protokoll bis 1.1., je Stellschritt die Stunde davor gegen die Stunde danach): zwischen 45
  und 60 % Stellwert rückt der Rücklauf mit jedem Schritt näher an den Vorlauf (19 Schritte), über 70 % nicht mehr
  (45 Schritte). Zwei Messungen des Hauses sagen dasselbe: voll offen ist bei etwa 70 %.
- Geprüft und verworfen: den Beweis aus dem Raumversuch dort zu behalten, wo ein Raum alles braucht. Am Raummodell
  nahm die gestreckte Kennlinie einem Raum mit mehreren Kreisen Wärme (Tief 0,29 statt 0,11 K unter Soll): der
  Stellplan verteilt dann Öffnung in einen Bereich, in dem kein Wasser mehr dazukommt. Bleibt ein Raum mit voll
  offenen Ventilen zu kalt, öffnet „Weiter öffnen“ wie bisher und prüft neu, mit den strengeren Regeln unten.

**Keine Tastschritte mehr, wenn die gemeinsame Kennlinie gilt**

- Tastschritte (5 Punkte auf und ab, je 90 Minuten) liefern Stufen für die Kennlinie je Ventil aus dem Rücklauf. Gilt
  die Kennlinie aus der Wärmemenge, lernt daraus niemand mehr. Trotzdem galt dann kein Ventil mehr als fertig gelernt.
- Gefunden in der Nachrechnung des Updates (Speicher von 0.7.1, Stand 1.1.): die App hätte Thea, den kältesten Raum,
  drei Stunden lang auf 65 und 60 % gedrosselt.
- Jetzt: kein Tastschritt, solange die gemeinsame Kennlinie gilt, und keiner, bevor die Vorgeschichte übernommen ist.
  Ein laufender endet sofort, die Ventile gehen auf ihre Stellwerte zurück.

**Haltestellung je Raum**

Die Stellung, mit der ein Raum sein Soll hält, rechnet die App aus allen Tagen selbst. Sie ist das Ziel der Ventile
in beide Richtungen.

- Jeder Tag (Mittag bis Mittag) liefert einen Messpunkt: wie weit die Ventile in den Stunden vor dem Tagestief offen
  waren und wo das Tief lag. Das Tief ist das kühlste Mittel über drei Stunden am Stück. Stunden mit Lüften und die
  zwei danach zählen nicht: in der ELW lag das Tief sonst oft mittags, nach dem Lüften.
- Daraus wird die Öffnung, bei der das Tief am Soll gelegen hätte. Die Haltestellung ist der Median der letzten drei
  Tage. „Öffnung“ ist der Stellwert der Ventile eines Raums, nach Auslegungs-Durchfluss gewichtet und nur bis „voll
  offen“ der Kennlinie gezählt.
- Ein Tag zählt mit der Hälfte seiner Abweichung. Wie stark ein Raum auf die Ventile reagiert, ist nur grob bekannt.
  Mit dem vollen Wert schaukelt sich die Rechnung auf, sobald er doppelt so stark reagiert wie angenommen; mit der
  Hälfte kommt sie auch dann zur Ruhe (als Test im Paket). Gerechnet wird mit 0,4 K je 10 Punkte Öffnung oder der
  gelernten Raumantwort, wenn die stärker ist.
- Andere Wunschtemperatur als an den Tagen: nach oben 4 Punkte je 0,1 K (so viel haben Thea von 20 auf 21 °C und die
  ELW von 21,5 auf 22 °C gebraucht), nach unten mit der Raumantwort (2,5 Punkte je 0,1 K). Die Ventile folgen einer
  neuen Wunschtemperatur damit sofort.
- Umgerechnet ist angenommen, nicht gemessen. Solange die Mehrzahl der drei Tage umgerechnet ist, steht in der Anzeige
  „vom alten Soll umgerechnet“ dabei, und die Ventile gehen nicht von oben zurück, bis an der neuen Wunschtemperatur
  gemessen ist (die letzten 24 Stunden oder zwei der drei Tage). Die feste Zahl war in zwei von drei Fällen im Haus
  zu klein: Bad ELW am 30.12. (umgerechnet 54 %, die Tage danach sagten 73 und 74 %; am Tag darauf lag der Raum mit
  90 % noch 0,5 K unter Soll) und Thea am 31.12. (60 und 64 %, danach 72 bis 74 %). Untergrenze und Nachladen gelten
  auch umgerechnet, sie wirken zur warmen Seite. Über Soll drosselt in dieser Zeit die normale Regelung, nicht tiefer
  als die Untergrenze.
- Die letzten 24 Stunden korrigieren das Ziel sofort, mit der Hälfte des Unterschieds: lag ihr Tief unter Soll, mehr
  Öffnung (höchstens für 0,5 K), lag es darüber, weniger. Von einem Hoch über +0,7 K zählt der Teil darüber sofort,
  ebenfalls zur Hälfte.
- Stehen die Ventile mehr als einen Punkt unter dem Ziel, öffnen sie wieder dorthin. Fehlen nur ein, zwei Punkte,
  fährt das Ventil den kleinsten Schritt (3 Punkte): in der Nachrechnung blieb der Raum sonst auf Dauer 0,1 K unter
  Soll.
- Stehen sie mehr als drei Punkte darüber und der Raum ist am Soll (nach Aufheizen oder Lüften; nach einer neuen
  Wunschtemperatur erst, wenn an ihr gemessen ist), gehen sie zurück: höchstens 10 Punkte je Schritt, frühestens alle
  60 Minuten, nicht solange der Raum fällt. Und nie unter das, was die letzten 24 Stunden voll gerechnet verlangen.
  Im Protokoll steht „Haltestellung“ mit den Zahlen dahinter.
- Der Abfang („zu kalt und gedrosselt“) und das Öffnen nach erkanntem Lüften springen auf die Haltestellung, nicht
  mehr auf die zuletzt ruhige Stellung. Die stammte oft aus dem Aufheizen (30.12. Wohnzimmer zurück auf 100 %).
- Ändert sich „voll offen“ einer Kennlinie oder die gelernte Antwortzeit, werden die Tage aus den Stundenwerten neu
  gerechnet.
- Die Formel mit Vorlauf und Außentemperatur (Öffnung = Faktor × (Soll − außen) / (Weiche − Soll)) rechnet mit und
  wird an jedem neuen Tag geprüft. Sie entscheidet erst, wenn sie auf mindestens 20 Tagen im Mittel 10 % genauer
  war als der Median. Bis zum 31.12. gibt es dafür zu wenige Tage (8 bis 13 je Raum).
- Unter Soll bleibt alles wie bisher: schnell öffnen, Wächter, „Weiter öffnen“.

Aus dem Protokoll bis 1.1. gerechnet (voll offen bei 70 %): Wohnzimmer 50 %, ELW 44 %, Thea und Bad ELW über voll
offen. Küche, Büro, Badezimmer und Diele OG liegen unter ihrem Mindest-Stellwert: sie bleiben auch ganz gedrosselt
über Soll. Genauer als etwa ±0,3 K sagt die Stellung das Tagestief nicht vorher (Besuch, Fenster, Sonne,
Nachbarräume); deshalb der Median und die Korrektur aus den letzten 24 Stunden.

Nachrechnung an einem Raummodell (träger Raum wie die ELW, 14 Tage, mit Vorgeschichte, Toleranz 0,1 K wie im Haus;
nicht im Haus gemessen). Je Ablauf: Zeit mehr als 0,15 K unter Soll · Zeit mehr als 0,5 K über Soll · Ventilweg je
Tag.

| Ablauf | 0.7.1 | 0.7.2 |
|---|---|---|
| Wunschtemperatur +0,5 K, Wetterwechsel, Lüften, Besuch | 4 % · 4 % · 21 Punkte | 2 % · 0 % · 5 Punkte |
| Jeden Tag lüften, eine Nacht Fenster auf Kipp | 1 % · 1 % · 55 Punkte | 2 % · 0 % · 36 Punkte |
| Start mit Ventilen bei 90 % nach dem Aufheizen | 0 % · 6 % · 11 Punkte | 0 % · 0 % · 0 Punkte |
| Schwach reagierender Raum wie Thea, Wunschtemperatur +1 K | 4 % · 0 % · 9 Punkte | 4 % · 0 % · 9 Punkte |
| Stark reagierender Raum, sonst wie die erste Zeile | 6 % · 4 % · 19 Punkte | 2 % · 14 % · 11 Punkte |

Die erste Ausgabe dieser Version nannte hier 22 % gegen 1 % unter Soll. Das war mit Toleranz 0,3 K gerechnet. Im Haus
steht sie auf 0,1 K, damit regelt schon 0.7.1 enger und der Abstand ist kleiner. Was bleibt: weniger Zeit unter Soll
und deutlich weniger Ventilweg.

Bekannte Grenze (letzte Zeile): Nach dem Anheben der Wunschtemperatur ist ein Raum, der stärker reagiert als Thea und
die ELW, zwei bis drei Tage bis 0,7 K zu warm, bis die Tage beim neuen Soll da sind.

**Drosseln nach dem Tagestief**

Gilt, solange ein Raum noch keine Haltestellung hat (die ersten drei Tage, fremdbeheizte Räume).

- Ein Hoch, das am kühlsten Punkt der letzten 24 Stunden wieder weg war, ist Tagesgang (Sonne, Kochen, Bewohner).
  Dagegen zu drosseln wirkt erst, wenn der Raum die Wärme wieder braucht.
- Die Ventile eines Raums halten deshalb ihre mittlere Öffnung des letzten Tages, verschoben um das Tagestief:
  War der Raum auch am kühlsten Punkt zu warm, wird dieser Überschuss weggenommen. Lag er dort unter Soll, bleiben
  die Ventile etwas weiter offen. Der Teil eines Hochs über +0,7 K wird sofort gedrosselt.
- Aus Kelvin wird Öffnung mit der Raumantwort: bewährt je Raum gelernt (ELW 0,28 K je 10 Punkte), sonst 0,4 K je
  10 Punkte.
- Stehen Ventile tiefer als diese Grenze, öffnen sie wieder („Tagesgang“ im Protokoll), frühestens 60 Minuten nach
  dem letzten Schritt. So lädt der Boden nach, bevor der Raum unter Soll fällt.
- Nach einem Aufheizen (Ventile lange weit über der Haltestellung) zählt die Haltestellung, nicht das Mittel.
- Unter Soll bleibt alles wie bisher: schnell öffnen, Abfang, Wächter.

**„Weiter öffnen“ wartet auf den Raum**

- Am 29.12. begann der Versuch über die Kennlinie hinaus zwei Stunden nach einem großen Öffnungsschritt. Der Raum
  stieg danach wegen dieses Schritts, und die App lernte daraus „voll erst ab 90 %“.
- Der Versuch beginnt jetzt erst, wenn der letzte Schritt ganz im Raum angekommen ist (gelernte Antwortzeit, sonst
  6 Stunden) und der Raum nicht mehr steigt. Was der Raum vorher schon an Anstieg hatte, zählt nicht als Wirkung.

**Raummodell nur noch mit Beweis**

- Das Raummodell (Modus „Modell“) wurde bisher scharf, sobald es die Stunden gut erklärte, an die es angepasst war.
  Im Haus ist es das nie geworden (Güte 0,03 bis 0,19). In einer Nachrechnung hielt es aber einen Raum zwei Tage
  4 K zu warm fest. Es entscheidet jetzt nur, wenn es auch Stunden erklärt, die es beim Anpassen nicht gesehen hat,
  und nie, wenn es einen klar daneben liegenden Raum nicht Richtung Soll stellt. Dann entscheidet der Trend.

**Protokoll**

Neue Spalten am Ende, je Raum: `…_antwort_schritte`, `…_tief24`, `…_oeffnung24`, `…_drossel_frei`, `…_drossel_grenze`,
`…_haltestellung`, `…_halt_tage`, `…_halt_median`, `…_halt_formel`, `…_halt_formel_aktiv`, `…_halt_geprueft`,
`…_halt_24h` (was die letzten 24 Stunden verlangen), `…_halt_tief`, `…_halt_ziel`, `…_halt_rueck` (Ziel nach dem
Aufheizen), `…_halt_am_soll` (wie viele der drei Tage an der Wunschtemperatur von jetzt gemessen sind),
`…_halt_rueck_frei` (1: die Ventile dürfen von oben zurück), dazu `vorgeschichte` und für das Hausnetz
`hausnetz_nicht_kalt`, `hausnetz_nicht_warm`, `hausnetz_schritte` (heute bis jetzt). Hat eine sehr alte Protokolldatei
ihre Spalten an anderer Stelle, wandert beim neuen Kopf jeder Wert unter seinen Namen (bisher wurde nur die Kopfzeile
ersetzt).

**Anzeige**

Unter „Mehr“ steht bei „Lernen“ je Raum die berechnete Haltestellung, die Öffnung von jetzt und das Tagestief. Liegt
die Haltestellung unter dem Mindest-Stellwert oder über „voll offen“, steht das dort, ebenso „vom alten Soll
umgerechnet“.

**Update von 0.7.1 nachgerechnet**

Mit dem Speicher, den 0.7.1 selbst schreibt (Stand 1.1. 17:15, Toleranz 0,1 K), und dem Protokoll seit 6.12.:

- Kein Fehler, in den ersten 15 Minuten bewegt sich kein Ventil, kein Tastschritt.
- Nichts beginnt bei null: 479 Stunden mit Wärmeleistung und 200 Stellschritte übernommen, die Kennlinie aus der
  Wärmemenge entscheidet sofort (gerade von 0 bis 70 %), die Raumantwort ist für ELW und Bad ELW bewährt, die
  Haltestellung steht für acht Räume. Die Stellwerte bleiben, Grundstellungen und Haltepunkte sind auf die neue
  Kennlinie umgerechnet.
- Was entfällt: die Kennlinien je Ventil aus dem Rücklauf (sie erklären die Wärmeleistung zu 41 %, die gemeinsame zu
  60 %) und „voll erst ab“ über 70 %.
- Erste Schritte in acht Stunden: Wohnzimmer von 53 auf 49 % Öffnung, ELW in drei Schritten von 67 auf 50 % (Raum
  1,1 K über Soll, nicht tiefer als 46 %). Thea und Bad ELW bleiben voll offen, die übrigen am Mindest-Stellwert.
- Auch für die Stände 30.12. 18:00, 31.12. 10:30 und 1.1. 07:00 gerechnet: ohne Fehler, ohne Ventilbewegung beim
  Start. Am 30.12. bleibt V5 (Bad ELW) bei 90 %, am 31.12. V7 (Thea) bei 80 %: dort ist die Haltestellung noch
  umgerechnet.

**Hausnetz oben im Reiter Bilanz**

Ganz oben im Reiter „Bilanz“ steht ein Netz mit sechs Achsen, außen ist besser. Die beiden Karten darunter bleiben,
wie sie waren. Die Fläche zeigt den gewählten Zeitraum (1d, 7d, 30d), die gestrichelte Linie den Vergleich: bei 1d die
sieben Tage, sonst heute. Tippen auf eine Achse erklärt sie darunter mit Wert, Skala, allen drei Zeiträumen und einem
Satz aus den gezählten Werten. Beim Wechsel des Zeitraums wandert die Fläche in 450 ms zu den neuen Werten; ist
Bewegung im System abgeschaltet, steht sie sofort.

| Achse | Wert | Mitte | außen |
|---|---|---|---|
| Arbeitszahl | kWh Wärme je kWh Strom | 2 | 7 |
| Vom Dach | Anteil des Heizstroms vom Dach | 0 % | 100 % |
| Nie zu kalt | Anteil der Raumstunden nicht unter Soll − Toleranz | 0 % | 100 % |
| Nicht zu warm | Anteil der Raumstunden nicht über Soll + Toleranz + 0,2 K | 0 % | 100 % |
| Ventilruhe | Stellschritte der Automatik je Tag, alle Räume | 60 | 0 |
| Wenig Takten | Verdichterstarts je Tag | 26 | 2 |

- Gezählt wird, was die App für ihre Tageszeilen („Kennzahl“) ohnehin zählt: je Raum die Messpunkte mit Automatik,
  ohne Lüften und Pause. Mitgeheizte Räume (im Haus Schlafzimmer und Diele OG) zählen bei „kalt“ und „warm“ nicht,
  ihre Stellschritte schon.
- „heute“ ist der Stand bis jetzt. Über mehrere Tage stehen Stellschritte und Starts je Tag; der laufende Tag zählt
  dabei als der Teil eines Tages, der schon vorbei ist.
- „Nicht zu warm“ zählt auch, wenn Sonne oder Kochen den Raum über Soll heben. Die Achse sagt, wie oft es wärmer war
  als gewünscht, nicht warum.
- Der Satz zur Arbeitszahl nennt das Mittel der Außentemperatur im Zeitraum, damit zwei Zeiträume vergleichbar sind.
- Die Tage vor dem Update zählt die App einmalig aus ihrem Protokoll nach (Hintergrund-Thread, mit der Toleranz von
  heute). Selbst gezählte Tage bleiben. Im Protokoll steht dazu ein Eintrag „System“. Ist die Datei nicht lesbar,
  versucht es die App dreimal im Abstand von 30 Minuten, danach zählt das Netz ab jetzt.
- Geprüft gegen die Tageszeilen, die die App im Haus selbst geschrieben hat: Stellschritte gleich an allen 171
  Raumtagen vom 13. bis 31.12., Minuten unter und über dem Regelband gleich an allen 36 Raumtagen, seit sie gezählt
  werden (28. bis 31.12.), Verdichterstarts gleich an allen 5 Tagen.
- Stand 1.1. 17:15 aus dem Protokoll: heute nie zu kalt 95 %, nicht zu warm 33 % (am längsten über Soll: Büro Fia,
  Küche, Badezimmer), 21 Stellschritte, 12 Verdichterstarts. Sieben Tage: 90 % und 40 %, 21 Stellschritte und
  3,7 Starts je Tag. Den Verdichter zählt die App erst seit 27.12. (0.6.14), ältere Tage haben dort keinen Wert.
- Tageswerte bleiben 35 Tage im Speicher, wie die Stunden der Bilanz.
- Ein Fehler im Netz nimmt weder die Karten darunter noch das Protokoll noch die Regelung mit.

**Offen, nicht in dieser Version:** Küche, Büro und Badezimmer stehen am Mindest-Stellwert und sind trotzdem über
Soll (ihre Haltestellung liegt darunter); Thea und Bad ELW sind voll offen und knapp unter Soll (Heizkurve am Anschlag).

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
