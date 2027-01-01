"""Turn the raw answers of a Lupusec panel into the data models.

Ported from ``parse.ts`` and ``util.ts`` of the lupusec2ha add-on. Value keys and
results have to equal the add-on's, so the conversions follow the rules of
JavaScript (``Number()``, truthiness, ``\\s``, ``Math.round``, sort order).

One rule differs on purpose: a value the add-on would report as ``NaN``,
``Infinity``, an integer beyond 2^53 or a stringified list or object is missing.
"""

from collections.abc import Mapping
from dataclasses import replace
import json
import math
import re
from typing import Any, Final, NoReturn

from .device_types import device_type
from .models import Device, Panel, RawRow, Scalar

_MAX_SAFE: Final = 2.0**53

# What JavaScript treats as white space (``trim``, ``Number``, ``\s``).
_JS_WHITESPACE: Final = (
    "\t\n\v\f\r \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007"
    "\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
)
_WS: Final = f"[{_JS_WHITESPACE}]"
# What ``.`` matches in a JavaScript regular expression.
_ANY: Final = "[^\n\r\u2028\u2029]"

_DECIMAL: Final = re.compile(
    r"[+-]?(?:Infinity|(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)"
)
_PREFIXED: Final = re.compile(r"0(?:[xX][0-9a-fA-F]+|[oO][0-7]+|[bB][01]+)")

_WHITESPACE_RUN: Final = re.compile(f"{_WS}+")
_STATUS_TOKEN: Final = re.compile(rf"\{{WEB_MSG_(?:DC|DL)_({_ANY}+?)\}}")
_ALARM_TOKEN: Final = re.compile(rf"\{{(?:WEB_MSG_)?({_ANY}+?)\}}")
_RSSI_TOKEN: Final = re.compile(rf"\{{WEB_MSG_{_ANY}+?\}}({_ANY}*)")
_SWITCH_TOKEN: Final = re.compile(r"\{WEB_MSG_PSS_(ON|OFF)\}")
_DIMMER_TOKEN: Final = re.compile(r"\{WEB_MSG_DIMMER_(ON|OFF)\}")
_DIMMER_LEVEL: Final = re.compile(rf"\{{WEB_MSG_DIMMER_(?:ON|OFF)\}}{_WS}*([0-9]+)")
_TRV_MODE: Final = re.compile(r"\{WEB_MSG_TRV_(AUTO|MANUAL)\}")
_TRV_OFF: Final = "{WEB_MSG_TRV_OFF}"

_SENSOR_VALUES: Final = (
    ("actual_temperature", "TS_DEGREE"),
    ("actual_humidity", "RH_HUMIDITY"),
    ("actual_lux", "LM_LUX"),
    ("actual_wind_angle", "WIND_ANGLE"),
    ("actual_wind_strength", "WIND_STRENGTH"),
    ("actual_gust_strength", "GUST_STRENGTH"),
    ("actual_air_pressure", "PRESSURE"),
    ("actual_noise", "NOISE"),
    ("actual_co2", "CO2"),
)

# Lock states of a Nuki, and the appliances and buttons of an IR remote.
_CONTROL_ERROR: Final = "{WEB_MSG_CTRL_ERR}"
_NUKI_OPEN: Final = 0
_NUKI_UNLOCKED: Final = 3
_IR_APPLIANCES: Final = 5
_IR_BUTTONS: Final = 8

type _Values = dict[str, Scalar | None]


# ---- JSON --------------------------------------------------------------------------


def _reject_constant(name: str) -> NoReturn:
    raise ValueError(f"{name} is not JSON")


def parse_json(text: str) -> Any:
    """Remove the control characters the panel puts into its JSON, then parse.

    Raises ``ValueError`` if the text is not JSON.
    """
    cleaned = (
        text.replace("\r", "").replace("\n", "").replace("\t", " ").replace("\f", "")
    )
    try:
        return json.loads(cleaned, parse_constant=_reject_constant)
    except RecursionError as err:
        raise ValueError("JSON is nested too deeply") from err


# ---- JavaScript conversions ----------------------------------------------------------


def _js_number(value: object) -> float | None:
    """``Number(value)`` for scalars; ``None`` stands for ``NaN``."""
    number: float | None = None
    try:
        if isinstance(value, int | float):
            number = float(value)
        elif isinstance(value, str):
            text = value.strip(_JS_WHITESPACE)
            if not text:
                number = 0.0
            elif _DECIMAL.fullmatch(text):
                number = float(text)
            elif _PREFIXED.fullmatch(text):
                number = float(int(text, 0))
    except OverflowError:  # an integer too large for a float
        number = -math.inf if isinstance(value, int) and value < 0 else math.inf
    return None if number is None or math.isnan(number) else number


