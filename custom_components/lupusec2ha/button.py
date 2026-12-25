"""Buttons of the appliances an IR remote controls."""

from dataclasses import dataclass
import re
from typing import Final, override

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api.commands import PressButton
from .api.models import Device
from .const import Control
from .coordinator import LupusecConfigEntry, LupusecCoordinator
from .entity import LupusecDescription, LupusecEntity, async_add_lupusec_entities, value

PARALLEL_UPDATES = 0  # the commander takes care of the order

_BUTTON: Final = re.compile(r"mode_(\d+)")


@dataclass(frozen=True, kw_only=True)
class LupusecButtonDescription(LupusecDescription, ButtonEntityDescription):
    """Describes a button."""

    number: int


def descriptions(device: Device) -> list[LupusecButtonDescription]:
    """One per button that has a name in the panel."""
    if device.family != "type_ir_appliance":
        return []
    return [
        LupusecButtonDescription(
            key=key,
            translation_key="ir",
            control=Control.REMOTE,
            value_fn=value(key),
            number=int(match[1]),
        )
        for key in device.values
        if (match := _BUTTON.fullmatch(key))
    ]


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LupusecConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the buttons."""
    async_add_lupusec_entities(
        entry, async_add_entities, Platform.BUTTON, LupusecButton, descriptions
    )


class LupusecButton(LupusecEntity, ButtonEntity):
    """A button, named like in the panel."""

    entity_description: LupusecButtonDescription

    def __init__(
        self,
        coordinator: LupusecCoordinator,
        device: Device,
        description: LupusecButtonDescription,
    ) -> None:
        """Initialize."""
        super().__init__(coordinator, device, description)
        self._attr_name = str(description.value_fn(device))

    @property
    @override
    def available(self) -> bool:
        """The button still has a name in the panel."""
        return super().available and self.panel_value is not None

    @override
    async def async_press(self) -> None:
        await self.async_send(PressButton(self.entity_description.number))
