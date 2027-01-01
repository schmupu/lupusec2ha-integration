# Zuordnung: Lupusec zu Home Assistant

Welcher Wert der Zentrale in welcher Entität landet und welcher Befehl zurückgeht.
Stand: Version 0.9.3. Maßgeblich ist der Code: `api/client.py`, `api/parse.py`,
`api/commands.py` und je Plattform eine Datei.

„–“ heißt: Der Wert fehlt oder ist unlesbar, die Entität zeigt „unbekannt“ oder wird gar
nicht erst angelegt.

## Aufrufe

| Aufruf | Inhalt | Wann |
|---|---|---|
| `GET /action/tokenGet` | Token für schreibende Aufrufe | bei Bedarf |
| `GET /action/panelCondGet` | Zentrale: Modus je Bereich, Alarm, Störungen | jede Abfrage (ab Werk 1 s) |
| `GET /action/deviceListGet` | alle Geräte (`senrows`) | jede Abfrage |
| `GET /action/deviceListPSSGet` | Steckdosen, Lichter (`pssrows`), ergänzt `deviceListGet` | jede Abfrage |
| `GET /action/deviceListUPICGet` | IR-Fernbedienungen mit Tastennamen (`upicrows`) | jede Abfrage |
| `POST /action/deviceEditThermoGet` | Thermostat: Temperatur-Offset | alle 60 s |
| `GET /action/nukiGet` | Adresse der Nuki-Bridge | alle 60 s |

## Alle Geräte

Aus `deviceListGet`. Die vier ersten Entitäten hat jedes Gerät außer der Zentrale und den
IR-Geräten, sofern die Zentrale den Wert liefert.

| Lupusec-Feld | Wert in Lupusec | Entität | Wert in HA |
|---|---|---|---|
| `rssi` und `cond` | Signal > 0 und kein `{WEB_MSG_CTRL_ERR}` | `binary_sensor` Verbindung | `on` = verbunden |
| | `{WEB_MSG_NA}`, Signal 0 oder `cond` = `{WEB_MSG_CTRL_ERR}` | | `off` = getrennt |
| `cond_ok` | `1` | `binary_sensor` Allgemeinzustand (ab Werk deaktiviert) | `off` = OK |
| | `0` | | `on` = Problem |
| `battery_ok` | `1` / `0` | `binary_sensor` Batterie | `off` = normal / `on` = schwach |
| `tamper_ok` | `1` / `0` | `binary_sensor` Sabotage | `off` = keine / `on` = Sabotage |
| `rssi` | `{WEB_MSG_STRONG} 9` | `sensor` Signalstärke (ab Werk deaktiviert) | `9` |
| `alarm_status` | leer | `sensor` Alarmart (nur Melder, ab Werk deaktiviert) | `none` |
| | `{WEB_MSG_DOORBELL}` | | `doorbell` |

**Verbindung und `cond`:** Ist ein Gerät abgebaut, aber noch in der Zentrale angelegt,
behält die Zentrale die letzte Signalstärke. Nur `cond` = `{WEB_MSG_CTRL_ERR}` und
`cond_ok` = `0` zeigen dann, dass sie es nicht steuern kann. Andere Texte in `cond` gelten
nicht als Verbindungsfehler, sie erscheinen nur im Allgemeinzustand.

„Verbindung: getrennt“ macht die übrigen Entitäten des Geräts nicht „nicht verfügbar“.
Dazu kommt es erst, wenn die Zentrale nicht antwortet oder das Gerät dort gelöscht ist,
jeweils ab der dritten Abfrage.

## Melder

| Typ | Gerät | Lupusec-Feld | Wert in Lupusec | Entität | Wert in HA |
|---|---|---|---|---|---|
| 4 | Tür-/Fensterkontakt | `status_ex` | `0` / `1` | `binary_sensor` Kontakt | `off` = zu / `on` = offen |
| 4 | Tür-/Fensterkontakt | `alarm_status` | leer / Text | `binary_sensor` Alarm (ab Werk deaktiviert) | `off` / `on` |
| 5 | Wassermelder | `alarm_status` | leer / Text | `binary_sensor` Wasser | `off` / `on` |
| 7 | Panikknopf | `alarm_status` | leer / Text | `binary_sensor` Panik | `off` / `on` |
| 9 | Bewegungsmelder | `alarm_status` | leer / Text | `binary_sensor` Bewegung | `off` / `on` |
| 11 | Rauch-/Hitzemelder | `alarm_status` | leer / Text | `binary_sensor` Rauch | `off` / `on` |
| 13 | CO-Melder | `alarm_status` | leer / Text | `binary_sensor` Kohlenmonoxid | `off` / `on` |
| 19, 39 | Glasbruchmelder | `alarm_status` | leer / Text | `binary_sensor` Glasbruch | `off` / `on` |
| 58 | Hitzemelder | `alarm_status` | leer / Text | `binary_sensor` Hitze | `off` / `on` |
| 93 | Erschütterungsmelder | `alarm_status` | leer / Text | `binary_sensor` Erschütterung | `off` / `on` |
| 22, 23, 26, 45, 46, 81 | Statusanzeige, Sirenen, Repeater, Smart Switch | `alarm_status` | leer / Text | `binary_sensor` Alarm | `off` / `on` |

