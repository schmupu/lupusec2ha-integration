"""Prototype: move registry entries between MQTT and lupusec2ha.

Both directions expect that the entities are not loaded at the moment.
"""

from dataclasses import dataclass

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr, entity_registry as er

from custom_components.lupusec2ha.const import DOMAIN

MQTT = "mqtt"
# Start of every unique_id and device identifier of the add-on.
ADDON_PREFIX = "lupusec2ha_"


@dataclass(frozen=True)
class Record:
    """What was moved, enough to move it back."""

    entity_ids: tuple[str, ...]
    device_ids: tuple[str, ...]


@callback
def async_find(hass: HomeAssistant, config_entry_id: str, domain: str) -> Record:
    """Find the add-on's entities and devices of a config entry."""
    entities = er.async_entries_for_config_entry(er.async_get(hass), config_entry_id)
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), config_entry_id)
    return Record(
        entity_ids=tuple(
            e.entity_id for e in entities if e.unique_id.startswith(ADDON_PREFIX)
        ),
        device_ids=tuple(
            d.id
            for d in devices
            if any(
                i[0] == domain and i[1].startswith(ADDON_PREFIX) for i in d.identifiers
            )
        ),
    )


@callback
def async_move_entities(
    hass: HomeAssistant, record: Record, platform: str, config_entry_id: str
) -> None:
    """Give the entities a new platform and config entry, keeping the unique_id."""
    registry = er.async_get(hass)
    for entity_id in record.entity_ids:
        entry = registry.async_get(entity_id)
        assert entry is not None
        # The registry does not check this when only the platform changes.
        assert not registry.async_get_entity_id(
            entry.domain, platform, entry.unique_id
        ), entry.unique_id
        # No new_unique_id: the registry rejects the current one as "already in use".
        registry.async_update_entity_platform(
            entity_id, platform, new_config_entry_id=config_entry_id
        )


@callback
def async_move_devices(
    hass: HomeAssistant,
    record: Record,
    old_domain: str,
    new_domain: str,
    config_entry_id: str,
) -> None:
    """Give the devices a new config entry and identifier domain."""
    registry = dr.async_get(hass)
    for device_id in record.device_ids:
        device = registry.async_get(device_id)
        assert device is not None
        registry.async_update_device(
            device_id,
            new_config_entry_id=config_entry_id,
            new_identifiers={
                (new_domain if domain == old_domain else domain, identifier)
                for domain, identifier in device.identifiers
            },
        )


@callback
def async_mark_unavailable(hass: HomeAssistant, record: Record) -> None:
    """Give every enabled entity the state ``unavailable``, ``restored: true``.

    Unloading for a discovery migration removes the state completely. Without this
    a new entity appears "from nothing", which ``not_from: unavailable`` lets
    through.
    """
    registry = er.async_get(hass)
    for entity_id in record.entity_ids:
        entry = registry.async_get(entity_id)
        assert entry is not None
        if not entry.disabled:
            entry.write_unavailable_state(hass)


@callback
def async_to_integration(
    hass: HomeAssistant, mqtt_entry_id: str, new_entry_id: str
) -> Record:
    """MQTT to lupusec2ha. Entities first, then devices."""
    record = async_find(hass, mqtt_entry_id, MQTT)
    async_move_entities(hass, record, DOMAIN, new_entry_id)
    async_move_devices(hass, record, MQTT, DOMAIN, new_entry_id)
    return record


@callback
def async_to_mqtt(hass: HomeAssistant, record: Record, mqtt_entry_id: str) -> None:
    """The way back, from the record of the way there."""
    async_move_entities(hass, record, MQTT, mqtt_entry_id)
    async_move_devices(hass, record, DOMAIN, MQTT, mqtt_entry_id)
