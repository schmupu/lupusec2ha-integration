# Lupusec Alarm System for Home Assistant

Native Home Assistant integration (`lupusec2ha`) for Lupusec alarm systems (XT1 Plus, XT2, XT2 Plus, XT3). It talks to the panel directly: no MQTT broker, no add-on. Installable via HACS.

**Status:** version 0.9 is the last step before 1.0. Reading and controlling work on a real panel; what has not been tested there is listed under [Supported devices](#supported-devices). It still has to prove itself in everyday use; until version 1.0 the add-on [lupusec2ha](https://github.com/schmupu/lupusec2ha) is the safer choice. Changes are listed in the [changelog](CHANGELOG.md).

## Features

- One Home Assistant device per Lupusec device, set up in the user interface, in English and German.
- States are polled every second. Switched lights and plugs show the new state at once and do not jump back.
- A command that fails shows an error in Home Assistant.
- What may be controlled is an option. The rest appears as read-only sensors.
- The alarm shows only what the panel reports, never what was merely requested.
- Diagnostics can be downloaded without passwords, codes or tokens.
- Not supported: webcams, SMS.

## Supported devices

| Devices | In Home Assistant | Tested on a real panel |
|---|---|---|
| Door and window contacts, motion, smoke, heat, water, CO and glass break detectors, panic buttons | binary sensors | values compared with the add-on, for the devices at hand |
| Room, light and weather sensors | sensors | values compared with the add-on, for the devices at hand |
| Plugs and relays, with power and energy | switch, sensors | yes |
| Philips Hue lights | light | yes |
| Dimmers of the panel, other than Philips Hue | light | yes |
| Shutters, with position | cover | yes |
| Radiator thermostats, with temperature offset | climate, number | yes |
| Buttons of an IR remote | button | yes |
| Alarm, two areas with four modes | alarm control panel | yes |
| Nuki lock, with door opener | lock, button | yes; turning the lock by hand shows with a delay, as the panel reports it late |

HTTP and HTTPS both work on a real panel. If you own other devices or another panel model, please [open an issue](https://github.com/schmupu/lupusec2ha-integration/issues) and tell us what works and what does not.

## Installation

Needs Home Assistant 2026.10 or newer and [HACS](https://hacs.xyz).

1. In HACS open *⋮ → Custom repositories*, add `https://github.com/schmupu/lupusec2ha-integration` with the type *Integration*.
2. Download **Lupusec Alarm System** and restart Home Assistant.
3. Open *Settings → Devices & services → Add integration*, choose **Lupusec Alarm System** and enter the address, user and password of the panel.
4. Open the options of the integration to choose what may be controlled.

Do not run it next to the add-on in your real Home Assistant: all entities would exist twice.

## Options

| Option | Meaning | Default |
|---|---|---|
| Poll interval | pause between two status requests, 1 to 60 seconds | 1 |
| Allowed controls | switches, lights, shutters, thermostats, IR remote buttons, Nuki locks, alarm | all except locks and alarm |
| Alarm code | asked for whenever the alarm is armed, disarmed or changed | none |
| Door contacts of the locks | an unlocked lock shows as open while its door is open; not recommended with Apple Home, which does not know this state | none |

Controlling needs a panel user with write access. If only the IR buttons have no effect, try another user of the panel. With debug logging on, the log shows what the panel answers to a command.

## Alarm and locks

Both are off until you allow them in the options. If you do, do not expose these entities to Assist or the HA MCP server: a voice command or an agent could then open the door or disarm the alarm.

- "Away" is Arm on the panel, "Night" is Home 1, "Home" is Home 2 and "Custom bypass" is Home 3. Which sensors a mode watches is set in the panel.
- Arming or disarming ends with an error if the panel does not report the new mode within ten seconds, for example because a window is open.
- The alarm code belongs to Home Assistant, the panel does not know it. Five wrong ones block the alarm in Home Assistant for five minutes.
- The integration stores only a salted hash of the code. Home Assistant itself, however, records the data of every action call, including the code, for administrators to see. Use a code you use nowhere else.

## Moving from the add-on

The options can move the add-on's entities to the integration, and back again. Entity ids, history, areas, labels and names stay. Accessories in Apple Home keep their rooms and scenes.

1. Make a full backup.
2. Allow the same controls as in the add-on.
3. Switch off automations around the alarm and locks.
4. Stop the add-on and switch off its start on boot and its watchdog.
5. Choose *Move from the add-on* in the options. It shows a report first and changes nothing until you confirm.

Deleting the integration after the move deletes the entities as well; move them back first.

## Development

Python 3.14.2 or newer.

```sh
pip install -r requirements_test.txt
ruff check . && ruff format --check . && mypy
python -m pytest
```

The test plugin pins an older Home Assistant. To test against 2026.12.3:

```sh
uv pip install --override requirements/override-ha-2026.12.txt -r requirements_test.txt
python -m pytest -p tests.compat_newer_ha
```

The plan is in [docs/PLAN.md](docs/PLAN.md) (German). [docs/ZUORDNUNG.md](docs/ZUORDNUNG.md) (German) lists which value of the panel ends up in which entity, and what each command sends.

## Disclaimer

This is an unofficial, private open-source project. It is not affiliated with, endorsed by or supported by LUPUS-Electronics, Home Assistant, Apple or Nuki. Product names and trademarks belong to their owners and are used only to say what the software works with.

The software talks to the panel through its web interface. That is not a documented or guaranteed interface: a firmware update of the panel can break it at any time.

**No warranty, no liability.** The software is provided "as is" under the MIT license. It is not a certified alarm or alarm transmission system. It must not be the only way you learn about a burglary, fire, gas, water or medical alarm, and not the only way you arm, disarm, lock or open. States can be late, wrong or missing; commands can fail or arrive late. You use the alarm, lock and door functions at your own risk. To the extent permitted by law the author accepts no liability for damage that arises from the use of this software, for example from an alarm that was not reported, an alarm system that was disarmed, or a door that was unlocked or opened.

**Deutsch:** Inoffiziell, keine Verbindung zu LUPUS-Electronics, Home Assistant, Apple oder Nuki, ohne Gewähr. Die Software ist keine zertifizierte Alarm- oder Alarmübertragungsanlage und darf nicht der einzige Weg sein, über den ein Alarm gemeldet oder die Anlage, das Schloss oder die Tür bedient wird. Zustände können verspätet, falsch oder gar nicht ankommen, Befehle können scheitern. Die Nutzung der Alarm-, Schloss- und Türfunktionen geschieht auf eigenes Risiko; soweit gesetzlich zulässig, haftet der Autor nicht für Schäden aus der Nutzung, etwa durch einen nicht gemeldeten Alarm, eine unscharf geschaltete Anlage oder eine entriegelte oder geöffnete Tür.

## License

MIT, see [LICENSE](LICENSE). Modelled on the add-on [lupusec2ha](https://github.com/schmupu/lupusec2ha) by the same author (MIT).