Keypads (17, 37) und alle Typen, die hier fehlen, haben nur die Entitäten aus „Alle Geräte“
ohne Alarmart.

## Messwerte

Die Zahl steht im Feld `status` hinter dem Kürzel, zum Beispiel
`{WEB_MSG_TS_DEGREE} 19.50`.

| Typ | Gerät | Kürzel in `status` | Entität | Einheit |
|---|---|---|---|---|
| 20, 54, 78, 79 | Raumsensor, Lichtsensor, Thermostat | `TS_DEGREE` | `sensor` Temperatur | °C |
| 54, 78 | Raumsensor, Lichtsensor | `RH_HUMIDITY` | `sensor` Luftfeuchtigkeit | % |
| 78 | Lichtsensor | `LM_LUX` | `sensor` Beleuchtungsstärke | lx |
| 54 | Raumsensor | `PRESSURE` | `sensor` Luftdruck | hPa |
| 54 | Raumsensor | `CO2` | `sensor` CO₂ | ppm |
| 54 | Raumsensor | `NOISE` | `sensor` Lautstärke | dB |
| 54 | Raumsensor | `WIND_STRENGTH`, `GUST_STRENGTH` | `sensor` Wind-, Böengeschwindigkeit | km/h |
| 54 | Raumsensor | `WIND_ANGLE` | `sensor` Windrichtung | ° |
| 48, 50 | Steckdose mit Messung, Stromzähler | `PSM_POWER` | `sensor` Leistung | W |
| 48, 50 | Steckdose mit Messung, Stromzähler | `POWER_METER_ENERGY` | `sensor` Energie | kWh |

## Schalten und Steuern

| Typ | Gerät | Lupusec-Feld | Wert in Lupusec | Entität | Wert in HA |
|---|---|---|---|---|---|
| 24, 48, 53 | Steckdose | `status` | `{WEB_MSG_PSS_OFF}` / `{WEB_MSG_PSS_ON}` | `switch` | `off` / `on` |
| 66, 74 | Dimmer, Hue | `status` | `{WEB_MSG_DIMMER_OFF}` / `{WEB_MSG_DIMMER_ON}` | `light` | `off` / `on` |
| 66, 74 | Dimmer, Hue | `level` | 0 bis 100 | `light` Helligkeit | 0 bis 255 |
| 74 | Hue | `hue`, `sat` | je 0 bis 254 | `light` Farbe | 0 bis 360°, 0 bis 100 % |
| 74 | Hue | `ctemp` | 169 bis 500 | `light` Farbtemperatur | 6500 bis 2200 K |
| 74 | Hue | `hue_cmode` | `0` / `2` | `light` Farbmodus | Farbe / Farbtemperatur |
| 76 | Rollladen | `level` | 0 = zu, 100 = offen | `cover` Position | 0 bis 100 % |
| 76 | Rollladen | `level` | `-1` | `cover` Position | – |
| 79 | Thermostat | `status` | `{WEB_MSG_TRV_SETPOINT} 18` | `climate` Solltemperatur | 18 °C |
| 79 | Thermostat | `status` | `{WEB_MSG_TRV_OFF}` / `TRV_MANUAL` / `TRV_AUTO` | `climate` Modus | `off` / `heat` / `auto` |
| 79 | Thermostat | `status` | `{WEB_MSG_TRV_VALVE} 30` | `sensor` Ventilstellung | 30 % |
| 79 | Thermostat | `thermo_offset` (Formular) | Zehntelgrad, `15` | `number` Temperatur-Offset | 1,5 °C |
| 52 | IR-Fernbedienung | `mode_name_<n>` | Tastenname | `button` je Taste | – |
| 57 | Nuki | `nuki` | `1` / `3` | `lock` | `locked` / `unlocked` |
| 57 | Nuki | `nuki` und Türkontakt | `3` und Kontakt offen | `lock` | `open` |
| 57 | Nuki | Nuki-Bridge per Netzwerk | antwortet / antwortet nicht | `binary_sensor` Verbindung | `on` / `off` |

