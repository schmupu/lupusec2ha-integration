# lupusec2ha-integration

Native Home Assistant integration (custom component, installable via HACS) for
Lupusec alarm systems. It talks to the panel directly, without MQTT.

**Status:** early development. The integration shows contacts, detectors, room
sensors, energy meters, the arming mode and the condition of all devices as sensors,
and controls switches, lights, shutters, radiator thermostats and the buttons of an IR
remote. Nothing can be armed or unlocked yet. Everything has been tested on a real panel
except dimmers and shutters, which have only been tested with a fake panel.

Controlling needs a panel user with write access. What may be controlled is an option
of the integration; the rest appears as read-only sensors. On a real panel, one user could
control a thermostat while its IR buttons did nothing, without an error; another user
solved it. With debug logging on, the log shows what the panel answers to a command.

Do not install it next to the add-on in your real Home Assistant yet: all entities
would exist twice. Until version 1.0, use the add-on:
<https://github.com/schmupu/lupusec2ha>

The options can move the add-on's entities to the integration, with their ids, history and
settings, and back again. This has only been tried in a test setup. The alarm and locks
stay unavailable after the move, because the integration cannot control them yet. Deleting
the integration after the move deletes the entities as well; move them back first.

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
