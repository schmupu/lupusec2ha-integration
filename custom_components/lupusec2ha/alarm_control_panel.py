"""The two areas of the panel.

Shown is only what the panel reports, never what a command should lead to: an
automation could unlock a door although disarming failed.
"""

from dataclasses import dataclass
from typing import Final, override

from homeassistant.components.alarm_control_panel import (
    AlarmControlPanelEntity,
    AlarmControlPanelEntityDescription,
)
from homeassistant.components.alarm_control_panel.const import (
    AlarmControlPanelEntityFeature,
    AlarmControlPanelState,
    CodeFormat,
)
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api.commands import AlarmMode, SetAlarmMode
from .api.models import Device
from .const import DOMAIN, Control
from .coordinator import LupusecConfigEntry, LupusecCoordinator
from .entity import (
    LupusecDescription,
    LupusecEntity,
    ValueFn,
    async_add_lupusec_entities,
)

PARALLEL_UPDATES = 0  # the commander takes care of the order

# The panel has no names for its home modes. Its keypad uses Home 1 for the night.
_STATES: Final = {
    AlarmMode.DISARMED: AlarmControlPanelState.DISARMED,
    AlarmMode.ARMED: AlarmControlPanelState.ARMED_AWAY,
    AlarmMode.HOME_1: AlarmControlPanelState.ARMED_NIGHT,
    AlarmMode.HOME_2: AlarmControlPanelState.ARMED_HOME,
    AlarmMode.HOME_3: AlarmControlPanelState.ARMED_CUSTOM_BYPASS,
}


@dataclass(frozen=True, kw_only=True)
class LupusecAlarmDescription(LupusecDescription, AlarmControlPanelEntityDescription):
    """Describes an area."""

    area: int


def _state(area: int) -> ValueFn:
    def state(device: Device) -> str | None:
        if device.values.get(f"alarm{area}") is True:
            return AlarmControlPanelState.TRIGGERED
        mode = device.values.get(f"mode{area}")
        return next((s for m, s in _STATES.items() if m == mode), None)

    return state


_AREAS: Final = tuple(
    LupusecAlarmDescription(
        key=f"arm{area}", area=area, control=Control.ALARM, value_fn=_state(area)
    )
    for area in (1, 2)
)


def descriptions(device: Device) -> tuple[LupusecAlarmDescription, ...]:
    """The areas of the panel."""
    return _AREAS if device.family == "panel" else ()


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LupusecConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the areas."""
    async_add_lupusec_entities(
        entry,
        async_add_entities,
        Platform.ALARM_CONTROL_PANEL,
        LupusecAlarm,
        descriptions,
    )


class LupusecAlarm(LupusecEntity, AlarmControlPanelEntity):
    """An area that can be armed. Home 1, 2 and 3 are night, home and custom."""

    _attr_supported_features = (
        AlarmControlPanelEntityFeature.ARM_AWAY
        | AlarmControlPanelEntityFeature.ARM_HOME
        | AlarmControlPanelEntityFeature.ARM_NIGHT
        | AlarmControlPanelEntityFeature.ARM_CUSTOM_BYPASS
    )
    entity_description: LupusecAlarmDescription

    def __init__(
        self,
        coordinator: LupusecCoordinator,
        device: Device,
        description: LupusecAlarmDescription,
    ) -> None:
        """Initialize."""
        super().__init__(coordinator, device, description)
        guard = coordinator.code_guard
        self._attr_code_arm_required = guard.needed
        if guard.needed:
            self._attr_code_format = (
                CodeFormat.NUMBER if guard.numeric else CodeFormat.TEXT
            )

    @property
    @override
    def alarm_state(self) -> AlarmControlPanelState | None:
        current = self.panel_value
        return None if current is None else AlarmControlPanelState(str(current))

    @override
    async def async_alarm_disarm(self, code: str | None = None) -> None:
        await self._set_mode(AlarmMode.DISARMED, code)

    @override
    async def async_alarm_arm_away(self, code: str | None = None) -> None:
        await self._set_mode(AlarmMode.ARMED, code)

    @override
    async def async_alarm_arm_home(self, code: str | None = None) -> None:
        await self._set_mode(AlarmMode.HOME_2, code)

    @override
    async def async_alarm_arm_night(self, code: str | None = None) -> None:
        await self._set_mode(AlarmMode.HOME_1, code)

    @override
    async def async_alarm_arm_custom_bypass(self, code: str | None = None) -> None:
        await self._set_mode(AlarmMode.HOME_3, code)

    async def _set_mode(self, mode: AlarmMode, code: str | None) -> None:
        """Returns once the panel reports the mode, so that a script can rely on it."""
        await self.coordinator.code_guard.async_check(code)
        area = self.entity_description.area
        await self.async_send(SetAlarmMode(area, mode))
        if not await self.coordinator.async_confirm(
            self._device_id, f"mode{area}", mode
        ):
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="alarm_not_confirmed"
            )
