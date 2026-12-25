"""Data read from a Lupusec panel."""

from dataclasses import dataclass, field
from enum import IntEnum
from typing import Any, Final

type RawRow = dict[str, Any]
type Scalar = bool | int | float | str

PANEL_ID: Final = "panel"


class NukiState(IntEnum):
    """State of a lock. The panel itself knows only locked and unlocked."""

    DOOR_OPEN = 0
    """Unlocked, and the linked door contact is open."""
    LOCKED = 1
    UNLOCKED = 3
    LOCKING = 101
    """A command is under way."""
    UNLOCKING = 103


@dataclass(slots=True)
class Device:
    """One device, or one appliance of an IR remote."""

    id: str
    """Stable id ``<area>-<zone>-<type>``, for example ``1-006-04``."""
    panel_id: str
    """Id the panel uses, needed for commands. Changes when a device is paired again."""
    type: int
    type_name: str
    family: str
    name: str
    area: int | None = None
    zone: int | None = None
    parent_id: str | None = None
    values: dict[str, Scalar] = field(default_factory=dict)
    """Only values the panel reported; unknown ones are missing, never ``None``."""


@dataclass(slots=True)
class Panel:
    """State of the panel itself; ``None`` where it reported nothing."""

    modes: dict[int, int | None] = field(default_factory=dict)
    """Area (1, 2) to mode: 0 disarmed, 1 armed, 2 to 4 home 1 to 3."""
    alarm_ex: int | None = None
    door_contacts_closed: bool | None = None
    battery_ok: bool | None = None
    tamper_ok: bool | None = None
    interference_ok: bool | None = None
    ac_ok: bool | None = None
    gsm_ok: bool | None = None
    rssi: int | float | None = None
    reachable: bool | None = None


@dataclass(slots=True)
class Snapshot:
    """Everything read in one cycle. Devices are keyed by their stable id."""

    panel: Panel
    devices: dict[str, Device]

    def device(self, device_id: str) -> Device | None:
        """Return a device; ``PANEL_ID`` gives the panel in the same shape."""
        if device_id == PANEL_ID:
            return panel_as_device(self.panel)
        return self.devices.get(device_id)

    def all_devices(self) -> list[Device]:
        """The panel, then everything connected to it."""
        return [panel_as_device(self.panel), *self.devices.values()]


def panel_as_device(panel: Panel) -> Device:
    """Represent the panel as a device, so that its entities work like all others."""
    alarm = panel.alarm_ex
    closed = panel.door_contacts_closed
    values: dict[str, Scalar | None] = {
        "mode1": panel.modes.get(1),
        "mode2": panel.modes.get(2),
        "alarm1": None if alarm is None else alarm == 1,
        "alarm2": None if alarm is None else alarm == 2,  # noqa: PLR2004
        "doors_open": None if closed is None else not closed,
        "battery_ok": panel.battery_ok,
        "tamper_ok": panel.tamper_ok,
        "interference_ok": panel.interference_ok,
        "ac_ok": panel.ac_ok,
        "gsm_ok": panel.gsm_ok,
        "rssi": panel.rssi,
    }
    return Device(
        id=PANEL_ID,
        panel_id=PANEL_ID,
        type=-1,
        type_name="Control panel",
        family="panel",
        name="Lupusec panel",
        values={key: value for key, value in values.items() if value is not None},
    )