def _plain(number: float | None) -> int | float | None:
    """Drop unusable numbers and make whole ones ``int``."""
    if number is None or not abs(number) <= _MAX_SAFE:
        return None
    return int(number) if number.is_integer() else number


def _to_number(value: object) -> int | float | None:
    if value is None or value == "":
        return None
    return _plain(_js_number(value))


def _to_int(value: object) -> int | None:
    number = _to_number(value)
    return number if isinstance(number, int) else None


def _to_bool(value: object) -> bool | None:
    if value is None or value == "":
        return None
    number = _js_number(value)
    return None if number is None else number != 0


def _js_string(value: object) -> str | None:
    """``String(value)`` for scalars, ``None`` for everything else and ``""``."""
    if isinstance(value, str):
        return value or None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        number = _plain(_js_number(value))
        return None if number is None else str(number)
    if isinstance(value, float) and math.isfinite(value):
        if value.is_integer() and abs(value) < 1e21:  # noqa: PLR2004
            return str(int(value))
        # Python pads the exponent ("1e-07"), JavaScript does not.
        return re.sub(r"e([+-])0+", r"e\1", repr(value))
    return None


def _trimmed(value: object) -> str:
    return (_js_string(value) or "").strip(_JS_WHITESPACE)


def _round_half_up(value: float, step: float) -> int | float | None:
    """``Math.round(value / step) * step``."""
    scaled = value * (1 / step)
    low = math.floor(scaled)
    return _plain((low + 1 if scaled - low >= 0.5 else low) / (1 / step))  # noqa: PLR2004


# ---- Unit conversions ----------------------------------------------------------------


def hue_to_degree(value: float) -> int:
    """Lupusec 0..254 to 0..360 degrees."""
    return math.floor((360.0 * value) / 254)


def sat_to_percent(value: float) -> int:
    """Lupusec 0..254 to 0..100 percent."""
    return math.floor((100.0 * value) / 254)


def ctemp_to_kelvin(value: float) -> int:
    """Lupusec colour temperature (169..500) to Kelvin, as in iobroker.lupusec."""
    slope = (2200 - 6500) / (500 - 169)
    offset = 6500 - slope * 169
    return math.floor(slope * value + offset)


# ---- Devices -------------------------------------------------------------------------


def _msg_number(status: str | None, key: str) -> int | float | None:
    """Return the number following ``{WEB_MSG_<key>}`` in a status text."""
    if status is None:
        return None
    match = re.search(rf"\{{WEB_MSG_{key}\}}{_WS}*(-?[0-9.]+)", status)
    return _plain(_js_number(match[1])) if match else None


def _rssi(value: object) -> int | float | None:
    """Signal strength, for example ``"{WEB_MSG_RSSI} 9"``; unreadable text is 0."""
    if not isinstance(value, str):
        return _plain(_js_number(value))
    match = _RSSI_TOKEN.search(value)
    number = _js_number(match[1] if match else value)
    return 0 if number is None else _plain(number)


def _alarm_type(text: str) -> str:
    """``{WEB_MSG_DOORBELL}`` or ``DOORBELL`` to ``doorbell``; empty to ``none``."""
    match = _ALARM_TOKEN.search(text)
    name = (match[1] if match else text).strip(_JS_WHITESPACE).lower()
    return _WHITESPACE_RUN.sub("_", name) or "none"


def _control_failed(raw: RawRow) -> bool:
    condition = raw.get("cond")
    return isinstance(condition, str) and _CONTROL_ERROR in condition


def _common_values(raw: RawRow, status: str | None) -> _Values:
    values: _Values = {}
    rssi = _rssi(raw.get("rssi"))
    if rssi is not None:
        values["rssi"] = rssi
        # The signal stays at its last value when a device is gone; then the panel only
        # says that it could not control it.
        values["reachable"] = rssi > 0 and not _control_failed(raw)

    for key in ("battery_ok", "tamper_ok", "cond_ok", "status_ex"):
        values[key] = _to_bool(raw.get(key))
    if "alarm_status" in raw:
        alarm = raw["alarm_status"]
        if alarm is None or isinstance(alarm, str | int | float):
            values["alarm_status_ex"] = bool(alarm)
        if isinstance(alarm, str):
            values["alarm_type"] = _alarm_type(alarm)
    values["bypass"] = _to_bool(raw.get("bypass"))

    # "{WEB_MSG_DC_CLOSE}" -> "CLOSE"
    if status is not None:
        match = _STATUS_TOKEN.search(status)
        values["status"] = match[1] if match else status
    return values


