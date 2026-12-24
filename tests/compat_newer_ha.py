"""Let the test plugin built for Home Assistant 2026.10 run on 2026.12.

Only for the run against the newer release, loaded before all other plugins:

    python -m pytest -p tests.compat_newer_ha

Two things break otherwise:

* 2026.12 must be imported before anything imports ``httpx``, and other pytest
  plugins do that early. Importing this module imports Home Assistant first.
* The test plugin imports a private helper of the logger component from its old
  place.
"""

import homeassistant.components.logger as ha_logger
from homeassistant.components.logger import helpers

if not hasattr(ha_logger, "_clear_logger_overwrites"):
    ha_logger._clear_logger_overwrites = helpers._clear_logger_overwrites  # type: ignore[attr-defined]