Ist eine Steuerung nicht freigegeben, zeigt bei Steckdose, Licht, Dimmer und Schloss eine
nur lesende Entität den Wert.

### Befehle

`a` ist der Bereich, `z` die Zone, `id` die Kennung des Geräts in der Zentrale.

| Aktion in HA | Aufruf | Werte |
|---|---|---|
| Steckdose oder Licht an / aus | `POST /action/haExecutePost` | `exec=a=…&z=…&sw=on&pd=` / `sw=off` |
| Helligkeit, Rollladen-Position | `POST /action/deviceSwitchDimmerPost` | `id`, `level` 0 bis 100 |
| Farbe | `POST /action/haExecutePost` | `dimmer=on&hue=<hue>,<sat>,-1,-1,-1` |
| Farbtemperatur | `POST /action/haExecutePost` | `dimmer=on&hue=-1,-1,<ctemp>,-1,-1` |
| Rollladen auf / zu / Stopp | `POST /action/haExecutePost` | `shutter=on` / `off` / `stop` |
| Solltemperatur | `POST /action/deviceEditThermoPost` | `act=t_setpoint`, `thermo_setpoint` in Hundertstelgrad |
| Thermostat aus | `POST /action/deviceEditThermoPost` | `act=t_mode`, `thermo_mode=0` |
| Thermostat ein (nur wenn aus) | `POST /action/deviceEditThermoPost` | `act=t_mode`, `thermo_mode=4` |
| Thermostat manuell / Automatik | `POST /action/deviceEditThermoPost` | `act=t_schd_setting`, `thermo_schd_setting=0` / `1` |
| Temperatur-Offset | `POST /action/deviceEditThermoPost` | `act=t_offset`, `thermo_offset` in Zehntelgrad |
| IR-Taste | `POST /action/deviceDoUPICPost` | `id`, `mode` = 16 × Gerät + Taste |
| Schloss entriegeln / verriegeln / Tür öffnen | `POST /action/nukiCmd` | `id`, `action` = `1` / `2` / `3` |
| Alarm unscharf / scharf / Home 1 bis 3 | `POST /action/panelCondPost` | `area`, `mode` = `0` / `1` / `2` bis `4` |

## Zentrale

Aus `panelCondGet`.

| Lupusec-Feld | Wert in Lupusec | Entität | Wert in HA |
|---|---|---|---|
| `pcondform1.mode`, `pcondform2.mode` | `0` | `alarm_control_panel` Bereich 1 und 2 | `disarmed` |
| | `1` | | `armed_away` |
| | `2` (Home 1) | | `armed_night` |
| | `3` (Home 2) | | `armed_home` |
| | `4` (Home 3) | | `armed_custom_bypass` |
| `pcondform1.mode`, `pcondform2.mode` | `0` / `1` / `2` / `3` / `4` | `sensor` Modus Bereich 1 und 2 | `disarmed` / `armed` / `home1` / `home2` / `home3` |
| `alarm_ex` | `1` oder `2` (Bereich) | `alarm_control_panel` des Bereichs | `triggered` |
| `alarm_ex` | `1` oder `2` (Bereich) | `binary_sensor` Alarm Bereich 1 und 2 | `on` |
| `dc_ex` | `1` / `0` | `binary_sensor` Türkontakte offen | `off` / `on` = mindestens einer offen |
| `battery_ok` | `1` / `0` | `binary_sensor` Batterie | `off` / `on` = schwach |
| `tamper_ok` | `1` / `0` | `binary_sensor` Sabotage | `off` / `on` = Sabotage |
| `interference_ok` | `1` / `0` | `binary_sensor` Funkstörung | `off` / `on` = Problem |
| `ac_activation_ok` | `1` / `0` | `binary_sensor` Netzausfall | `off` / `on` = Problem |
| `sig_gsm_ok` | `1` / `0` | `binary_sensor` GSM-Störung | `off` / `on` = Problem |
| `rssi` | Zahl | `sensor` Signalstärke (ab Werk deaktiviert) | Zahl |
