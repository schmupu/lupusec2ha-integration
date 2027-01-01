# Plan: native Integration `lupusec2ha`

Freigegeben am 24.12.2026. Status: Etappen 0 bis 6 freigegeben. Schalter, Licht,
Thermostat und IR-Tasten sind an der echten Anlage getestet. Der Rollladen ist
an der echten Anlage getestet (auf, zu, Stopp, Position). Umzug und Rückweg sind auf der VM an der echten
Anlage gelungen. Alarm mit Code und Nuki (verriegeln, entriegeln, Tür öffnen) sind an der
echten Anlage getestet. Als Nächstes wird der Umzug im produktiven HA vorbereitet.

Ziel ist eine Home-Assistant-Integration (Python, `custom_component`, Verteilung über
HACS), die direkt mit der Lupusec-Zentrale spricht und das Add-on `lupusec2ha` ablöst.
Bestehende Entitäten sollen dabei erhalten bleiben, damit Automationen weiterlaufen.

Grundlage: Add-on 0.5.3 (Commit `6f126b9`) und der Quellcode von Home Assistant
2026.12.3. Die Umzugsmechanik wurde vorab mit simuliertem MQTT und Test-Entitäten gegen HA
2026.10.4 und 2026.12.3 geprüft (`tests/feasibility/`), der fertige Umzug mit
`tests/test_migration.py`.

## 1. Entscheidungen

| Entscheidung | Begründung |
|---|---|
| Add-on als fachliche Vorlage, Neuschrift in Python | Endpunkte, Gerätetypen und Verhalten sind dort erprobt |
| Kein `lupupy` | kennt zu wenige Gerätetypen, arbeitet blockierend, spricht nur HTTP und wäre eine fremde Abhängigkeit |
| Eigener Client in `api/`, ohne HA-Importe | einzeln testbar, später als Paket auslagerbar |
| Gleiche `unique_id` wie das Add-on | Voraussetzung für den Umzug |
| Alarmzustand erst nach Meldung der Zentrale | Das Add-on zeigt `disarmed` schon vor der Antwort. Automationen könnten dadurch ein Schloss öffnen, obwohl das Unscharfschalten scheitert |
| `lock` und `alarm` nur nach Freigabe | sicherheitskritisch |
| Anzeigename „Lupusec Alarm System“, Domain bleibt `lupusec2ha` | verständlicher in HA und HACS; die Domain zu ändern bräche den Umzug |
| Alarm-Code nur als gesalzener Hash | der Code ist nirgends im Klartext gespeichert |

## 2. Architektur

```
custom_components/lupusec2ha/
  api/             Client, Parser, Gerätetypen, Befehle, Erwartungswerte (ohne HA-Importe)
  coordinator.py   Abfrage, Online-Status
  control.py       Reihenfolge und Zusammenfassen der Befehle
  alarm_code.py    Alarm-Code prüfen und sperren
  migration.py     Umzug vom Add-on
  homekit_ids.py   Nummern für Apple Home beim Umzug mitnehmen
  config_flow.py, entity.py, diagnostics.py, je Plattform eine Datei
  brand/, translations/ (de, en)
tests/   docs/   hacs.json
```

### API-Client

- `aiohttp`, eine Verbindung für Abfragen, bis zu vier für Befehle. Befehle
  desselben Geräts laufen nacheinander.
- Bricht die Verbindung bei einem Befehl ab, wird er einmal wiederholt.
- Token-Gültigkeit 60 s. Nach 401/403 wird es einmal neu geholt.
- Zeitlimit 5 s für Abfragen, 15 s für Befehle, 30 s für Nuki.
- Befehle verfallen nach 10 s Wartezeit, bei Nuki nach 20 s.
- Steuerzeichen in den JSON-Antworten werden vor dem Parsen entfernt.
- Bei HTTPS wird das selbstsignierte Zertifikat der Zentrale nicht geprüft, wie beim Add-on.
  Auch ältere Verschlüsselungsverfahren sind erlaubt, die Python sonst ablehnt.

### Config Flow und Optionen

- Einrichtung: IP, Port, HTTPS, Benutzer, Passwort. Dazu Neuanmeldung und Ändern der Adresse.
- Optionen: Abfrageintervall und freigegebene Steuerungen (Schalter, Licht, Rollladen,
  Thermostat, IR-Tasten ab Werk an, Nuki-Schloss und Alarm ab Werk aus). Ist der Alarm
  freigegeben, folgt die Frage nach dem Code, beim Schloss die nach dem Türkontakt.
