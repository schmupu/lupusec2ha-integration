"""The integration has the same entities with the same values as the add-on.

``addon_entities.json`` was written by the add-on's own code (0.5.3) without any
control enabled, from invented devices. ``addon_controls.json`` holds the entities
with the controls enabled that are on by default, those of the panel and a lock with all
controls enabled, and what the add-on sends and expects.
"""

import json
from pathlib import Path
from typing import Any

from homeassistant.const import Platform
import pytest

from custom_components.lupusec2ha import (
    alarm_control_panel,
    binary_sensor,
    button,
    climate,
    cover,
    light,
    lock,
    number,
    sensor,
    switch,
)
from custom_components.lupusec2ha.api.commands import (
    AlarmMode,
    Brightness,
    Color,
    ColorTemperature,
    Command,
    LockAction,
    MoveLock,
    Movement,
    Power,
    PressButton,
    Request,
    SetAlarmMode,
    Setpoint,
    SetThermostatMode,
    Shutter,
    TemperatureOffset,
    ThermostatMode,
    expected_after,
    requests_for,
)
from custom_components.lupusec2ha.api.models import Device, panel_as_device
from custom_components.lupusec2ha.api.parse import normalize_device, normalize_panel
from custom_components.lupusec2ha.const import DEFAULT_CONTROLS, Control

HERE = Path(__file__).parent
INTEGRATION = HERE.parent / "custom_components" / "lupusec2ha"
ADDON: dict[str, Any] = json.loads((HERE / "addon_entities.json").read_text())
TEXTS: dict[str, Any] = json.loads((INTEGRATION / "translations/en.json").read_text())
CONTROLS: dict[str, Any] = json.loads((HERE / "addon_controls.json").read_text())
ICONS: dict[str, Any] = json.loads((INTEGRATION / "icons.json").read_text())
PLATFORMS = {Platform.BINARY_SENSOR: binary_sensor, Platform.SENSOR: sensor}
CONTROL_PLATFORMS = {
    Platform.ALARM_CONTROL_PANEL: alarm_control_panel,
    Platform.BUTTON: button,
    Platform.CLIMATE: climate,
    Platform.COVER: cover,
    Platform.LIGHT: light,
    Platform.LOCK: lock,
    Platform.NUMBER: number,
    Platform.SWITCH: switch,
}
MOVEMENTS = {"up": Movement.UP, "down": Movement.DOWN, "stop": Movement.STOP}


def _entities(family: str) -> dict[str, dict[str, Any]]:
    device = Device("x", "x", 0, "x", family, "x")
    found = {}
    for platform, module in PLATFORMS.items():
        for item in module.descriptions(device):
            text_key = item.translation_key or item.key
            icon = ICONS["entity"].get(platform, {}).get(text_key, {}).get("default")
            entity = {
                "key": item.key,
                "platform": platform,
                "name": TEXTS["entity"][platform][text_key]["name"],
                "device_class": item.device_class,
                "unit": getattr(item, "native_unit_of_measurement", None),
                "state_class": getattr(item, "state_class", None),
                "icon": icon,
                "category": item.entity_category,
                "enabled": item.entity_registry_enabled_default,
                "options": getattr(item, "options", None),
            }
            assert item.key not in found
            found[item.key] = {k: v for k, v in entity.items() if v is not None}
    return found


def _state(device: Device) -> dict[str, Any]:
    state: dict[str, Any] = {}
    for platform, module in PLATFORMS.items():
        for item in module.descriptions(device):
            value = item.value_fn(device)
            if value is None:
                continue
            if platform is Platform.BINARY_SENSOR:
                assert isinstance(value, bool)
                state[item.key] = "ON" if value else "OFF"
            else:
                state[item.key] = value
    return state


@pytest.mark.parametrize("family", ADDON["entities"])
def test_same_entities(family: str) -> None:
    assert _entities(family) == {e["key"]: e for e in ADDON["entities"][family]}


@pytest.mark.parametrize("sample", ADDON["devices"], ids=lambda s: s["row"]["name"])
def test_same_device_values(sample: dict[str, Any]) -> None:
    device = normalize_device(sample["row"])

    assert device is not None
    assert _state(device) == sample["state"]


