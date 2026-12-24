# lupusec2ha-integration

Native Home Assistant integration (custom component, installable via HACS) for
Lupusec alarm systems. It talks to the panel directly, without MQTT.

**Status:** early development. There is nothing to install yet: the repository
holds a skeleton without config flow or entities, a fake panel for tests and a
feasibility study for moving the add-on's entities.

Until then, use the add-on: <https://github.com/schmupu/lupusec2ha>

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
