"""Switches."""

from dataclasses import dataclass
from typing import Any, Final, override

from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.components.switch.const import SwitchDeviceClass
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api.commands import Power
from .api.models import Device
from .const import Control
from .coordinator import LupusecConfigEntry
from .entity import LupusecDescription, LupusecEntity, async_add_lupusec_entities, value

PARALLEL_UPDATES = 0  # the commander takes care of the order


@dataclass(frozen=True, kw_only=True)
class LupusecSwitchDescription(LupusecDescription, SwitchEntityDescription):
    """Describes a switch."""


_RELAY: Final = LupusecSwitchDescription(
    key="relay",
    device_class=SwitchDeviceClass.OUTLET,
    control=Control.SWITCH,
    value_fn=value("status_ex"),
)
_FAMILIES: Final = {"type_switch", "type_pswitch", "type_switch_power"}


def descriptions(device: Device) -> tuple[LupusecSwitchDescription, ...]:
    """All switches a device can have."""
    return (_RELAY,) if device.family in _FAMILIES else ()


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LupusecConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the switches."""
    async_add_lupusec_entities(
        entry, async_add_entities, Platform.SWITCH, LupusecSwitch, descriptions
    )


class LupusecSwitch(LupusecEntity, SwitchEntity):
    """A switched socket or relay."""

    _attr_name = None
    entity_description: LupusecSwitchDescription

    @property
    @override
    def is_on(self) -> bool | None:
        current = self.panel_value
        return None if current is None else bool(current)

    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.async_send(Power(True))

    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.async_send(Power(False))
