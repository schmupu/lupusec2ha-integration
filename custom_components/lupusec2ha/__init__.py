"""The lupusec2ha integration."""

from typing import Final

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from .api.models import PANEL_ID
from .const import DOMAIN
from .coordinator import LupusecConfigEntry, LupusecCoordinator, create_client
from .entity import device_fields, node_id
from .migration import async_forget

PLATFORMS: Final = [
    Platform.ALARM_CONTROL_PANEL,
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CLIMATE,
    Platform.COVER,
    Platform.LIGHT,
    Platform.LOCK,
    Platform.NUMBER,
    Platform.SENSOR,
    Platform.SWITCH,
]


async def async_setup_entry(hass: HomeAssistant, entry: LupusecConfigEntry) -> bool:
    """Connect to the panel and create its entities."""
    coordinator = LupusecCoordinator(hass, entry, create_client(hass, entry.data))
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    # First, because all other devices refer to it.
    panel = coordinator.data.device(PANEL_ID)
    assert panel is not None  # noqa: S101
    coordinator.panel_device_id = (
        dr.async_get(hass)
        .async_get_or_create(
            config_entry_id=entry.entry_id, **device_fields(coordinator, panel)
        )
        .id
    )
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: LupusecConfigEntry) -> bool:
    """Unload; the coordinator stops with the entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: LupusecConfigEntry) -> None:
    """Forget what was moved here from the add-on."""
    await async_forget(hass, entry)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: LupusecConfigEntry, device_entry: dr.DeviceEntry
) -> bool:
    """Let the user delete a device the panel no longer reports."""
    coordinator = entry.runtime_data
    nodes = {name for domain, name in device_entry.identifiers if domain == DOMAIN}
    if nodes & {node_id(entry, d.id) for d in coordinator.data.all_devices()}:
        return False
    # Should it ever come back, its entities are created again.
    coordinator.known_entities = {
        unique_id
        for unique_id in coordinator.known_entities
        if not any(unique_id.startswith(f"{node}_") for node in nodes)
    }
    return True
