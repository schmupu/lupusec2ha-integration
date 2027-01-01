"""Tests of the parser, ported from the add-on's parse and IR tests.

All ids, names and values are invented.
"""

import json
from typing import Any

import pytest

from custom_components.lupusec2ha.api.device_types import DEVICE_TYPES, device_type
from custom_components.lupusec2ha.api.models import Device, RawRow
from custom_components.lupusec2ha.api.parse import (
    apply_nuki_door_links,
    ctemp_to_kelvin,
    hue_to_degree,
    ir_appliance_devices,
    normalize_device,
    normalize_panel,
    parse_json,
    rekey_devices,
    sat_to_percent,
    stable_id,
)

CONTACT_CLOSED: RawRow = {
    "id": "RF:00aa0001",
    "type": 4,
    "name": "Test Contact",
    "area": 1,
    "zone": 2,
    "status": "{WEB_MSG_DC_CLOSE}",
    "status_ex": "0",
    "alarm_status": "",
    "battery_ok": "1",
    "tamper_ok": "1",
    "cond_ok": "1",
    "rssi": "{WEB_MSG_RSSI}\t9",
}
NUKI_UNLOCKED: RawRow = {
    "id": "NK:00aa0002",
    "type": 57,
    "name": "Test Lock",
    "nuki": 3,
    "status": "UNLOCKED",
    "battery_ok": 1,
    "rssi": "{WEB_MSG_RSSI}0",
}
POWER_METER: RawRow = {
    "id": "ZS:00aa03",
    "type": 48,
    "name": "Test Plug",
    "status_ex": 1,
    "status": "{WEB_MSG_PSM_POWER} 12.5 {WEB_MSG_POWER_METER_ENERGY} 3.25",
    "rssi": "{WEB_MSG_RSSI}8",
}
IR_REMOTE: RawRow = {
    "id": "ZS:00aa04",
    "type": 52,
    "name": "Test IR",
    "area": 1,
    "zone": 3,
    "rssi": "{WEB_MSG_RSSI}8",
    "appliance_1": "Box",
    "mode_name_17": "Box on",
    "mode_name_18": " Box off ",
    "mode_name_19": "",
    "mode_name_20": "-",
    "mode_name_24": "Louder",
    "appliance_2": "Other Box",
    "mode_name_33": "Key A",
    "appliance_3": "Empty Box",
    "mode_name_49": "",
    "mode_name_50": "  ",
    "appliance_4": "",
    "appliance_5": "",
    "mode_name_88": "New",
}


def parsed(raw: RawRow) -> Device:
    device = normalize_device(raw)
    assert device is not None
    return device


def row(sid: str, zone: int, type_: int = 74, area: int = 1) -> RawRow:
    return {"sid": sid, "type": type_, "name": sid, "area": area, "zone": zone}


# ---- Stable ids ----------------------------------------------------------------------


def test_stable_id_is_area_zone_type() -> None:
    device = parsed(row("ZS:00aa05", 46))
    assert device.id == device.panel_id == "ZS:00aa05"
    assert stable_id(device) == "1-046-74"
    assert stable_id(parsed(row("ZS:00aa05", 7, 5))) == "1-007-05"


def test_stable_id_prints_whole_numbers_without_decimals() -> None:
    device = parsed({"sid": "x", "type": 57.0, "area": "1.0", "zone": 36.0})
    assert stable_id(device) == "1-036-57"
    assert (device.type, device.area, device.zone) == (57, 1, 36)


def test_stable_id_pads_like_javascript() -> None:
    assert stable_id(parsed(row("x", -1, 4))) == "1-0-1-04"


@pytest.mark.parametrize("extra", [{}, {"area": 1}, {"zone": 1}, {"area": 1.5}])
def test_stable_id_falls_back_to_the_panel_id(extra: RawRow) -> None:
    assert stable_id(parsed({"sid": "RF:1", "type": 4, **extra})) == "RF:1"


def test_a_new_panel_id_is_the_same_device() -> None:
    before = rekey_devices({"ZS:00aa05": parsed(row("ZS:00aa05", 46))})
    after = rekey_devices({"ZS:00bb05": parsed(row("ZS:00bb05", 46))})
    assert list(before) == list(after) == ["1-046-74"]
    assert after["1-046-74"].panel_id == "ZS:00bb05"
    assert after["1-046-74"].id == "1-046-74"