- Die erste Zentrale erhält die Instanz `lupusec` wie beim Add-on, weitere `lupusec_2` usw.
  Die Instanz ist Teil der `unique_id`.

### Coordinator

- Schneller Zyklus standardmäßig 1 s, langsamer Zyklus 60 s (Thermostat-Offset, Nuki-Bridge).
- Nach drei Fehlern in Folge sind die Entitäten nicht verfügbar, dann Wartezeit bis 30 s.
- Lehnt die Zentrale die Anmeldung ab, fragt HA nach dem Passwort. Die Abfrage läuft
  trotzdem weiter und die Rückfrage verschwindet, sobald es wieder klappt. Die Zentrale
  lehnt nämlich gelegentlich auch gültige Anmeldungen ab.
- Nach Befehlen wird nach 1 s und 4 s nachgelesen, gezählt ab dem letzten Befehl. `async_request_refresh` bremst auf 10 s,
  `async_refresh` nicht. Es wartet einen laufenden Abruf ab und liest dann neu.
- Fehlt ein einzelnes Gerät in den Antworten, bleibt sein letzter Stand für zwei Abfragen
  stehen, danach ist es nicht verfügbar. Gelöscht wird es nie automatisch (das Add-on
  löscht nach 10 Minuten), der Nutzer kann es in HA selbst löschen.
- Erwartungswerte verhindern, dass Schalter nach einem Befehl kurz zurückspringen.
  Für Alarmzustände gibt es keine.

### Befehle und Erwartungswerte (Etappe 3)

Das Verhalten stammt aus dem Add-on, `tests/addon_controls.json` aus dessen Code:

- Der gewünschte Wert erscheint sofort und bleibt stehen, bis die Zentrale ihn nach dem
  Ende des Befehls meldet, höchstens 10 s (Helligkeit und Farbe 15 s).
- Während ein Befehl läuft, bleibt je Gerät nur der neueste wartende Wert übrig. „Aus“
  verwirft wartende Helligkeiten, „Ein“ direkt nach einer Helligkeit wird nicht gesendet.
- Scheitert ein Befehl, erscheint wieder der gemeldete Wert und HA zeigt einen Fehler.

Abweichung vom Add-on: Überholt ein Befehl einen noch nicht bestätigten mit anderem Wert,
gilt die volle Haltezeit. Sonst hält die Integration bei schnellem Ein-Aus den alten
Zustand für die Bestätigung und zeigt danach kurz „Ein“. Der Preis: Wer in diesen 10 bis
15 s zusätzlich von Hand schaltet, sieht das erst danach.

### Thermostat, Rollladen und IR (Etappe 4)

- **Thermostat:** Solltemperatur 4,5 bis 30 °C, Modus Aus, Heizen (manuell) oder
  Automatik, dazu der Temperatur-Offset als Zahl. Ein ausgeschalteter Thermostat wird vor
  dem Moduswechsel erst eingeschaltet. Wartende Moduswechsel werden deshalb nie
  übersprungen, wartende Solltemperaturen schon.
- **Offset:** steht in einem Formular, das sonst nur jede Minute gelesen wird. Nach einer
  Änderung wird es mit nachgelesen.
- **Rollladen:** Die Zentrale meldet die Position in Prozent, 0 ist zu und 100 offen (an der
  echten Anlage am 31.12.2026 festgestellt, das Add-on ging vom Gegenteil aus). Seit 0.9.2
  zeigt die Integration sie an und kann sie setzen, mit demselben Befehl wie die Helligkeit
  eines Dimmers (Vorlage: ioBroker.lupusec). Bis die Zentrale eine neue Position meldet,
  gilt das Ziel, höchstens 60 s. Nach „Stopp“ ist die Position so lange unbekannt,
  höchstens 10 s. Meldet ein Relais keine Position, gilt wie bisher der letzte Befehl. Anders
  als beim Add-on ersetzt ein neuer Befehl einen noch wartenden, damit „Stopp“ nicht hinter
  alten Fahrten ansteht.
- **Rechte:** Mit einem Benutzer der Zentrale ging der Thermostat, die IR-Tasten blieben aber
  ohne Fehlermeldung wirkungslos. Mit einem anderen Benutzer gingen sie. Die Antwort der
  Zentrale auf einen Befehl steht deshalb im Debug-Protokoll.
- **IR:** je Gerät der Fernbedienung ein HA-Gerät, je benannter Taste ein Button. Jeder
  Druck wird gesendet, alle Geräte einer Fernbedienung laufen nacheinander.

### Alarm (Etappe 6)

