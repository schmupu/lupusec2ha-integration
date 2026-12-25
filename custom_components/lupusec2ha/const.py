"""Constants of the lupusec2ha integration."""

from enum import StrEnum
from typing import Final

DOMAIN: Final = "lupusec2ha"

CONF_INSTANCE: Final = "instance"
"""Part of every unique_id, like the add-on's option of the same name."""
DEFAULT_INSTANCE: Final = "lupusec"

DEFAULT_USERNAME: Final = "admin"
DEFAULT_SCAN_INTERVAL: Final = 1
MAX_SCAN_INTERVAL: Final = 60

CONF_CONTROLS: Final = "controls"
CONF_ALARM_CODE: Final = "alarm_code"
"""In the entry's data, next to the password: nothing hands that out."""
CONF_DOOR_CONTACTS: Final = "door_contacts"
"""Lock to door contact, by stable id."""


class Control(StrEnum):
    """What the user can allow to be controlled."""

    SWITCH = "switch"
    LIGHT = "light"
    COVER = "cover"
    CLIMATE = "climate"
    REMOTE = "remote"
    LOCK = "lock"
    ALARM = "alarm"


# Not the lock and the alarm: they matter for security.
DEFAULT_CONTROLS: Final = (
    Control.SWITCH,
    Control.LIGHT,
    Control.COVER,
    Control.CLIMATE,
    Control.REMOTE,
)
