"""Temperature offset of thermostats."""

from dataclasses import dataclass
from typing import Final, override

from homeassistant.components.number import NumberEntity, NumberEntityDescription
from homeassistant.components.number.const import NumberMode
from homeassistant.const import EntityCategory, Platform, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api.commands import MAX_OFFSET, TemperatureOffset
from .api.models import Device
from .const import Control
from .coordinator import LupusecConfigEntry
from .entity import LupusecDescription, LupusecEntity, async_add_lupusec_entities, value

PARALLEL_UPDATES = 0  # the commander takes care of the order


@dataclass(frozen=True, kw_only=True)
class LupusecNumberDescription(NumberEntityDescription, LupusecDescription):
    """Describes a number."""


_OFFSET: Final = LupusecNumberDescription(
    key="offset",
    control=Control.CLIMATE,
    entity_category=EntityCategory.CONFIG,
    # No device class: a temperature would be converted, but this is a difference.
    native_unit_of_measurement=UnitOfTemperature.CELSIUS,
    native_min_value=-MAX_OFFSET,
    native_max_value=MAX_OFFSET,
    native_step=0.5,
    mode=NumberMode.BOX,
    value_fn=value("thermo_offset"),
)


def descriptions(device: Device) -> tuple[LupusecNumberDescription, ...]:
    """All numbers a device can have."""
    return (_OFFSET,) if device.family == "type_thermostat" else ()


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LupusecConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the numbers."""
    async_add_lupusec_entities(
        entry, async_add_entities, Platform.NUMBER, LupusecNumber, descriptions
    )


class LupusecNumber(LupusecEntity, NumberEntity):
    """A setting of a thermostat."""

    entity_description: LupusecNumberDescription

    @property
    @override
    def native_value(self) -> float | None:
        current = self.panel_value
        return current if isinstance(current, int | float) else None

    @override
    async def async_set_native_value(self, value: float) -> None:
        await self.async_send(TemperatureOffset(value))
