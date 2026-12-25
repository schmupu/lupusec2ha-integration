"""Sensors: measured values, operating modes and signal strength."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Final, override

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    DEGREE,
    LIGHT_LUX,
    PERCENTAGE,
    EntityCategory,
    Platform,
    UnitOfEnergy,
    UnitOfPower,
    UnitOfPressure,
    UnitOfRatio,
    UnitOfSoundPressure,
    UnitOfSpeed,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api.models import Device, Scalar
from .const import Control
from .coordinator import LupusecConfigEntry
from .entity import (
    LupusecDescription,
    LupusecEntity,
    ValueFn,
    async_add_lupusec_entities,
    value,
)

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class LupusecSensorDescription(SensorEntityDescription, LupusecDescription):
    """Describes a sensor."""


def _measurement(
    key: str,
    source: str,
    device_class: SensorDeviceClass | None,
    unit: str,
    *,
    translation_key: str | None = None,
) -> LupusecSensorDescription:
    return LupusecSensorDescription(
        key=key,
        translation_key=translation_key,
        device_class=device_class,
        native_unit_of_measurement=unit,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=value(source),
    )


def _enum(
    key: str,
    states: Mapping[int, str],
    value_fn: ValueFn,
    hidden_by: Control | None = None,
) -> LupusecSensorDescription:
    return LupusecSensorDescription(
        key=key,
        device_class=SensorDeviceClass.ENUM,
        options=list(states.values()),
        value_fn=value_fn,
        hidden_by=hidden_by,
    )


def _named(source: str, states: Mapping[int, str]) -> ValueFn:
    """Give a number its name; numbers without one are unknown."""

    def name(device: Device) -> str | None:
        number = device.values.get(source)
        return states.get(number) if isinstance(number, int) else None

    return name


_THERMOSTAT_MODES: Final = {0: "manual", 1: "auto", 2: "off"}
_LOCK_STATES: Final = {0: "open", 1: "locked", 3: "unlocked"}
_ARM_MODES: Final = {0: "disarmed", 1: "armed", 2: "home1", 3: "home2", 4: "home3"}


def _thermostat_mode(device: Device) -> Scalar | None:
    if device.values.get("off") is True:
        return "off"
    return _named("mode", _THERMOSTAT_MODES)(device)


_SIGNAL: Final = LupusecSensorDescription(
    key="signal",
    state_class=SensorStateClass.MEASUREMENT,
    entity_category=EntityCategory.DIAGNOSTIC,
    entity_registry_enabled_default=False,
    value_fn=value("rssi"),
)
# The kind of alarm as text: "doorbell", "burglar", ... or "none".
_ALARM_TYPE: Final = LupusecSensorDescription(
    key="alarm_type",
    entity_category=EntityCategory.DIAGNOSTIC,
    entity_registry_enabled_default=False,
    value_fn=value("alarm_type"),
)
_TEMPERATURE: Final = _measurement(
    "temperature",
    "actual_temperature",
    SensorDeviceClass.TEMPERATURE,
    UnitOfTemperature.CELSIUS,
)
_HUMIDITY: Final = _measurement(
    "humidity", "actual_humidity", SensorDeviceClass.HUMIDITY, PERCENTAGE
)
_METER: Final = (
    _measurement("power", "power", SensorDeviceClass.POWER, UnitOfPower.WATT),
    LupusecSensorDescription(
        key="energy",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        state_class=SensorStateClass.TOTAL_INCREASING,
        value_fn=value("powertotal"),
    ),
)
_BRIGHTNESS: Final = replace(
    _measurement("level", "level", None, PERCENTAGE, translation_key="brightness"),
    hidden_by=Control.LIGHT,
)

_FAMILIES: Final[dict[str, tuple[LupusecSensorDescription, ...]]] = {
    **dict.fromkeys(
        (
            "type_contact",
            "type_sensor_water",
            "type_motion",
            "type_sensor_fire",
            "type_heatdetector",
            "type_sensor_co",
            "type_sensor_glas",
            "type_shock_sensor",
            "type_panic_button",
            "type_siren",
            "type_statusanzeige",
            "type_repeater",
            "type_smart_switch",
        ),
        (_ALARM_TYPE,),
    ),
    "type_raumsensor54": (
        _TEMPERATURE,
        _HUMIDITY,
        _measurement(
            "pressure",
            "actual_air_pressure",
            SensorDeviceClass.PRESSURE,
            UnitOfPressure.HPA,
        ),
        _measurement(
            "co2",
            "actual_co2",
            SensorDeviceClass.CO2,
            UnitOfRatio.PARTS_PER_MILLION,
        ),
        _measurement(
            "noise",
            "actual_noise",
            SensorDeviceClass.SOUND_PRESSURE,
            UnitOfSoundPressure.DECIBEL,
        ),
        _measurement(
            "wind_speed",
            "actual_wind_strength",
            SensorDeviceClass.WIND_SPEED,
            UnitOfSpeed.KILOMETERS_PER_HOUR,
        ),
        _measurement(
            "gust_speed",
            "actual_gust_strength",
            SensorDeviceClass.WIND_SPEED,
            UnitOfSpeed.KILOMETERS_PER_HOUR,
        ),
        _measurement("wind_angle", "actual_wind_angle", None, DEGREE),
    ),
    "type_raumsensor20": (_TEMPERATURE,),
    "type_lightsensor": (
        _measurement(
            "illuminance", "actual_lux", SensorDeviceClass.ILLUMINANCE, LIGHT_LUX
        ),
        _TEMPERATURE,
        _HUMIDITY,
    ),
    "type_switch_power": _METER,
    "type_electric_meter": _METER,
    "type_dimmer": (_BRIGHTNESS,),
    "type_hue": (_BRIGHTNESS,),
    "type_shutter": (
        _measurement("level", "level", None, PERCENTAGE, translation_key="position"),
    ),
    "type_thermostat": (
        _TEMPERATURE,
        _measurement(
            "setpoint",
            "set_temperature",
            SensorDeviceClass.TEMPERATURE,
            UnitOfTemperature.CELSIUS,
        ),
        _measurement("valve", "valve", None, PERCENTAGE),
        _enum("mode", _THERMOSTAT_MODES, _thermostat_mode),
    ),
    "type_nuki": (
        _enum("lock", _LOCK_STATES, _named("nuki_state", _LOCK_STATES), Control.LOCK),
    ),
}

_PANEL: Final = (
    _enum("mode1", _ARM_MODES, _named("mode1", _ARM_MODES)),
    _enum("mode2", _ARM_MODES, _named("mode2", _ARM_MODES)),
    _SIGNAL,
)


def descriptions(device: Device) -> tuple[LupusecSensorDescription, ...]:
    """All sensors a device can have."""
    if device.family == "panel":
        return _PANEL
    if device.family == "type_ir_appliance":
        return ()
    return (*_FAMILIES.get(device.family, ()), _SIGNAL)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LupusecConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the sensors."""
    async_add_lupusec_entities(
        entry, async_add_entities, Platform.SENSOR, LupusecSensor, descriptions
    )


class LupusecSensor(LupusecEntity, SensorEntity):
    """A sensor."""

    entity_description: LupusecSensorDescription

    @property
    @override
    def native_value(self) -> int | float | str | None:
        return self.panel_value
