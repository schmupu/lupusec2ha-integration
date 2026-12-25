"""What all entities have in common."""

from collections.abc import Callable, Iterable, Set as AbstractSet
from dataclasses import dataclass
import re
from typing import Any

from homeassistant.const import Platform
from homeassistant.core import callback
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api.commands import Command
from .api.models import PANEL_ID, Device, Scalar
from .const import CONF_INSTANCE, DOMAIN, Control
from .coordinator import LupusecConfigEntry, LupusecCoordinator

type ValueFn = Callable[[Device], Scalar | None]


@dataclass(frozen=True, kw_only=True)
class LupusecDescription(EntityDescription):
    """Describes an entity. The key is part of the unique_id and must never change.

    Without a ``translation_key`` the key itself names the entity.
    """

    value_fn: ValueFn
    control: Control | None = None
    """Only exists while this control is enabled."""
    hidden_by: Control | None = None
    """Read-only stand-in, only exists while this control is not enabled."""

    def offered_with(self, controls: AbstractSet[Control]) -> bool:
        """Whether the entity exists with these controls enabled."""
        return (
            self.control is None or self.control in controls
        ) and self.hidden_by not in controls


def value(key: str) -> ValueFn:
    """Return a value of the device as it is."""
    return lambda device: device.values.get(key)


def node_id(entry: LupusecConfigEntry, device_id: str) -> str:
    """Identify a device across all panels, exactly like the add-on does."""
    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "_", device_id)
    return f"{DOMAIN}_{entry.data[CONF_INSTANCE]}_{safe_id}"


def device_fields(coordinator: LupusecCoordinator, device: Device) -> dict[str, Any]:
    """Describe a device for the device registry.

    A plain dict, because ``DeviceInfo`` is one only up to Home Assistant 2026.10.
    """
    fields: dict[str, Any] = {
        "identifiers": {(DOMAIN, node_id(coordinator.config_entry, device.id))},
        "name": device.name,
        "manufacturer": "Lupus Electronic",
        "model": device.type_name,
        "configuration_url": coordinator.client.url,
    }
    if device.id != PANEL_ID:
        fields["serial_number"] = device.id
        if device.panel_id != device.id:
            fields["hw_version"] = device.panel_id
        if via := _via_device_id(coordinator, device):
            fields["via_device_id"] = via
    return fields


def _via_device_id(coordinator: LupusecCoordinator, device: Device) -> str | None:
    """The panel, or the IR remote an appliance belongs to."""
    parent = device.parent_id and coordinator.data.device(device.parent_id)
    if not parent:
        return coordinator.panel_device_id
    # Its own entities may not have been created yet.
    entry_id = coordinator.config_entry.entry_id
    return (
        dr.async_get(coordinator.hass)
        .async_get_or_create(
            config_entry_id=entry_id, **device_fields(coordinator, parent)
        )
        .id
    )


class LupusecEntity(CoordinatorEntity[LupusecCoordinator]):
    """An entity showing one value of a device."""

    _attr_has_entity_name = True
    entity_description: LupusecDescription

    def __init__(
        self,
        coordinator: LupusecCoordinator,
        device: Device,
        description: LupusecDescription,
    ) -> None:
        """Initialize."""
        super().__init__(coordinator)
        self.entity_description = description
        self._device_id = device.id
        self._attr_translation_key = description.translation_key or description.key
        self._attr_unique_id = _unique_id(coordinator, device, description)
        self._attr_device_info = DeviceInfo(
            **device_fields(coordinator, device)  # type: ignore[typeddict-item]
        )

    @property
    def available(self) -> bool:
        """The panel answers and still knows the device."""
        return super().available and self.device is not None

    @property
    def device(self) -> Device | None:
        """What is known about the device."""
        return self.coordinator.data.device(self._device_id)

    async def async_send(self, *commands: Command) -> None:
        """Control the device."""
        await self.coordinator.commander.async_send(self._device_id, *commands)

    @property
    def panel_value(self) -> Scalar | None:
        """The current value, ``None`` if the panel does not report it."""
        device = self.device
        return None if device is None else self.entity_description.value_fn(device)


def _unique_id(
    coordinator: LupusecCoordinator, device: Device, description: LupusecDescription
) -> str:
    return f"{node_id(coordinator.config_entry, device.id)}_{description.key}"


@callback
def _remove(registry: er.EntityRegistry, entity_id: str, device: Device) -> None:
    """Remove an entity, and an IR appliance along with its last button."""
    entry = registry.async_get(entity_id)
    registry.async_remove(entity_id)
    if (
        entry
        and entry.device_id
        and device.parent_id
        and not er.async_entries_for_device(
            registry, entry.device_id, include_disabled_entities=True
        )
    ):
        dr.async_get(registry.hass).async_remove_device(entry.device_id)


@callback
def async_add_lupusec_entities[DescriptionT: LupusecDescription](
    entry: LupusecConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
    platform: Platform,
    entity_class: Callable[[LupusecCoordinator, Device, DescriptionT], LupusecEntity],
    descriptions: Callable[[Device], Iterable[DescriptionT]],
) -> None:
    """Create the entities of a platform, now and whenever something new shows up.

    An entity appears with its first value. One that existed before is created even
    while its value is missing, so that it is unknown instead of gone. Entities the
    enabled controls rule out are removed; Home Assistant remembers their settings.
    """
    coordinator = entry.runtime_data
    registry = er.async_get(coordinator.hass)

    @callback
    def add_new() -> None:
        new = []
        for device in coordinator.data.all_devices():
            for description in descriptions(device):
                unique_id = _unique_id(coordinator, device, description)
                if unique_id in coordinator.known_entities:
                    continue
                entity_id = registry.async_get_entity_id(platform, DOMAIN, unique_id)
                if not description.offered_with(coordinator.controls):
                    if entity_id:
                        _remove(registry, entity_id, device)
                    continue
                if description.value_fn(device) is None and entity_id is None:
                    continue
                coordinator.known_entities.add(unique_id)
                new.append(entity_class(coordinator, device, description))
        if new:
            async_add_entities(new)

    entry.async_on_unload(coordinator.async_add_listener(add_new))
    add_new()