- Je Bereich eine Alarmanlage: abwesend, Nacht (Home 1), zu Hause (Home 2) und eigener
  Modus (Home 3). Meldet die Zentrale Alarm, hat „ausgelöst“ Vorrang.
- Bis 0.9.0 waren „Nacht“ und „zu Hause“ vertauscht, übernommen vom Add-on. Am Bedienteil
  der Zentrale ist Home 1 die Nacht. Seit 0.9.1 folgt die Integration dem Bedienteil. Das
  Add-on behält die alte Zuordnung, das ist bei einem Rückweg zu beachten.
- Angezeigt wird nur, was die Zentrale meldet. Erwartungswerte wirken baulich nicht auf die
  Zentrale selbst.
- **Bestätigung:** Der Dienst endet erst, wenn die Zentrale den Modus meldet. Bleibt das 10 s
  aus, meldet HA einen Fehler. Ein Skript „unscharf, dann Tür öffnen“ bricht dort also ab.
  An der echten Anlage kam jede Bestätigung in unter 0,7 s. Bei offenem
  Fenster lehnte die Zentrale „abwesend“ und den eigenen Modus ab, HA meldete den Fehler.
- Alle Befehle werden der Reihe nach gesendet, keiner wird übersprungen.
- **Code:** freiwillig, gilt dann für jede Änderung. Gespeichert wird nur ein gesalzener
  Hash (scrypt), neben dem Passwort und nicht in den Optionen, die Werkzeuge auslesen können.
  Fünf falsche Codes sperren beide Bereiche für 5 Minuten, auch für den richtigen Code. Ein
  fehlender Code zählt nicht. Ein Neustart hebt die Sperre auf.
- HA selbst zeichnet Aktionsaufrufe samt Code auf, sichtbar für Administratoren. Das gilt für
  jede Alarmanlage in HA und lässt sich von der Integration nicht verhindern.

### Nuki-Schloss (Etappe 6)

- Verriegeln, entriegeln und Tür öffnen, Letzteres auch als Taste. Der Sensor
  „Schlosszustand“ entfällt, solange das Schloss freigegeben ist.
- Die Zentrale antwortet erst nach der Fahrt (10 bis 14 s). So lange steht das Schloss auf
  „verriegelt gerade“ bzw. „entriegelt gerade“, danach bis zu 45 s auf dem Ergebnis, bis die
  Zentrale es meldet. Nach „Tür öffnen“ ist das „entriegelt“ (seit 0.9.3; vorher galt sofort
  der Wert der Zentrale, die dann noch rund 10 s „verriegelt“ meldete).
- Bestätigt die Bridge nicht, wird jede Sekunde wiederholt, höchstens 10 Mal und 30 s lang.
- **Türkontakt:** freiwillig je Schloss. Entriegelt und Tür offen ergibt „offen“. Mit Apple
  Home nicht zu empfehlen.

### Plattformen

`binary_sensor`, `sensor`, `switch`, `light`, `cover`, `climate`, `number`, `button`,
`lock`, `alarm_control_panel`.

Was nicht freigegeben ist, zeigen nur lesende Entitäten, wie beim Add-on ohne Steuerung. Jede
Entität erscheint mit ihrem ersten Wert. `tests/addon_entities.json` stammt aus dem Code
des Add-ons und ist der Sollwert für Entitäten und Werte.

## 3. Funktionsumfang

| Funktion | Add-on | Offizielle „lupusec“ | Neue Integration |
|---|---|---|---|
| Kontakte, Rauch, Wasser | ja | ja | ja |
| Bewegung, CO, Hitze, Glasbruch, Panik, Raum- und Lichtsensoren | ja | nein | ja |
| Schalter | ja | ja | ja, plus Leistung/Energie |
| Dimmer, Hue, Rollladen, Thermostat, IR | ja | nein | ja |
| Nuki | ja | nein | ja, zuletzt |
| Alarm | 2 Bereiche, 4 Modi | 1 Bereich, 2 Modi | wie Add-on, zuletzt |
| Alarm-Code | Klartext über MQTT | nein | Prüfung direkt in HA |
| Fehlgeschlagener Befehl | nur im Log | – | Fehlermeldung in HA |
| MQTT-Broker | nötig | nein | nein |

- Fünf falsche Codes sperren den Alarm für 5 Minuten.
- Nicht enthalten: Webcams, SMS, Bypass, Schreiben der Gerätekonfiguration.

## 4. Umzug vom Add-on

Erhalten bleiben sollen Entity-IDs, Verlauf, Bereiche, Labels, eigene Namen und Geräte-IDs.