@pytest.mark.parametrize("sample", ADDON["panels"])
def test_same_panel_values(sample: dict[str, Any]) -> None:
    panel = panel_as_device(normalize_panel(sample["answer"]))

    assert _state(panel) == sample["state"]


@pytest.mark.parametrize("group", ["entities", "secured"])
def test_same_entities_with_controls(group: str) -> None:
    controls = set(DEFAULT_CONTROLS) if group == "entities" else set(Control)
    offered = {f: _offered(f, controls) for f in CONTROLS[group]}

    assert offered == CONTROLS[group]


def _offered(family: str, controls: set[Control]) -> list[list[str]]:
    device = Device("x", "x", 0, "x", family, "x", values={"mode_17": "Power"})
    platforms = PLATFORMS | CONTROL_PLATFORMS
    return sorted(
        [str(platform), item.key]
        for platform, module in platforms.items()
        for item in module.descriptions(device)
        if item.offered_with(controls)
    )


@pytest.mark.parametrize(
    "sample",
    CONTROLS["commands"],
    ids=lambda s: str([*s["command"].values(), *s["device"]["values"].values()]),
)
def test_same_commands(sample: dict[str, Any]) -> None:
    device = Device(
        "x", "ZS:00aa0004", 0, "x", area=1, zone=4, name="x", **sample["device"]
    )
    match sample["command"]:
        case {"kind": "power", "on": on}:
            command: Command = Power(on)
        case {"kind": "brightness", "percent": percent}:
            command = Brightness(percent)
        case {"kind": "color", "hue": hue, "sat": saturation}:
            command = Color(hue, saturation)
        case {"kind": "colorTemp", "kelvin": kelvin}:
            command = ColorTemperature(kelvin)
        case {"kind": "shutter", "action": action}:
            command = Shutter(MOVEMENTS[action])
        case {"kind": "setpoint", "celsius": celsius}:
            command = Setpoint(celsius)
        case {"kind": "thermoMode", "mode": mode}:
            command = SetThermostatMode(ThermostatMode(mode))
        case {"kind": "thermoOffset", "celsius": celsius}:
            command = TemperatureOffset(celsius)
        case {"kind": "ir", "mode": number_}:
            command = PressButton(number_)
        case {"kind": "lock", "action": action}:
            command = MoveLock(LockAction[action.upper()])
        case {"kind": "arm", "area": area, "mode": mode}:
            command = SetAlarmMode(area, AlarmMode(mode))
            # The one difference on purpose: the add-on shows the mode in advance.
            sample = sample | {"expected": {}}
        case _:
            pytest.fail("unknown command")

    assert requests_for(device, command) == tuple(
        Request(r["path"], r["form"]) for r in sample["requests"]
    )
    expected = {item.key: item.value for item in expected_after(command)}
    assert expected == sample["expected"]


def test_translations_are_complete_and_used() -> None:
    german = json.loads((INTEGRATION / "translations/de.json").read_text())
    used: dict[str, set[str]] = {platform: set() for platform in PLATFORMS}
    for family in ADDON["entities"]:
        device = Device("x", "x", 0, "x", family, "x")
        for platform, module in PLATFORMS.items():
            for item in module.descriptions(device):
                text_key = item.translation_key or item.key
                used[platform].add(text_key)
                for texts in (TEXTS, german):
                    text = texts["entity"][platform][text_key]
                    states = getattr(item, "options", None) or []
                    assert text["name"]
                    assert set(text.get("state", {})) == set(states)

    used[Platform.NUMBER] = {"offset"}
    used[Platform.ALARM_CONTROL_PANEL] = {"arm1", "arm2"}
    used[Platform.BUTTON] = {"door_open"}

    for texts in (TEXTS, german):
        assert texts["entity"][Platform.NUMBER]["offset"]["name"]
        assert {p: set(t) for p, t in texts["entity"].items()} == used
        assert set(texts["selector"]["controls"]["options"]) == set(Control)
