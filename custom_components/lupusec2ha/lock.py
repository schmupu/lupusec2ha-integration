"""Nuki locks."""

from dataclasses import dataclass
from typing import Any, Final, override

from homeassistant.components.lock import LockEntity, LockEntityDescription
from homeassistant.components.lock.const import LockEntityFeature
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api.commands import LockAction, MoveLock
from .api.models import Device, NukiState
from .const import Control
from .coordinator import LupusecConfigEntry
from .entity import LupusecDescription, LupusecEntity, async_add_lupusec_entities, value

PARALLEL_UPDATES = 0  # the commander takes care of the order


@dataclass(frozen=True, kw_only=True)
class LupusecLockDescription(LupusecDescription, LockEntityDescription):
    """Describes a lock."""


_LOCK: Final = LupusecLockDescription(
    key="door_lock", control=Control.LOCK, value_fn=value("nuki_state")
)


def descriptions(device: Device) -> tuple[LupusecLockDescription, ...]:
    """All locks a device can have."""
    return (_LOCK,) if device.family == "type_nuki" else ()


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LupusecConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the locks."""
    async_add_lupusec_entities(
        entry, async_add_entities, Platform.LOCK, LupusecLock, descriptions
    )


class LupusecLock(LupusecEntity, LockEntity):
    """A Nuki lock. It takes 10 to 14 seconds to move.

    Opening the door shows as unlocking too: Apple Home does not know "opening".
    """

    _attr_name = None
    _attr_supported_features = LockEntityFeature.OPEN
    entity_description: LupusecLockDescription

    @property
    @override
    def is_locked(self) -> bool | None:
        match self.panel_value:
            case NukiState.LOCKED:
                return True
            case (
                NukiState.UNLOCKED
                | NukiState.DOOR_OPEN
                | NukiState.LOCKING
                | NukiState.UNLOCKING
            ):
                return False
        return None

    @property
    @override
    def is_locking(self) -> bool:
        return self.panel_value == NukiState.LOCKING

    @property
    @override
    def is_unlocking(self) -> bool:
        return self.panel_value == NukiState.UNLOCKING

    @property
    @override
    def is_open(self) -> bool:
        return self.panel_value == NukiState.DOOR_OPEN

    @override
    async def async_lock(self, **kwargs: Any) -> None:
        await self.async_send(MoveLock(LockAction.LOCK))

    @override
    async def async_unlock(self, **kwargs: Any) -> None:
        await self.async_send(MoveLock(LockAction.UNLOCK))

    @override
    async def async_open(self, **kwargs: Any) -> None:
        await self.async_send(MoveLock(LockAction.OPEN))
