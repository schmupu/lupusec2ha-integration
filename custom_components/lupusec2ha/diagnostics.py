"""Diagnostics to attach to a bug report.

They leave out everything about the home and the login: the address, the user name,
the password, the names of the devices and the ids the panel gave them.
"""

from dataclasses import asdict
from typing import Any

from homeassistant.const import CONF_SSL
from homeassistant.core import HomeAssistant

from .api.models import Device
from .coordinator import LupusecConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: LupusecConfigEntry
) -> dict[str, Any]:
    """Return what the panel reported last."""
    coordinator = entry.runtime_data
    return {
        "https": entry.data[CONF_SSL],
        "options": dict(entry.options),
        "last_update_success": coordinator.last_update_success,
        "panel": asdict(coordinator.data.panel),
        "devices": [_device(device) for device in coordinator.data.devices.values()],
    }


def _device(device: Device) -> dict[str, Any]:
    # The values of an IR appliance are the names of its buttons.
    named = device.family == "type_ir_appliance"
    return {
        "id": device.id,
        "type": device.type,
        "type_name": device.type_name,
        "values": sorted(device.values) if named else dict(device.values),
    }