def _sensor_values(raw: RawRow, status: str | None, values: _Values) -> None:
    for key, token in _SENSOR_VALUES:
        values[key] = _msg_number(status, token)
    humidity = values["actual_humidity"]
    if humidity is not None:
        values["actual_humidity"] = min(100, max(0, humidity))


def _switch_values(raw: RawRow, status: str | None, values: _Values) -> None:
    # Real panels report the switch state only as a token in the status text.
    match = _SWITCH_TOKEN.search(status or "")
    if match:
        values["status_ex"] = match[1] == "ON"
    values["power"] = _msg_number(status, "PSM_POWER")
    values["powertotal"] = _msg_number(status, "POWER_METER_ENERGY")


def _dim_level(raw: object, status: str | None) -> int | float | None:
    """Brightness in percent; -1 means unknown, then the status text counts."""
    level = _to_number(raw)
    if level is not None and level >= 0:
        return level
    match = _DIMMER_LEVEL.search(status or "")
    return _plain(_js_number(match[1])) if match else None


def _light_values(raw: RawRow, status: str | None, values: _Values) -> None:
    match = _DIMMER_TOKEN.search(status or "")
    if match:
        values["status_ex"] = match[1] == "ON"
    values["level"] = _dim_level(raw.get("level"), status)
    hue = _to_number(raw.get("hue"))
    if hue is not None:
        values["hue"] = hue_to_degree(hue)
    sat = _to_number(raw.get("sat"))
    if sat is not None:
        values["sat"] = sat_to_percent(sat)
    # ZCL colour mode: 0 = hue/saturation, 2 = colour temperature
    values["hue_cmode"] = _to_number(raw.get("hue_cmode"))
    ctemp = _to_number(raw.get("ctemp"))
    if ctemp is not None:
        values["ctemp"] = ctemp
        values["ctempk"] = ctemp_to_kelvin(ctemp)


def _shutter_values(raw: RawRow, status: str | None, values: _Values) -> None:
    # -1 means "unknown", also reported for devices that are not paired.
    level = _to_number(raw.get("level"))
    if level is not None and level >= 0:
        values["level"] = level


def _thermostat_values(raw: RawRow, status: str | None, values: _Values) -> None:
    values["actual_temperature"] = _msg_number(status, "TS_DEGREE")
    values["valve"] = _msg_number(status, "TRV_VALVE")
    values["set_temperature"] = _msg_number(status, "TRV_SETPOINT")
    values["off"] = _TRV_OFF in (status or "")
    match = _TRV_MODE.search(status or "")
    if match:
        values["mode"] = 1 if match[1] == "AUTO" else 0
    offset = _to_number(raw.get("thermo_offset"))
    if offset is not None:
        values["thermo_offset"] = _round_half_up(offset / 10, 0.5)


def _nuki_values(raw: RawRow, status: str | None, values: _Values) -> None:
    # 1 locked, 3 unlocked; 0 "open" is derived from a linked door contact.
    values["nuki_state"] = _to_number(raw.get("nuki"))
    # The panel reports no radio signal for a Nuki, which is a bridge device.
    values.pop("rssi", None)
    values.pop("reachable", None)


_FAMILY_VALUES: Final = {
    "type_raumsensor20": _sensor_values,
    "type_raumsensor54": _sensor_values,
    "type_lightsensor": _sensor_values,
    "type_switch": _switch_values,
    "type_pswitch": _switch_values,
    "type_switch_power": _switch_values,
    "type_electric_meter": _switch_values,
    "type_dimmer": _light_values,
    "type_hue": _light_values,
    "type_shutter": _shutter_values,
    "type_thermostat": _thermostat_values,
    "type_nuki": _nuki_values,
}


def _first(raw: RawRow, key: str, fallback: str) -> Any:
    """``raw.key ?? raw.fallback``."""
    value = raw.get(key)
    return raw.get(fallback) if value is None else value


def normalize_device(raw: RawRow) -> Device | None:
    """Normalise one device row (list rows merged with edit-form fields).

    Returns ``None`` without an id or a whole type number. ``id`` is still the
    panel id; ``rekey_devices`` sets the stable one.
    """
    if not isinstance(raw, Mapping):
        return None
    panel_id = _js_string(_first(raw, "id", "sid"))
    number = _to_int(_first(raw, "type", "stype"))
    if panel_id is None or number is None:
        return None
    info = device_type(number)
    status = raw.get("status")
    if not isinstance(status, str):
        status = None

    values = _common_values(raw, status)
    if handler := _FAMILY_VALUES.get(info.family):
        handler(raw, status, values)

    return Device(
        id=panel_id,
        panel_id=panel_id,
        type=number,
        type_name=info.name,
        family=info.family,
        name=_js_string(_first(raw, "name", "sname")) or panel_id,
        area=_to_int(_first(raw, "area", "sarea")),
        zone=_to_int(_first(raw, "zone", "szone")),
        values={key: value for key, value in values.items() if value is not None},
    )


