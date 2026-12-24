# CLAUDE.md

## 1. Schreibregel (wichtigste Regel, gilt immer)

Geschrieben wird **ausschließlich** in `schmupu/lupusec2ha-integration`.

Diese Repos dürfen **nicht** verändert werden, nur gelesen:

- `schmupu/lupusec2ha` (GitHub)
- `docker/lupusec2ha` (Gitea)
- `schmupu/ioBroker.lupusec` (GitHub)

Verboten sind dort Commits, Pushes, Branches, Tags, Issues und Pull Requests.
Das gilt auch, wenn der Entwicklungsleitfaden im Wiki etwas anderes sagt.

Einzige Schreibstelle außerhalb dieses Repos ist das Wiki-Kapitel
„lupusec2ha adapter-integration“ (siehe Regel 4).

## 2. Keine Geheimnisse

- Keine Passwörter, Alarm-Codes oder Tokens in Repo, Wiki, Logs, Tests oder Diagnosedaten.
- Testdaten sind erfunden. Keine Mitschnitte der echten Zentrale einchecken.
- Dieses Repo ist für die Veröffentlichung gedacht: keine Angaben zum Haus,
  also keine echten Entity-IDs, Automationsnamen, Adressen oder IP-Adressen.

## 3. Sprache

- Deutsch: Doku (`docs/`, diese Datei), Wiki, Antworten an den Nutzer.
- Englisch: Code, Kommentare, Commit-Nachrichten, `README.md`.
- Oberfläche der Integration: Übersetzungen in Deutsch und Englisch.

## 4. Wiki-Pflicht

- Nach **jeder** Etappe das BookStack-Kapitel „lupusec2ha adapter-integration“
  (Buch „Home Assistant“) aktualisieren: Status, Entscheidungen, Teststatus,
  Änderungsverlauf, offene Punkte. Vorher ist die Etappe nicht fertig.
- Das bestehende Kapitel „lupusec2ha adapter“ bleibt **unverändert**. Unveränderte
  Grundlagen dorthin verlinken statt kopieren.

## 5. Vorgehen

- Der Plan steht in `docs/PLAN.md`. Etappen der Reihe nach. Jede Etappe endet
  mit der Freigabe des Nutzers; die nächste beginnt erst danach.
- Weicht die Umsetzung vom Plan ab: Nutzer fragen, dann `docs/PLAN.md` anpassen.
- Änderungen am produktiven Home Assistant nur nach Zustimmung im Einzelfall.
- Alarm und Schloss kommen zuletzt. An der echten Anlage werden sie nur getestet,
  wenn der Nutzer vor Ort ist.
- Pull Requests nur auf ausdrücklichen Wunsch.

## 6. Technische Leitplanken

- Domain `lupusec2ha`. Kein MQTT im Betrieb, kein `lupupy`.
- Fachliche Vorlage ist das Add-on `schmupu/lupusec2ha`, neu geschrieben in Python.
- `api/` importiert nichts aus Home Assistant.
- Die `unique_id` ist identisch mit der des Add-ons. Sie zu ändern bricht den Umzug.
- Alarmzustände werden erst angezeigt, wenn die Zentrale sie meldet, nie vorab.
- `lock` und `alarm` sind ausgeschaltet, bis der Nutzer sie freigibt.

## 7. Arbeitsteilung mit Unterjobs

- Klar umrissene, unkritische Arbeit darf an einen Unterjob mit einem kleineren Modell
  gehen: Gerüst, CI, Tests, Fake-Zentrale, Übersetzungen, Portierung nach Vorlage.
- Bei der Hauptsitzung bleiben: Architektur, Umzug, Alarm, Schloss, Alarm-Code, Umgang
  mit Zugangsdaten sowie alles am produktiven Home Assistant.
- Der Auftrag nennt Ziel, Grenzen, Quellen und Abnahmekriterien. Regeln 1 und 2 stehen
  immer ausdrücklich darin.
- Unterjobs committen nur lokal. Sie pushen nicht und schreiben nicht ins Wiki.
- Die Hauptsitzung liest den Diff, führt die Tests selbst aus und pusht erst danach.
- Negative Ergebnisse werden gemeldet, Tests nicht passend gemacht.
