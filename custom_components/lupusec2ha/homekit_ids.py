"""Keep the accessories in Apple Home when entities change hands.

A HomeKit bridge numbers its accessories, and Apple Home ties rooms and scenes to
these numbers. Home Assistant stores each under "<platform>.<domain>.<unique id>", so
an entity that changes its platform would come back as a new accessory.

The number is first added under the new name and the old name dropped only once the
entity has moved. Whatever happens in between, both sides find the same number.
"""

import asyncio
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager
from copy import deepcopy
from dataclasses import dataclass
import logging
from typing import Any, Final, override

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store

from .errors import MigrationError

_LOGGER = logging.getLogger(__name__)

HOMEKIT: Final = "homekit"
_VERSION: Final = 1
_ALLOCATIONS: Final = "allocations"
_TYPES: Final = "accessory_types"
FLUSH_TIME: Final = 3.0
"""A bridge saves with a delay of two seconds, even after it was stopped."""


@dataclass(frozen=True, slots=True)
class Accessory:
    """An entity that a bridge may offer."""

    domain: str
    unique_id: str
    entity_id: str

    def key(self, platform: str) -> str:
        """The name under which a bridge stores the entity."""
        return f"{platform}.{self.domain}.{self.unique_id}"

    def number(self, allocations: dict[str, int], platform: str) -> int | None:
        """Look the number up the way the bridge does; old ones are by entity id."""
        return allocations.get(self.key(platform), allocations.get(self.entity_id))


class _AidStore(Store[dict[str, Any]]):
    """Refuses to convert: a layout this code does not know must stay as it is."""

    @override
    async def _async_migrate_func(
        self, old_major_version: int, old_minor_version: int, old_data: dict[str, Any]
    ) -> dict[str, Any]:
        raise MigrationError("homekit_unknown")


def _store(hass: HomeAssistant, bridge: ConfigEntry) -> _AidStore:
    return _AidStore(hass, _VERSION, f"{HOMEKIT}.{bridge.entry_id}.aids")


async def _load(hass: HomeAssistant, bridge: ConfigEntry) -> dict[str, Any]:
    try:
        data: Any = await _store(hass, bridge).async_load()
    except MigrationError:
        raise
    except HomeAssistantError as err:
        raise MigrationError("homekit_unknown") from err
    if data is None:  # never started
        return {_ALLOCATIONS: {}}
    if not (
        isinstance(data, dict)
        and isinstance(numbers := data.setdefault(_ALLOCATIONS, {}), dict)
        and all(type(number) is int for number in numbers.values())
        and isinstance(data.get(_TYPES, {}), dict)
    ):
        raise MigrationError("homekit_unknown")
    return data


async def async_find_bridges(
    hass: HomeAssistant, platform: str, accessories: Iterable[Accessory]
) -> dict[str, int]:
    """Bridges that offer any of these, by entry id, and how many. Changes nothing."""
    accessories = list(accessories)
    found = {
        bridge.entry_id: sum(
            accessory.number(data[_ALLOCATIONS], platform) is not None
            for accessory in accessories
        )
        for bridge in hass.config_entries.async_entries(HOMEKIT)
        for data in [await _load(hass, bridge)]
    }
    return {entry_id: count for entry_id, count in found.items() if count}


@asynccontextmanager
async def async_kept(
    hass: HomeAssistant, source: str, target: str, accessories: Iterable[Accessory]
) -> AsyncIterator[int]:
    """Stop the bridges, carry the numbers over and start the bridges again.

    The entities are to be moved inside. Yields how many numbers are carried over.
    Raises before anything has changed if that is not possible.
    """
    accessories = list(accessories)
    affected = await async_find_bridges(hass, source, accessories)
    bridges = [
        bridge
        for bridge in hass.config_entries.async_entries(HOMEKIT)
        if bridge.entry_id in affected
    ]
    stopped: list[ConfigEntry] = []
    before: dict[str, dict[str, Any]] = {}
    try:
        for bridge in bridges:
            if await _stop(hass, bridge):
                stopped.append(bridge)
        if stopped:
            await asyncio.sleep(FLUSH_TIME)
        for bridge in bridges:
            before[bridge.entry_id] = data = await _load(hass, bridge)
            await _save(hass, bridge, _with_target(data, source, target, accessories))
        yield sum(affected.values())
    finally:
        try:
            for bridge in bridges:
                if original := before.get(bridge.entry_id):
                    data = _tidied(hass, original, source, target, accessories)
                    await _save(hass, bridge, data)
        except HomeAssistantError:
            # Both names are still there, so the bridge finds its numbers.
            _LOGGER.exception("Old accessory numbers were not removed")
        finally:
            for bridge in stopped:
                await hass.config_entries.async_setup(bridge.entry_id)


async def _stop(hass: HomeAssistant, bridge: ConfigEntry) -> bool:
    """Stop a bridge; it would overwrite the file. Returns whether it was running."""
    if bridge.state in (ConfigEntryState.LOADED, ConfigEntryState.SETUP_RETRY):
        if await hass.config_entries.async_unload(bridge.entry_id):
            return True
    elif bridge.state in (
        ConfigEntryState.NOT_LOADED,
        ConfigEntryState.SETUP_ERROR,
        ConfigEntryState.MIGRATION_ERROR,
    ):
        return False
    raise MigrationError("homekit_not_stopped")


async def _save(hass: HomeAssistant, bridge: ConfigEntry, data: dict[str, Any]) -> None:
    """Save and read again; the bridge must not start with anything else."""
    await _store(hass, bridge).async_save(data)
    if await _load(hass, bridge) != data:
        raise MigrationError("homekit_not_saved")


def _with_target(
    data: dict[str, Any], source: str, target: str, accessories: Iterable[Accessory]
) -> dict[str, Any]:
    data = deepcopy(data)
    numbers, types = data[_ALLOCATIONS], data.get(_TYPES, {})
    for accessory in accessories:
        number = accessory.number(numbers, source)
        if number is None:
            continue
        # Also over a number of its own, which belonged to a duplicate.
        old, new = accessory.key(source), accessory.key(target)
        numbers[new] = number
        kind = types.get(old, types.get(accessory.entity_id))
        types.pop(new, None)
        if kind is not None:
            types[new] = kind
    return data


def _tidied(
    hass: HomeAssistant,
    original: dict[str, Any],
    source: str,
    target: str,
    accessories: Iterable[Accessory],
) -> dict[str, Any]:
    """Drop the name that is no longer used, judging by who owns the entity now.

    If the other side ever created the entity again, both would claim one number.
    """
    registry = er.async_get(hass)
    data = _with_target(original, source, target, accessories)
    for accessory in accessories:
        if accessory.number(original[_ALLOCATIONS], source) is None:
            continue
        moved = not registry.async_get_entity_id(
            accessory.domain, source, accessory.unique_id
        )
        key = accessory.key(source if moved else target)
        for section in (_ALLOCATIONS, _TYPES):
            if moved:
                data.get(section, {}).pop(key, None)
            elif key in original.get(section, {}):
                data[section][key] = original[section][key]
            else:
                data.get(section, {}).pop(key, None)
    return data
