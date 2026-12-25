"""Minimal entities of a future lupusec2ha, with the add-on's identities."""

from typing import Any

from homeassistant.components.alarm_control_panel import AlarmControlPanelEntity
from homeassistant.components.alarm_control_panel.const import AlarmControlPanelState
from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.components.button import ButtonEntity
from homeassistant.components.lock import LockEntity
from homeassistant.components.sensor import SensorEntity
from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from pytest_homeassistant_custom_component.common import (
    MockModule,
    MockPlatform,
    mock_integration,
    mock_platform,
)

from custom_components.lupusec2ha.const import DOMAIN

from .fake_addon import DISCOVERY, PANEL_NODE

PLATFORMS = [
    "alarm_control_panel",
    "binary_sensor",
    "button",
    "lock",
    "sensor",
    "switch",
]


class _Alarm(AlarmControlPanelEntity):
    _attr_code_arm_required = False


_CLASSES: dict[str, type[Entity]] = {
    "alarm_control_panel": _Alarm,
    "binary_sensor": BinarySensorEntity,
    "button": ButtonEntity,
    "lock": LockEntity,
    "sensor": SensorEntity,
    "switch": SwitchEntity,
}


def _entity(device: dict[str, Any], key: str, panel_id: str) -> Entity:
    config = device["config"]
    component = config["components"][key]
    platform = component["platform"]
    info = config["device"]
    value = device["state"].get(key)

    entity = _CLASSES[platform]()
    entity._attr_should_poll = False
    entity._attr_has_entity_name = True
    entity._attr_name = component["name"]
    entity._attr_unique_id = component["unique_id"]
    entity._attr_entity_registry_enabled_default = component.get(
        "enabled_by_default", True
    )
    if category := component.get("entity_category"):
        entity._attr_entity_category = EntityCategory(category)
    # MQTT's "via_device" names an identifier; DeviceInfo wants the device id.
    # As constructor arguments: in 2026.12 assigning keys of a DeviceInfo is deprecated.
    via: dict[str, Any] = {}
    if "via_device" in info:
        via["via_device_id"] = panel_id
    entity._attr_device_info = DeviceInfo(
        identifiers={(DOMAIN, info["identifiers"][0])},
        name=info["name"],
        manufacturer=info["manufacturer"],
        model=info["model"],
        **via,  # type: ignore[typeddict-item]
    )

    match entity:
        case AlarmControlPanelEntity():
            entity._attr_alarm_state = AlarmControlPanelState(value)
        case BinarySensorEntity() | SwitchEntity():
            entity._attr_is_on = value == "ON"
        case LockEntity():
            entity._attr_is_locked = value == "LOCKED"
        case SensorEntity():
            entity._attr_native_value = value
    return entity


def _platform(name: str) -> MockPlatform:
    async def async_setup_entry(
        hass: HomeAssistant,
        entry: ConfigEntry,
        async_add_entities: AddEntitiesCallback,
    ) -> None:
        panel = dr.async_get(hass).async_get_device_by_identifier(
            (DOMAIN, PANEL_NODE), entry.entry_id
        )
        assert panel is not None
        async_add_entities(
            _entity(device, key, panel.id)
            for device in DISCOVERY["devices"]
            for key, component in device["config"]["components"].items()
            if component["platform"] == name
        )

    return MockPlatform(async_setup_entry=async_setup_entry)


def register(hass: HomeAssistant) -> None:
    """Make Home Assistant use these entities for the domain lupusec2ha."""

    async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
        return True

    async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
        return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)

    # Like the real one a custom integration: Home Assistant 2026.12 treats the
    # return value of async_setup_entry differently for its own integrations.
    mock_integration(
        hass,
        MockModule(
            DOMAIN,
            async_setup_entry=async_setup_entry,
            async_unload_entry=async_unload_entry,
        ),
        built_in=False,
    )
    mock_platform(hass, f"{DOMAIN}.config_flow", None)
    for name in PLATFORMS:
        mock_platform(hass, f"{DOMAIN}.{name}", _platform(name))