def test_a_clash_gets_a_suffix() -> None:
    devices = {sid: parsed(row(sid, 5)) for sid in ("ZS:c", "ZS:a", "ZS:b")}
    result = rekey_devices(devices)
    assert [(key, d.panel_id) for key, d in result.items()] == [
        ("1-005-74", "ZS:a"),
        ("1-005-74-2", "ZS:b"),
        ("1-005-74-3", "ZS:c"),
    ]
    assert devices["ZS:a"].id == "ZS:a"


def test_clashes_are_ordered_like_in_javascript() -> None:
    # UTF-16 order: the surrogate pair comes before U+FFFF.
    ids = ("\uffff", "\U00010000", "a", "Z")
    result = rekey_devices({sid: parsed(row(sid, 5)) for sid in ids})
    assert [d.panel_id for d in result.values()] == ["Z", "a", "\U00010000", "\uffff"]


# ---- Devices -------------------------------------------------------------------------


def test_door_contact() -> None:
    closed = parsed(CONTACT_CLOSED)
    assert (closed.type, closed.family) == (4, "type_contact")
    assert closed.name == "Test Contact"
    assert closed.values == {
        "rssi": 9,
        "reachable": True,
        "battery_ok": True,
        "tamper_ok": True,
        "cond_ok": True,
        "status_ex": False,
        "alarm_status_ex": False,
        "alarm_type": "none",
        "status": "CLOSE",
    }
    opened = parsed({**CONTACT_CLOSED, "status": "{WEB_MSG_DC_OPEN}", "status_ex": "1"})
    assert opened.values["status_ex"] is True


@pytest.mark.parametrize(
    ("rssi", "expected"),
    [
        ("{WEB_MSG_RSSI}0", 0),
        ("{WEB_MSG_RSSI} 7 ", 7),
        ("{WEB_MSG_RSSI}", 0),
        ("{WEB_MSG_RSSI}nan", 0),
        ("{WEB_MSG_RSSI}1_000", 0),
        ("garbage", 0),
        ("", 0),
        (" ", 0),
        (True, 1),
        (False, 0),
        ("true", 0),
        ("0x10", 16),
        (6, 6),
        (6.0, 6),
        (6.5, 6.5),
    ],
)
def test_rssi(rssi: object, expected: float) -> None:
    values = parsed({"id": "x", "type": 4, "rssi": rssi}).values
    assert values["rssi"] == expected
    assert type(values["rssi"]) is type(expected)
    assert values["reachable"] is (expected > 0)


@pytest.mark.parametrize(
    ("condition", "condition_ok", "reachable"),
    [
        ("", "1", True),
        ("{WEB_MSG_CTRL_ERR}", "0", False),
        ("{WEB_MSG_OTHER}", "0", True),
        (None, "0", True),
        (5, "0", True),
    ],
)
def test_device_the_panel_cannot_control(
    condition: object, condition_ok: str, reachable: bool
) -> None:
    """The panel keeps the last signal strength of a device that is gone."""
    row = {"id": "x", "type": 74, "rssi": "{WEB_MSG_GOOD}\t5", "cond": condition}
    values = parsed(row | {"cond_ok": condition_ok}).values
    assert values["rssi"] == 5
    assert values["reachable"] is reachable
    assert values["cond_ok"] is (condition_ok == "1")


@pytest.mark.parametrize("rssi", [None, [9], {"a": 1}, "inf inity", "Infinity"])
def test_unusable_rssi_is_missing(rssi: object) -> None:
    values = parsed({"id": "x", "type": 4, "rssi": rssi}).values
    # Unreadable text counts as 0, like in the add-on.
    assert values.get("rssi", 0) == 0


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (1, True),
        (0, False),
        (True, True),
        (False, False),
        ("1", True),
        (" 0 ", False),
        ("   ", False),
        ("0x0", False),
        ("1e3", True),
        ("Infinity", True),
        (10**400, True),
        ("", None),
        (None, None),
        ("nan", None),
        ("inf", None),
        ("1_000", None),
        ("\u0661", None),
        ("yes", None),
        ([1], None),
        ({}, None),
    ],
)
def test_booleans_follow_javascript(value: object, expected: bool | None) -> None:
    values = parsed({"id": "x", "type": 4, "battery_ok": value}).values
    assert values.get("battery_ok") is expected


