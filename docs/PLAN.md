# Plan: native Integration `lupusec2ha`

Freigegeben am 24.12.2026. Status: Etappe 0 noch nicht begonnen, es gibt noch keinen Code.

Ziel ist eine Home-Assistant-Integration (Python, `custom_component`, Verteilung über
HACS), die direkt mit der Lupusec-Zentrale spricht und das Add-on `lupusec2ha` ablöst.
Bestehende Entitäten sollen dabei erhalten bleiben, damit Automationen weiterlaufen.

Grundlage: Add-on 0.5.3 (Commit `6f126b9`) und der Quellcode von Home Assistant
2026.12.3. Die Umzugsmechanik ist bisher nur aus dem Quellcode abgeleitet und
**nicht praktisch erprobt**. Das ist Aufgabe von Etappe 0.

## 1. Entscheidungen

| Entscheidung | Begründung |
|---|---|
| Add-on als fachliche Vorlage, Neuschrift in Python | Endpunkte, Gerätetypen und Verhalten sind dort erprobt |
| Kein `lupupy` | kennt zu wenige Gerätetypen, arbeitet blockierend, spricht nur HTTP und wäre eine fremde Abhängigkeit |
| Eigener Client in `api/`, ohne HA-Importe | einzeln testbar, später als Paket auslagerbar |
| Gleiche `unique_id` wie das Add-on | Voraussetzung für den Umzug |
| Alarmzustand erst nach Meldung der Zentrale | Das Add-on zeigt `disarmed` schon vor der Antwort. Automationen könnten dadurch ein Schloss öffnen, obwohl das Unscharfschalten scheitert |
| `lock` und `alarm` nur nach Freigabe | sicherheitskritisch |
| Alarm-Code nur als gesalzener Hash | der Code ist nirgends im Klartext gespeichert |

## 2. Architektur

```
custom_components/lupusec2ha/
  api/             Client, Parser, Gerätetypen, Befehle (ohne HA-Importe)
  coordinator.py   Abfrage, Online-Status, Erwartungswerte
  migration.py     Umzug vom Add-on
  config_flow.py, entity.py, diagnostics.py, je Plattform eine Datei
  brand/, translations/ (de, en)
tests/   docs/   hacs.json
```

### API-Client

- `aiohttp`, eine Verbindung für Abfragen, bis zu vier für Befehle. Befehle
  desselben Geräts laufen nacheinander.
- Token-Gültigkeit 60 s. Nach 401/403 wird es einmal neu geholt.
- Zeitlimit 5 s für Abfragen, 15 s für Befehle, 30 s für Nuki.
- Befehle verfallen nach 10 s Wartezeit, bei Nuki nach 20 s.
- Steuerzeichen in den JSON-Antworten werden vor dem Parsen entfernt.
- Bei HTTPS wird das selbstsignierte Zertifikat der Zentrale nicht geprüft, wie beim Add-on.

### Config Flow und Optionen

- Einrichtung: IP, Port, HTTPS, Benutzer, Passwort. Dazu Neuanmeldung und Ändern der Adresse.
- Optionen: Abfrageintervall, freigegebene Steuerungen, Nuki-Türkontakt, Alarm-Code.

### Coordinator

- Schneller Zyklus standardmäßig 1 s, langsamer Zyklus 60 s (Thermostat-Offset, Nuki-Bridge).
- Nach drei Fehlern in Folge sind die Entitäten nicht verfügbar, dann Wartezeit bis 30 s.
- Nach Befehlen wird sofort nachgelesen. `async_request_refresh` reicht dafür nicht,
  weil es auf 10 s bremst.
- Erwartungswerte verhindern, dass Schalter nach einem Befehl kurz zurückspringen.
  Für Alarmzustände gibt es keine.

### Plattformen

`binary_sensor`, `sensor`, `switch`, `light`, `cover`, `climate`, `number`, `button`,
`lock`, `alarm_control_panel`.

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
   Wechsel der Plattform verlieren Geräte in einer Bridge Raum und Szenen. Zubehör im
   Accessory-Modus ist nicht betroffen.
3. **Automationen mit Geräte-ID** vorab auf Entity-IDs umstellen.

### Vorbereitung

1. Vollbackup, dann Probelauf, der nur einen Bericht erzeugt.
2. Automationen mit Geräte-ID umstellen.
3. Schloss-Automationen, Alarm-Benachrichtigungen und HomeKit-Bridges ausschalten.
4. Add-on stoppen, Autostart und Watchdog aus.

### Ablauf in der Integration

1. `migrate_discovery` an die Discovery-Themen des Add-ons senden. HA entlädt die
   Entitäten, ohne die Registry-Einträge zu löschen.
2. Erst die Entitäten, dann die Geräte auf den neuen Config Entry umschreiben. In
   umgekehrter Reihenfolge würde HA Entitäten löschen.
3. Zustände auf `unavailable` setzen, erst danach die neuen Entitäten laden.
4. Alte Discovery-Nachrichten löschen, Vorher-Nachher-Bericht ausgeben.

### Rückweg

Ein Protokoll erlaubt die Rückübertragung an MQTT, danach startet das Add-on wieder.
Zweite Absicherung ist das Backup.

### Offene Entscheidung (vor Etappe 7)

Apple Home: Geräte neu zuordnen oder die Kennungen per Skript bei gestopptem HA
übertragen. Das Skript ändert interne HA-Dateien und wird vorher auf der VM erprobt.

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
| 0 | Gerüst, CI, Fake-Zentrale, Umzug als Machbarkeitstest | Geräte- und Entity-IDs bleiben im Test erhalten | offen |
| 1 | Client, Parser, Config Flow, Coordinator | Tests grün | offen |
| 2 | Alle Sensoren, nur lesend | VM zeigt dieselben Werte wie das Add-on | offen |
| 3 | Schalter, Licht, Erwartungswerte | kein Zurückspringen | offen |
| 4 | Thermostat, Rollladen, IR | auf der VM geprüft | offen |
| 5 | Umzug, Rückweg, Bericht | auf der VM hin und zurück gelungen | offen |
| 6 | Erst Alarm, dann Schloss | Test an der echten Anlage, Nutzer vor Ort | offen |
| 7 | Umzug im produktiven HA, Version 1.0 | Bericht ohne Abweichung | offen |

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
