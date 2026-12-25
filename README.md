# lupusec2ha-integration

Native Home Assistant integration (custom component, installable via HACS) for
Lupusec alarm systems. It talks to the panel directly, without MQTT.

**Status:** early development. The integration shows contacts, detectors, room
sensors, energy meters, the arming mode and the condition of all devices as sensors,
and controls switches, lights, shutters, radiator thermostats, the buttons of an IR
remote, the alarm and Nuki locks. Everything has been tested on a real panel except
dimmers and shutters, which have only been tested with a fake panel.

Controlling needs a panel user with write access. What may be controlled is an option
of the integration; the rest appears as read-only sensors. On a real panel, one user could
control a thermostat while its IR buttons did nothing, without an error; another user
solved it. With debug logging on, the log shows what the panel answers to a command.

The alarm and the locks are off until you enable them in the options:

- The alarm shows only what the panel reports. Arming or disarming ends with an error if
  the panel does not report the new mode within ten seconds, for example because a
  window is open.
- You can set an alarm code. It is then needed for every change; five wrong ones block the
  alarm for five minutes. The integration stores only a salted hash. Home Assistant itself,
  however, records the data of every action call, including the code, for administrators
  to see. It is a code of Home Assistant, the panel does not know it.
- A lock can be linked to the contact of its door, and then shows as open while it is.

Do not install it next to the add-on in your real Home Assistant yet: all entities
would exist twice. Until version 1.0, use the add-on:
<https://github.com/schmupu/lupusec2ha>

The options can move the add-on's entities to the integration, with their ids, history and
settings, and back again. Accessories in Apple Home keep their numbers, and so their rooms
and scenes; their HomeKit bridge is stopped for a moment. Enable the same controls as in the add-on first. Deleting the
integration after the move deletes the entities as well; move them back first.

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

The plan is in [docs/PLAN.md](docs/PLAN.md) (German).

This is an unofficial, private open-source project. It is not affiliated with
LUPUS-Electronics or Home Assistant.