@pytest.mark.parametrize(
    ("alarm", "flag", "kind"),
    [
        ("DOORBELL", True, "doorbell"),
        ("{WEB_MSG_DOORBELL}", True, "doorbell"),
        ("{Fire  Alarm}", True, "fire_alarm"),
        ("  ", True, "none"),
        ("", False, "none"),
        (None, False, None),
        (0, False, None),
        (1, True, None),
    ],
)
def test_alarm_status(alarm: object, flag: bool, kind: str | None) -> None:
    values = parsed({"id": "x", "type": 9, "alarm_status": alarm}).values
    assert values["alarm_status_ex"] is flag
    assert values.get("alarm_type") == kind


def test_room_sensor_and_sname() -> None:
    device = parsed(
        {
            "sid": "ZS:00aa06",
            "stype": "54",
            "sname": "Test Climate",
            "status": "{WEB_MSG_TS_DEGREE}\t20.52 {WEB_MSG_RH_HUMIDITY}\t146"
            " {WEB_MSG_PRESSURE}\t1015.2 {WEB_MSG_CO2}\t931",
        }
    )
    assert device.name == "Test Climate"
    assert device.values == {
        "actual_temperature": 20.52,
        "actual_humidity": 100,
        "actual_air_pressure": 1015.2,
        "actual_co2": 931,
        "status": "{WEB_MSG_TS_DEGREE}\t20.52 {WEB_MSG_RH_HUMIDITY}\t146"
        " {WEB_MSG_PRESSURE}\t1015.2 {WEB_MSG_CO2}\t931",
    }


@pytest.mark.parametrize("text", ["1.2.3", ".", "..", "-", "\u0661", "9" * 400])
def test_unreadable_measurements_are_missing(text: str) -> None:
    status = f"{{WEB_MSG_TS_DEGREE}} {text} {{WEB_MSG_RH_HUMIDITY}} {text}"
    values = parsed({"id": "x", "type": 54, "status": status}).values
    assert "actual_temperature" not in values
    assert "actual_humidity" not in values


def test_thermostat() -> None:
    values = parsed(
        {
            "id": "ZS:00aa07",
            "type": 79,
            "status": "{WEB_MSG_TS_DEGREE} 18.25 {WEB_MSG_TRV_VALVE} 5"
            " {WEB_MSG_TRV_SETPOINT} 18 {WEB_MSG_TRV_MANUAL}",
            "thermo_offset": 5,
        }
    ).values
    assert values["actual_temperature"] == 18.25
    assert values["valve"] == 5
    assert values["set_temperature"] == 18
    assert values["off"] is False
    assert values["mode"] == 0
    assert values["thermo_offset"] == 0.5


@pytest.mark.parametrize(
    ("offset", "expected"),
    [(2.5, 0.5), (-2.5, 0), (-7.5, -0.5), (7.5, 1), ("-15", -1.5), (0, 0)],
)
def test_thermostat_offset_rounds_half_up(offset: object, expected: float) -> None:
    values = parsed({"id": "x", "type": 79, "thermo_offset": offset}).values
    assert values["thermo_offset"] == expected
    assert type(values["thermo_offset"]) is type(expected)


def test_hue_light() -> None:
    values = parsed(
        {
            "id": "ZS:00aa08",
            "type": 74,
            "status": "{WEB_MSG_DIMMER_ON}",
            "level": 80,
            "hue": 127,
            "sat": 254,
            "hue_cmode": "2",
            "ctemp": 300,
        }
    ).values
    assert values["status_ex"] is True
    assert values["level"] == 80
    assert (values["hue"], values["sat"], values["hue_cmode"]) == (180, 100, 2)
    assert values["ctemp"] == 300
    assert values["ctempk"] == ctemp_to_kelvin(300) == 4798