### Risiken

1. **Schloss-Automationen.** Beim Umzug verschwindet der Zustand kurz ganz. Ein Trigger
   mit `not_from: unavailable, unknown` deckt das nicht ab. Erscheint die Alarmanlage
   danach als `disarmed`, kann eine Automation ein Schloss öffnen. Solche Automationen
   müssen aus sein. Zusätzlich setzt die Integration vorher den Zustand `unavailable`.
2. **Apple Home.** HomeKit bildet die Kennung aus Plattform und `unique_id`. Durch den
   Wechsel der Plattform verlören Geräte in einer Bridge Raum und Szenen. Die Integration
   nimmt die Nummern deshalb mit, siehe „Apple Home“. Zubehör im Accessory-Modus ist nicht
   betroffen.
3. **Automationen mit Geräte-ID** vorab auf Entity-IDs umstellen.

### Vorbereitung

1. Vollbackup, dann Probelauf, der nur einen Bericht erzeugt.
2. Automationen mit Geräte-ID umstellen.
3. Schloss-Automationen, Alarm-Benachrichtigungen ausschalten. Betroffene
   HomeKit-Bridges stoppt und startet die Integration selbst.
4. Add-on stoppen, Autostart und Watchdog aus.

### Bedienung

Im Optionsmenü der Integration. „Umzug vom Add-on“ erscheint, solange MQTT Geräte des
Add-ons hat, und zeigt zuerst nur den Bericht. „Zurück zum Add-on“ erscheint nach dem Umzug.

Der Umzug wird abgelehnt, wenn

- das Add-on noch läuft,
- eine Steuerung des Add-ons hier nicht freigegeben ist (beim Laden würde sie gelöscht),
- das Add-on einen Alarm-Code verlangt, hier aber keiner gesetzt ist,
- die Entitäten schon umgezogen sind. Startet das Add-on danach versehentlich, legt es neue
  Einträge an. Ein zweiter Umzug würde die alten samt Verlauf durch diese ersetzen.

### Ablauf in der Integration

0. Protokoll speichern, Integration entladen. Bricht der Umzug vor Schritt 2 ab, ist nichts
   verloren und er kann neu gestartet werden. Einträge, die die Integration doppelt angelegt
   hat, werden vor Schritt 2 gelöscht.
1. `migrate_discovery` **retained** an die Discovery-Themen des Add-ons senden. HA entlädt
   die Entitäten, ohne die Registry-Einträge zu löschen. Ohne `retained` legt MQTT nach
   einem Neustart vor Schritt 4 alle Entitäten doppelt an.
2. Erst die Entitäten, dann die Geräte auf den neuen Config Entry umschreiben. In
   umgekehrter Reihenfolge löscht HA die Entitäten (im Test bestätigt). `new_unique_id`
   dabei weglassen, sonst lehnt HA die unveränderte Kennung als vergeben ab.
3. Zustände auf `unavailable` setzen, erst danach die neuen Entitäten laden. **Pflicht:**
   Im Test löst eine Schloss-Automation ohne diesen Schritt aus, mit ihm nicht.
4. Alte Discovery-, Zustands- und Statusnachrichten löschen, Vorher-Nachher-Bericht ausgeben.

### Eigene Einstellungen je Entität

Auch eine vom Nutzer geänderte Geräteklasse („Anzeigen als“) und Anzeigeoptionen bleiben
erhalten (getestet).

### Rückweg

Ein Protokoll erlaubt die Rückübertragung an MQTT, danach startet das Add-on wieder.
Das Protokoll liegt auf der Platte und übersteht einen Neustart. Der Rückweg deaktiviert die
Integration und entfernt Einträge, die ein versehentlich gestartetes Add-on neu angelegt hat.
Wer die Integration nach dem Umzug löscht, löscht auch die Entitäten und das Protokoll.
Zweite Absicherung ist das Backup.

Die Anzeigenamen ohne eigenen Namen wechseln beim Umzug in die Sprache von HA (auf Deutsch
„Kontakt“ statt „Contact“) und beim Rückweg wieder zurück. Entity-IDs bleiben gleich.

Alarm, Schloss und Tür-Öffner ziehen mit um, wenn sie freigegeben sind.

### Apple Home

Entschieden: Die Integration nimmt die Nummern mit (`homekit_ids.py`), beim Umzug und beim
Rückweg. Ein Skript bei gestopptem HA entfällt.

