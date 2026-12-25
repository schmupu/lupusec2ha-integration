"""Buttons of the appliances an IR remote controls, and the door opener of a lock."""

from dataclasses import dataclass
import re
from typing import Final, override

from homeassistant.components.button import ButtonEntity, ButtonEntityDescription
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api.commands import Command, LockAction, MoveLock, PressButton
from .api.models import Device
from .const import Control
from .coordinator import LupusecConfigEntry, LupusecCoordinator
from .entity import LupusecDescription, LupusecEntity, async_add_lupusec_entities, value

PARALLEL_UPDATES = 0  # the commander takes care of the order

_BUTTON: Final = re.compile(r"mode_(\d+)")


@dataclass(frozen=True, kw_only=True)
class LupusecButtonDescription(LupusecDescription, ButtonEntityDescription):
    """Describes a button."""

    command: Command


# Home Assistant hides "open" in the details of a lock.
_OPEN_DOOR: Final = LupusecButtonDescription(
    key="door_open",
    control=Control.LOCK,
    value_fn=lambda _device: True,
    command=MoveLock(LockAction.OPEN),
)


def descriptions(device: Device) -> list[LupusecButtonDescription]:
    """One per IR button that has a name in the panel; one per lock."""
    if device.family == "type_nuki":
        return [_OPEN_DOOR]
    if device.family != "type_ir_appliance":
        return []
    return [
        LupusecButtonDescription(
            key=key,
            translation_key="ir",
            control=Control.REMOTE,
            value_fn=value(key),
            command=PressButton(int(match[1])),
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
    """A button. Those of an IR remote are named like in the panel."""

    entity_description: LupusecButtonDescription

    def __init__(
        self,
        coordinator: LupusecCoordinator,
        device: Device,
        description: LupusecButtonDescription,
    ) -> None:
        """Initialize."""
        super().__init__(coordinator, device, description)
        if isinstance(description.command, PressButton):
            self._attr_name = str(description.value_fn(device))

    @property
    @override
    def available(self) -> bool:
        """The button still has a name in the panel."""
        return super().available and self.panel_value is not None

    @override
    async def async_press(self) -> None:
        await self.async_send(self.entity_description.command)