def test_conversions() -> None:
    assert [hue_to_degree(v) for v in (0, 1, 254)] == [0, 1, 360]
    assert [sat_to_percent(v) for v in (0, 127, 254)] == [0, 50, 100]
    assert (ctemp_to_kelvin(169), ctemp_to_kelvin(500)) == (6500, 2200)


def test_power_meter_and_switch_token() -> None:
    values = parsed(POWER_METER).values
    assert values["status_ex"] is True
    assert (values["power"], values["powertotal"]) == (12.5, 3.25)
    for token, expected in (("ON", True), ("OFF", False)):
        status = f"{{WEB_MSG_PSS_{token}}} {{WEB_MSG_PSM_POWER}} 0.0"
        raw = {**POWER_METER, "status_ex": str(int(not expected)), "status": status}
        result = parsed(raw).values
        assert result["status_ex"] is expected
        assert result["power"] == 0


def test_unknown_level_and_status_text_fallback() -> None:
    assert "level" not in parsed({"id": "a", "type": 76, "level": -1}).values
    assert "level" not in parsed({"id": "b", "type": 66, "level": -1}).values
    values = parsed({"id": "c", "type": 66, "status": "{WEB_MSG_DIMMER_OFF} 97"}).values
    assert values["level"] == 97


def test_nuki_has_no_signal() -> None:
    values = parsed(NUKI_UNLOCKED).values
    assert values["nuki_state"] == 3
    assert "rssi" not in values
    assert "reachable" not in values


def test_device_types() -> None:
    assert device_type(4) == ("Door/window contact", "type_contact")
    assert len(DEVICE_TYPES) == 46
    device = parsed({"id": "RF:99", "type": 999})
    assert device.family == "type_unknown"
    assert device.type_name == "Unknown device (type 999)"


@pytest.mark.parametrize(
    "raw",
    [
        {},
        {"name": "x"},
        {"id": "RF:1"},
        {"id": "", "sid": "RF:1", "type": 4},
        {"id": ["RF:1"], "type": 4},
        {"id": "RF:1", "type": ""},
        {"id": "RF:1", "type": "x"},
        {"id": "RF:1", "type": 4.5},
        {"id": "RF:1", "type": [4]},
    ],
)
def test_rows_without_id_or_type_are_ignored(raw: RawRow) -> None:
    assert normalize_device(raw) is None


@pytest.mark.parametrize("raw", [None, "x", 3, ["id"]])
def test_rows_that_are_no_objects_are_ignored(raw: Any) -> None:
    assert normalize_device(raw) is None
    assert ir_appliance_devices(raw, parsed(IR_REMOTE)) == []


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("", "x"),
        (None, "Other"),
        (7.0, "7"),
        (True, "true"),
        (1e-7, "1e-7"),
        ([1], "x"),
    ],
)
def test_names(name: object, expected: str) -> None:
    raw = {"id": "x", "type": 4, "name": name, "sname": "Other"}
    assert parsed(raw).name == expected


@pytest.mark.parametrize("number", sorted(DEVICE_TYPES))
@pytest.mark.parametrize(
    "junk", [None, "", "1.2.3", "nan", [], ["a"], {}, -(10**400), 1e308, True]
)
def test_malformed_values_never_raise(number: int, junk: object) -> None:
    keys = (
        "name area zone status rssi battery_ok tamper_ok cond_ok status_ex bypass"
        " alarm_status level hue sat hue_cmode ctemp thermo_offset nuki"
    )
    raw = dict.fromkeys(keys.split(), junk) | {"id": "x", "type": number}
    device = parsed(raw)
    assert None not in device.values.values()
    assert ir_appliance_devices(raw, device) == []
    stable_id(device)


# ---- Nuki door link ------------------------------------------------------------------


def linked(door_open: bool, nuki: int = 3) -> dict[str, Device]:
    door = {**CONTACT_CLOSED, "status_ex": int(door_open)}
    return {
        "NK:00aa0002": parsed({**NUKI_UNLOCKED, "nuki": nuki}),
        "RF:00aa0001": parsed(door),
    }


