"""The lupusec2ha integration."""

from homeassistant.core import HomeAssistant

from .coordinator import LupusecConfigEntry, LupusecCoordinator, create_client


async def async_setup_entry(hass: HomeAssistant, entry: LupusecConfigEntry) -> bool:
    """Connect to the panel. There are no platforms yet."""
    coordinator = LupusecCoordinator(hass, entry, create_client(hass, entry.data))
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    return True


async def async_unload_entry(hass: HomeAssistant, entry: LupusecConfigEntry) -> bool:
    """Unload; the coordinator stops with the entry."""
    return True