- Jede Nummer steht zuerst unter altem und neuem Namen in der Datei der Bridge. Der alte
  Name entfällt erst, wenn die Entität umgezogen ist. So stimmt sie auch nach einem Absturz.
- Eine laufende Bridge würde die Datei überschreiben. Die Integration stoppt deshalb die
  betroffenen Bridges und startet sie nach dem Umzug wieder. Andere laufen weiter.
- Kennt sie den Aufbau der Datei nicht oder lässt sich die Bridge nicht stoppen, zieht sie
  nichts um.
- Die Tests nutzen den HomeKit-Code von HA. Ändert HA ihn, schlägt die CI an.

Erprobt mit einer echten Bridge ohne iPhone (43 Geräte, keine geänderte Nummer) und auf der VM
mit einem iPhone: Räume und Szene blieben bei Umzug und Rückweg erhalten.

### Danach

Der Umzug wird nur einmal gebraucht. Vorschlag: `migration.py`, `homekit_ids.py` und die
Menüpunkte entfallen in einer späteren Version, sobald der Umzug im produktiven HA gelungen
ist und der Rückweg nicht mehr gebraucht wird.

## 5. Tests

- **Fake-Zentrale:** `aiohttp`-Server mit erfundenen Daten. Simuliert Verzögerungen, 401,
  Ausfall, kaputte Antworten, Nuki-Wiederholungen und verspätete Zustände.
- **pytest:** Testfälle des Add-ons als Vorlage, dazu Config Flow, alle Plattformen,
  Umzug und Rückweg sowie ein Test, dass weder Passwort noch Code im Log landen.
- **Vergleichstest:** Add-on und Integration erzeugen aus denselben Rohdaten dieselben Entitäten.
- **CI:** ruff, mypy, pytest, hassfest, HACS-Prüfung, Suche nach Geheimnissen.
- `pytest-homeassistant-custom-component` basiert derzeit auf HA 2026.10.4. Der Umzug
  wird deshalb zusätzlich gegen 2026.12.x getestet.

### HA-VM

1. Nur gegen die Fake-Zentrale.
2. Lesend an der echten Zentrale, mit eigenem Benutzer ohne Schreibrecht und 10 s Intervall.
3. Umzugsprobe mit Mosquitto, Add-on und Fake-Zentrale.

Ein Produktiv-Backup darf nicht auf eine VM mit Netzzugang. Sonst laufen alle
Automationen und Bridges ein zweites Mal gegen echte Geräte.

## 6. Etappen

| Etappe | Inhalt | Fertig, wenn | Status |
|---|---|---|---|
| 0 | Gerüst, CI, Fake-Zentrale, Umzug als Machbarkeitstest | Geräte- und Entity-IDs bleiben im Test erhalten | freigegeben |
| 1 | Client, Parser, Config Flow, Coordinator | Tests grün | freigegeben |
| 2 | Alle Sensoren, nur lesend | VM zeigt dieselben Werte wie das Add-on | freigegeben |
| 3 | Schalter, Licht, Erwartungswerte | kein Zurückspringen | freigegeben |
| 4 | Thermostat, Rollladen, IR | auf der VM geprüft | freigegeben, Rollladen am 31.12.2026 nachgeholt |
| 5 | Umzug, Rückweg, Bericht | auf der VM hin und zurück gelungen | freigegeben |
| 6 | Erst Alarm, dann Schloss | Test an der echten Anlage, Nutzer vor Ort | freigegeben |
| 7 | Umzug im produktiven HA, Version 1.0 | Bericht ohne Abweichung | in Vorbereitung |

Etappe 7 beginnt mit Version 0.9.0 für den Umzug im produktiven HA. Version 1.0.0 folgt, wenn
er gelungen ist und einige Tage alles läuft.

Bis Etappe 7 bleibt das Add-on produktiv. Ein Teilumzug lohnt nicht, weil etwa Schloss,
Batterie und Sabotage am selben Gerät hängen. Jede Etappe endet mit der Freigabe des
Nutzers und der Aktualisierung des Wiki-Kapitels.

## 7. Wiki-Kapitel „lupusec2ha adapter-integration“

1. Überblick und Status
2. Entscheidungen und Unterschiede zum Add-on
3. Architektur
4. Schnittstelle zur Zentrale
5. Geräte, Entitäten und Teststatus
6. Installation und Konfiguration
7. Steuerung und Erwartungswerte
8. Sicherheit, Alarm und Schloss
9. Umzug vom Add-on und Rückweg
10. Tests und HA-VM
11. Entwicklung und Release
12. Änderungsverlauf
13. Offene Punkte