@pytest.mark.parametrize(
    ("door_open", "nuki", "expected"), [(True, 3, 0), (False, 3, 3), (True, 1, 1)]
)
def test_nuki_door_link(door_open: bool, nuki: int, expected: int) -> None:
    devices = linked(door_open, nuki)
    apply_nuki_door_links(devices, {"NK:00aa0002": "RF:00aa0001"})
    assert devices["NK:00aa0002"].values["nuki_state"] == expected


def test_nuki_door_link_by_stable_id() -> None:
    devices = {
        "NK:00aa0002": parsed({**NUKI_UNLOCKED, "area": 1, "zone": 36}),
        "RF:00aa0001": parsed({**CONTACT_CLOSED, "zone": 6, "status_ex": 1}),
    }
    apply_nuki_door_links(devices, {"1-036-57": "1-006-04"})
    assert devices["NK:00aa0002"].values["nuki_state"] == 0


def test_nuki_door_link_to_unknown_devices_changes_nothing() -> None:
    devices = linked(True)
    apply_nuki_door_links(devices, {"NK:00aa0002": "gone", "gone": "RF:00aa0001"})
    assert devices["NK:00aa0002"].values["nuki_state"] == 3


# ---- IR remote -----------------------------------------------------------------------


def test_ir_appliances() -> None:
    remote = rekey_devices({"ZS:00aa04": parsed(IR_REMOTE)})["1-003-52"]
    assert remote.family == "type_ir_remotecontrol"
    appliances = ir_appliance_devices(IR_REMOTE, remote)
    assert [a.id for a in appliances] == [
        "1-003-52-a1",
        "1-003-52-a2",
        "1-003-52-a5",
    ]
    first = appliances[0]
    assert (first.name, first.family) == ("Test IR Box", "type_ir_appliance")
    assert (first.parent_id, first.panel_id) == ("1-003-52", "ZS:00aa04")
    assert (first.type, first.type_name) == (52, "IR appliance")
    assert (first.area, first.zone) == (1, 3)
    assert appliances[2].name == "Test IR Appliance 5"
    assert [a.values for a in appliances] == [
        {"mode_17": "Box on", "mode_18": "Box off", "mode_24": "Louder"},
        {"mode_33": "Key A"},
        {"mode_88": "New"},
    ]


# ---- Panel ---------------------------------------------------------------------------


def test_panel() -> None:
    panel = normalize_panel(
        {
            "updates": {
                "alarm_ex": 0,
                "dc_ex": 1,
                "battery_ok": "1",
                "tamper_ok": 1,
                "interference_ok": 0,
                "ac_activation_ok": 1,
                "rssi": "1",
                "sig_gsm_ok": 1,
            },
            "forms": {"pcondform1": {"mode": 0}, "pcondform2": {"mode": "2"}},
        }
    )
    assert panel.modes == {1: 0, 2: 2}
    assert panel.alarm_ex == 0
    assert panel.door_contacts_closed is True
    assert panel.battery_ok is True
    assert panel.tamper_ok is True
    assert panel.interference_ok is False
    assert panel.ac_ok is True
    assert panel.gsm_ok is True
    assert (panel.rssi, panel.reachable) == (1, True)


@pytest.mark.parametrize(
    "data",
    [
        None,
        {},
        [],
        "text",
        {"updates": "x", "forms": [1]},
        {"forms": {"pcondform1": 1}},
    ],
)
def test_panel_without_data(data: Any) -> None:
    panel = normalize_panel(data)
    assert panel.modes == {1: None, 2: None}
    assert panel.alarm_ex is None
    assert panel.rssi is None
    assert panel.reachable is None


# ---- JSON ----------------------------------------------------------------------------


def test_parse_json_removes_control_characters() -> None:
    assert parse_json('{"a":\r\n\f"x\ty"}') == {"a": "x y"}


@pytest.mark.parametrize(
    "text",
    ["<html>", "", "NaN", '{"a": Infinity}', "[-Infinity]", "\ufeff{}", "[" * 100000],
)
def test_parse_json_rejects_other_text(text: str) -> None:
    with pytest.raises(ValueError):  # noqa: PT011
        parse_json(text)


def test_parse_json_reports_a_decode_error() -> None:
    with pytest.raises(json.JSONDecodeError):
        parse_json("{")
