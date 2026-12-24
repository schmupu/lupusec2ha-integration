"""Data read from a Lupusec panel."""

from dataclasses import dataclass, field
from typing import Any

type RawRow = dict[str, Any]
type Scalar = bool | int | float | str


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
