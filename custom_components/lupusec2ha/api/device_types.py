"""Device types as numbered by the Lupusec panel.

The names are English, the families come from iobroker.lupusec v2.0.8.
"""

from typing import Final, NamedTuple

_UNKNOWN_FAMILY: Final = "type_unknown"


class DeviceType(NamedTuple):
    """Name and family of one type number."""

    name: str
    family: str


DEVICE_TYPES: Final[dict[int, DeviceType]] = {
    0: DeviceType("Unknown device", "type_unknown"),
    2: DeviceType("Remote control", "type_unknown"),
    3: DeviceType("Night switch", "type_unknown"),
    4: DeviceType("Door/window contact", "type_contact"),
    5: DeviceType("Water sensor", "type_sensor_water"),
    6: DeviceType("Panic button", "type_unknown"),
    7: DeviceType("Panic button", "type_panic_button"),
    9: DeviceType("Motion detector", "type_motion"),
    11: DeviceType("Smoke/heat detector", "type_sensor_fire"),
    12: DeviceType("Gas detector", "type_unknown"),
    13: DeviceType("CO detector", "type_sensor_co"),
    14: DeviceType("Heat detector", "type_unknown"),
    16: DeviceType("Tag reader", "type_unknown"),
    17: DeviceType("Outdoor keypad", "type_kpad_outdoor"),
    19: DeviceType("Glass break sensor", "type_sensor_glas"),
    20: DeviceType("Temperature sensor", "type_raumsensor20"),
    21: DeviceType("Medical alarm", "type_unknown"),
    22: DeviceType("Mini indoor siren / status indicator", "type_statusanzeige"),
    23: DeviceType("Siren", "type_siren"),
    24: DeviceType("Power switch", "type_pswitch"),
    26: DeviceType("Repeater", "type_repeater"),
    27: DeviceType("PIR camera", "type_unknown"),
    31: DeviceType("Remote control", "type_unknown"),
    33: DeviceType("Wireless sensor input", "type_unknown"),
    37: DeviceType("Keypad", "type_kpad"),
    39: DeviceType("Glass break detector", "type_sensor_glas"),
    45: DeviceType("Indoor siren", "type_statusanzeige"),
    46: DeviceType("Outdoor siren", "type_siren"),
    48: DeviceType("Power switch meter", "type_switch_power"),
    50: DeviceType("Electric meter", "type_electric_meter"),
    52: DeviceType("Universal IR remote", "type_ir_remotecontrol"),
    53: DeviceType("Power switch", "type_switch"),
    54: DeviceType("Room sensor", "type_raumsensor54"),
    57: DeviceType("Nuki", "type_nuki"),
    58: DeviceType("Heat detector", "type_heatdetector"),
    61: DeviceType("Remote switch", "type_unknown"),
    66: DeviceType("Dimmer", "type_dimmer"),
    67: DeviceType("Smoke detector", "type_unknown"),
    73: DeviceType("Heating thermostat", "type_unknown"),
    74: DeviceType("Hue light", "type_hue"),
    75: DeviceType("Temperature sensor", "type_unknown"),
    76: DeviceType("Roller shutter relay", "type_shutter"),
    78: DeviceType("Light sensor", "type_lightsensor"),
    79: DeviceType("Radiator thermostat", "type_thermostat"),
    81: DeviceType("Smart switch", "type_smart_switch"),
    93: DeviceType("Shock sensor", "type_shock_sensor"),
}


def device_type(number: int) -> DeviceType:
    """Return the type for ``number``, with a generic one for unknown numbers."""
    known = DEVICE_TYPES.get(number)
    if known is not None:
        return known
    return DeviceType(f"Unknown device (type {number})", _UNKNOWN_FAMILY)
