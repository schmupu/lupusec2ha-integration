"""Binary sensors: contacts, detectors and the condition of the devices."""

from dataclasses import dataclass
from typing import Final, override

from homeassistant.components.binary_sensor import (
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.components.binary_sensor.const import BinarySensorDeviceClass
from homeassistant.const import EntityCategory, Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api.models import Device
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
class LupusecBinarySensorDescription(BinarySensorEntityDescription, LupusecDescription):
    """Describes a binary sensor."""


def _inverted(key: str) -> ValueFn:
    """Turn "is fine" into "has a problem"."""

    def problem(device: Device) -> bool | None:
        ok = device.values.get(key)
        return None if ok is None else not ok

    return problem


def _diagnostic(
    key: str,
    device_class: BinarySensorDeviceClass,
    value_fn: ValueFn,
    *,
    enabled: bool = True,
) -> LupusecBinarySensorDescription:
    return LupusecBinarySensorDescription(
        key=key,
        device_class=device_class,
        entity_category=EntityCategory.DIAGNOSTIC,
        entity_registry_enabled_default=enabled,
        value_fn=value_fn,
    )


def _alarm(
    translation_key: str, device_class: BinarySensorDeviceClass
) -> tuple[LupusecBinarySensorDescription, ...]:
    return (
        LupusecBinarySensorDescription(
            key="alarm",
            translation_key=translation_key,
            device_class=device_class,
            value_fn=value("alarm_status_ex"),
        ),
    )


_BATTERY: Final = _diagnostic(
    "battery", BinarySensorDeviceClass.BATTERY, _inverted("battery_ok")
)
_TAMPER: Final = _diagnostic(
    "tamper", BinarySensorDeviceClass.TAMPER, _inverted("tamper_ok")
)
_COMMON: Final = (
    _BATTERY,
    _TAMPER,
    _diagnostic(
        "connectivity", BinarySensorDeviceClass.CONNECTIVITY, value("reachable")
    ),
    _diagnostic(
        "condition",
        BinarySensorDeviceClass.PROBLEM,
        _inverted("cond_ok"),
        enabled=False,
    ),
)


def _on_state(hidden_by: Control) -> tuple[LupusecBinarySensorDescription, ...]:
    return (
        LupusecBinarySensorDescription(
            key="switch",
            device_class=BinarySensorDeviceClass.POWER,
            hidden_by=hidden_by,
            value_fn=value("status_ex"),
        ),
    )


_SWITCH_STATE: Final = _on_state(Control.SWITCH)
_LIGHT_STATE: Final = _on_state(Control.LIGHT)
_OTHER_ALARM: Final = _alarm("alarm", BinarySensorDeviceClass.SAFETY)

_FAMILIES: Final[dict[str, tuple[LupusecBinarySensorDescription, ...]]] = {
    "type_contact": (
        LupusecBinarySensorDescription(
            key="contact",
            device_class=BinarySensorDeviceClass.OPENING,
            value_fn=value("status_ex"),
        ),
        LupusecBinarySensorDescription(
            key="alarm",
            device_class=BinarySensorDeviceClass.SAFETY,
            entity_registry_enabled_default=False,
            value_fn=value("alarm_status_ex"),
        ),
    ),
    "type_sensor_water": _alarm("water", BinarySensorDeviceClass.MOISTURE),
    "type_motion": _alarm("motion", BinarySensorDeviceClass.MOTION),
    "type_sensor_fire": _alarm("smoke", BinarySensorDeviceClass.SMOKE),
    "type_heatdetector": _alarm("heat", BinarySensorDeviceClass.HEAT),
    "type_sensor_co": _alarm("carbon_monoxide", BinarySensorDeviceClass.CO),
    "type_sensor_glas": _alarm("glass_break", BinarySensorDeviceClass.VIBRATION),
    "type_shock_sensor": _alarm("shock", BinarySensorDeviceClass.VIBRATION),
    "type_panic_button": _alarm("panic", BinarySensorDeviceClass.SAFETY),
    "type_siren": _OTHER_ALARM,
    "type_statusanzeige": _OTHER_ALARM,
    "type_repeater": _OTHER_ALARM,
    "type_smart_switch": _OTHER_ALARM,
    "type_switch": _SWITCH_STATE,
    "type_pswitch": _SWITCH_STATE,
    "type_switch_power": _SWITCH_STATE,
    "type_dimmer": _LIGHT_STATE,
    "type_hue": _LIGHT_STATE,
}

_PANEL: Final = (
    LupusecBinarySensorDescription(
        key="alarm1",
        device_class=BinarySensorDeviceClass.SAFETY,
        value_fn=value("alarm1"),
    ),
    LupusecBinarySensorDescription(
        key="alarm2",
        device_class=BinarySensorDeviceClass.SAFETY,
        value_fn=value("alarm2"),
    ),
    LupusecBinarySensorDescription(
        key="doors_open",
        device_class=BinarySensorDeviceClass.OPENING,
        value_fn=value("doors_open"),
    ),
    _BATTERY,
    _TAMPER,
    _diagnostic(
        "interference", BinarySensorDeviceClass.PROBLEM, _inverted("interference_ok")
    ),
    _diagnostic("mains", BinarySensorDeviceClass.PROBLEM, _inverted("ac_ok")),
    _diagnostic("gsm", BinarySensorDeviceClass.PROBLEM, _inverted("gsm_ok")),
)


def descriptions(device: Device) -> tuple[LupusecBinarySensorDescription, ...]:
    """All binary sensors a device can have."""
    if device.family == "panel":
        return _PANEL
    if device.family == "type_ir_appliance":
        return ()
    return _FAMILIES.get(device.family, ()) + _COMMON


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LupusecConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the binary sensors."""
    async_add_lupusec_entities(
        entry,
        async_add_entities,
        Platform.BINARY_SENSOR,
        LupusecBinarySensor,
        descriptions,
    )


class LupusecBinarySensor(LupusecEntity, BinarySensorEntity):
    """A binary sensor."""

    entity_description: LupusecBinarySensorDescription

    @property
    @override
    def is_on(self) -> bool | None:
        current = self.panel_value
        return None if current is None else bool(current)