def stable_id(device: Device) -> str:
    """``<area>-<zone>-<type>``, for example ``1-046-74``; else the panel id."""
    if device.area is None or device.zone is None:
        return device.panel_id
    zone = str(device.zone).rjust(3, "0")
    return f"{device.area}-{zone}-{str(device.type).rjust(2, '0')}"


def _js_sort_key(text: str) -> bytes:
    """Order by UTF-16 code units, like ``Array.prototype.sort``."""
    return text.encode("utf-16-be", "surrogatepass")


def rekey_devices(by_panel_id: Mapping[str, Device]) -> dict[str, Device]:
    """Key the devices by their stable id.

    Should two devices get the same one (a configuration problem), the later one
    by panel id gets a numbered suffix so that none of them is lost.
    """
    result: dict[str, Device] = {}
    for panel_id in sorted(by_panel_id, key=_js_sort_key):
        device = by_panel_id[panel_id]
        base = key = stable_id(device)
        number = 2
        while key in result:
            key = f"{base}-{number}"
            number += 1
        result[key] = replace(device, id=key)
    return result


def ir_appliance_devices(raw: RawRow, remote: Device) -> list[Device]:
    """Return one device per appliance of a universal IR remote.

    Every button that has a name in the panel is a value ``mode_<n>``, where ``n``
    is the number the panel expects. Appliances without one are left out.
    """
    if not isinstance(raw, Mapping):
        return []
    result: list[Device] = []
    for appliance in range(1, _IR_APPLIANCES + 1):
        values: dict[str, Scalar] = {}
        for button in range(1, _IR_BUTTONS + 1):
            number = 16 * appliance + button
            label = _trimmed(raw.get(f"mode_name_{number}"))
            if label and label != "-":
                values[f"mode_{number}"] = label
        if not values:
            continue
        name = _trimmed(raw.get(f"appliance_{appliance}")) or f"Appliance {appliance}"
        result.append(
            Device(
                id=f"{remote.id}-a{appliance}",
                panel_id=remote.panel_id,
                type=remote.type,
                type_name="IR appliance",
                family="type_ir_appliance",
                name=f"{remote.name} {name}",
                area=remote.area,
                zone=remote.zone,
                parent_id=remote.id,
                values=values,
            )
        )
    return result


def apply_nuki_door_links(
    devices: Mapping[str, Device], links: Mapping[str, str]
) -> None:
    """Report an unlocked Nuki as open while its linked door contact is open.

    ``links`` maps Nuki to door contact, by panel id or by stable id.
    """

    def find(key: str) -> Device | None:
        if (device := devices.get(key)) is not None:
            return device
        return next((d for d in devices.values() if stable_id(d) == key), None)

    for nuki_id, door_id in links.items():
        nuki = find(nuki_id)
        door = find(door_id)
        if nuki is None or door is None:
            continue
        if (
            nuki.values.get("nuki_state") == _NUKI_UNLOCKED
            and door.values.get("status_ex") is True
        ):
            nuki.values["nuki_state"] = _NUKI_OPEN


# ---- Panel ---------------------------------------------------------------------------


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def normalize_panel(data: Mapping[str, Any]) -> Panel:
    """Normalise the answer of ``/action/panelCondGet``."""
    root = _mapping(data)
    updates = _mapping(root.get("updates"))
    forms = _mapping(root.get("forms"))
    rssi = _to_number(updates.get("rssi"))
    return Panel(
        modes={
            area: _to_int(_mapping(forms.get(f"pcondform{area}")).get("mode"))
            for area in (1, 2)
        },
        alarm_ex=_to_int(updates.get("alarm_ex")),
        door_contacts_closed=_to_bool(updates.get("dc_ex")),
        battery_ok=_to_bool(updates.get("battery_ok")),
        tamper_ok=_to_bool(updates.get("tamper_ok")),
        interference_ok=_to_bool(updates.get("interference_ok")),
        ac_ok=_to_bool(updates.get("ac_activation_ok")),
        gsm_ok=_to_bool(updates.get("sig_gsm_ok")),
        rssi=rssi,
        reachable=None if rssi is None else rssi > 0,
    )
