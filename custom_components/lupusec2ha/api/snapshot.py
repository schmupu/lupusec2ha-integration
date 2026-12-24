"""Put everything read from the panel together."""

from collections.abc import Mapping
from typing import Any, Final

from .models import Device, RawRow, Snapshot
from .parse import (
    ir_appliance_devices,
    normalize_device,
    normalize_panel,
    rekey_devices,
)

TYPE_NUKI: Final = 57
TYPE_THERMOSTAT: Final = 79
FAMILY_IR_REMOTE: Final = "type_ir_remotecontrol"


def ids_of_type(rows: Mapping[str, RawRow], device_type: int) -> list[str]:
    """Panel ids of all devices of a type."""
    return [
        panel_id
        for panel_id, row in rows.items()
        if (device := normalize_device(row)) and device.type == device_type
    ]


def build_snapshot(
    panel: Mapping[str, Any],
    rows: Mapping[str, RawRow],
    forms: Mapping[str, RawRow],
    nuki_reachable: bool | None,
) -> Snapshot:
    """Combine list rows with the slowly read edit forms; list rows win."""
    raws: dict[str, RawRow] = {}
    by_panel_id: dict[str, Device] = {}
    for panel_id, row in rows.items():
        raw = forms.get(panel_id, {}) | row
        if (device := normalize_device(raw)) is None:
            continue
        if device.type == TYPE_NUKI and nuki_reachable is not None:
            device.values["reachable"] = nuki_reachable
        raws[device.panel_id] = raw
        by_panel_id[device.panel_id] = device
    devices = rekey_devices(by_panel_id)
    for remote in list(devices.values()):
        if remote.family == FAMILY_IR_REMOTE:
            for appliance in ir_appliance_devices(raws[remote.panel_id], remote):
                devices[appliance.id] = appliance
    return Snapshot(panel=normalize_panel(panel), devices=devices)
