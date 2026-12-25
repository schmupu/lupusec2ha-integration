"""Shutters."""

from dataclasses import dataclass
from typing import Any, Final, override

from homeassistant.components.cover import CoverEntity, CoverEntityDescription
from homeassistant.components.cover.const import CoverDeviceClass, CoverEntityFeature
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api.commands import Movement, Shutter
from .api.models import Device
from .const import Control
from .coordinator import LupusecConfigEntry
from .entity import LupusecDescription, LupusecEntity, async_add_lupusec_entities

PARALLEL_UPDATES = 0  # the commander takes care of the order


@dataclass(frozen=True, kw_only=True)
class LupusecCoverDescription(LupusecDescription, CoverEntityDescription):
    """Describes a shutter."""


_SHUTTER: Final = LupusecCoverDescription(
    key="cover",
    device_class=CoverDeviceClass.SHUTTER,
    control=Control.COVER,
    value_fn=lambda _device: True,  # exists even though nothing is reported
)


def descriptions(device: Device) -> tuple[LupusecCoverDescription, ...]:
    """All covers a device can have."""
    return (_SHUTTER,) if device.family == "type_shutter" else ()


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LupusecConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the shutters."""
    async_add_lupusec_entities(
        entry, async_add_entities, Platform.COVER, LupusecCover, descriptions
    )


class LupusecCover(LupusecEntity, CoverEntity):
    """A shutter relay. It reports no usable state, so the last command counts."""

    _attr_name = None
    _attr_assumed_state = True
    _attr_is_closed = None
    _attr_supported_features = (
        CoverEntityFeature.OPEN | CoverEntityFeature.CLOSE | CoverEntityFeature.STOP
    )
    entity_description: LupusecCoverDescription

    @override
    async def async_open_cover(self, **kwargs: Any) -> None:
        await self.async_send(Shutter(Movement.UP))
        self._attr_is_closed = False
        self.async_write_ha_state()

    @override
    async def async_close_cover(self, **kwargs: Any) -> None:
        await self.async_send(Shutter(Movement.DOWN))
        self._attr_is_closed = True
        self.async_write_ha_state()

    @override
    async def async_stop_cover(self, **kwargs: Any) -> None:
        await self.async_send(Shutter(Movement.STOP))
