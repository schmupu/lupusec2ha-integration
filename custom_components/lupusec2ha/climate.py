"""Radiator thermostats."""

from dataclasses import dataclass
from typing import Any, Final, override

from homeassistant.components.climate import ClimateEntity, ClimateEntityDescription
from homeassistant.components.climate.const import (
    ATTR_HVAC_MODE,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE, Platform, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api.commands import (
    MAX_SETPOINT,
    MIN_SETPOINT,
    Command,
    Setpoint,
    SetThermostatMode,
    ThermostatMode,
)
from .api.models import Device
from .const import Control
from .coordinator import LupusecConfigEntry
from .entity import LupusecDescription, LupusecEntity, async_add_lupusec_entities

PARALLEL_UPDATES = 0  # the commander takes care of the order

_MODES: Final = {
    HVACMode.OFF: ThermostatMode.OFF,
    HVACMode.HEAT: ThermostatMode.MANUAL,
    HVACMode.AUTO: ThermostatMode.AUTO,
}


@dataclass(frozen=True, kw_only=True)
class LupusecClimateDescription(LupusecDescription, ClimateEntityDescription):
    """Describes a thermostat."""


def _hvac_mode(device: Device) -> HVACMode | None:
    if device.values.get("off") is True:
        return HVACMode.OFF
    mode = device.values.get("mode")
    if mode is None:
        return None
    return HVACMode.AUTO if mode == 1 else HVACMode.HEAT


_THERMOSTAT: Final = LupusecClimateDescription(
    key="climate", control=Control.CLIMATE, value_fn=_hvac_mode
)


def descriptions(device: Device) -> tuple[LupusecClimateDescription, ...]:
    """All climate entities a device can have."""
    return (_THERMOSTAT,) if device.family == "type_thermostat" else ()


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LupusecConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the thermostats."""
    async_add_lupusec_entities(
        entry, async_add_entities, Platform.CLIMATE, LupusecClimate, descriptions
    )


class LupusecClimate(LupusecEntity, ClimateEntity):
    """A radiator thermostat.

    Home Assistant 2026.12 reads the native_ names and drops the others in 2027.11;
    2026.10 only knows the others. They can go once 2026.12 is the minimum.
    """

    _attr_name = None
    _attr_hvac_modes = list(_MODES)  # noqa: RUF012
    _attr_min_temp = MIN_SETPOINT
    _attr_max_temp = MAX_SETPOINT
    _attr_target_temperature_step = 0.5
    _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )
    entity_description: LupusecClimateDescription

    def _number(self, key: str) -> float | None:
        current = self.device.values.get(key) if self.device else None
        return current if isinstance(current, int | float) else None

    @property
    @override
    def hvac_mode(self) -> HVACMode | None:
        return _hvac_mode(self.device) if self.device else None

    @property
    @override
    def hvac_action(self) -> HVACAction:
        if self.hvac_mode is HVACMode.OFF:
            return HVACAction.OFF
        return HVACAction.HEATING if self._number("valve") else HVACAction.IDLE

    @property
    def native_current_temperature(self) -> float | None:
        """The measured temperature."""
        return self._number("actual_temperature")

    @property
    def native_target_temperature(self) -> float | None:
        """The temperature to reach."""
        return self._number("set_temperature")

    @property
    @override
    def current_temperature(self) -> float | None:
        return self.native_current_temperature

    @property
    @override
    def target_temperature(self) -> float | None:
        return self.native_target_temperature

    @override
    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        await self.async_send(SetThermostatMode(_MODES[hvac_mode]))

    @override
    async def async_set_temperature(self, **kwargs: Any) -> None:
        commands: list[Command] = []
        if hvac_mode := kwargs.get(ATTR_HVAC_MODE):
            commands.append(SetThermostatMode(_MODES[hvac_mode]))
        if (celsius := kwargs.get(ATTR_TEMPERATURE)) is not None:
            commands.append(Setpoint(celsius))
        await self.async_send(*commands)
