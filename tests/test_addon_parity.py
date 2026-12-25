"""The integration has the same entities with the same values as the add-on.

``addon_entities.json`` was written by the add-on's own code (0.5.3) without any
control enabled, from invented devices. ``addon_controls.json`` holds the entities
with switches and lights enabled, and what the add-on sends and expects.
"""

import json
from pathlib import Path
from typing import Any

from homeassistant.const import Platform
import pytest

from custom_components.lupusec2ha import binary_sensor, light, sensor, switch
from custom_components.lupusec2ha.api.commands import (
    Brightness,
    Color,
    ColorTemperature,
    Command,
    Power,
    Request,
    expected_after,
    request_for,
)
from custom_components.lupusec2ha.api.models import Device, panel_as_device
from custom_components.lupusec2ha.api.parse import normalize_device, normalize_panel
from custom_components.lupusec2ha.const import Control

HERE = Path(__file__).parent
INTEGRATION = HERE.parent / "custom_components" / "lupusec2ha"
ADDON: dict[str, Any] = json.loads((HERE / "addon_entities.json").read_text())
TEXTS: dict[str, Any] = json.loads((INTEGRATION / "translations/en.json").read_text())
CONTROLS: dict[str, Any] = json.loads((HERE / "addon_controls.json").read_text())
ICONS: dict[str, Any] = json.loads((INTEGRATION / "icons.json").read_text())
PLATFORMS = {Platform.BINARY_SENSOR: binary_sensor, Platform.SENSOR: sensor}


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


@pytest.mark.parametrize("family", CONTROLS["entities"])
def test_same_entities_with_switches_and_lights(family: str) -> None:
    device = Device("x", "x", 0, "x", family, "x")
    platforms = PLATFORMS | {Platform.LIGHT: light, Platform.SWITCH: switch}
    offered = [
        [platform, item.key]
        for platform, module in platforms.items()
        for item in module.descriptions(device)
        if item.offered_with({Control.SWITCH, Control.LIGHT})
    ]

    assert sorted(offered) == CONTROLS["entities"][family]


@pytest.mark.parametrize(
    "sample", CONTROLS["commands"], ids=lambda s: str(s["command"].values())
)
def test_same_commands(sample: dict[str, Any]) -> None:
    device = Device("1-004-74", "ZS:00aa0004", 74, "x", "type_hue", "x", 1, 4)
    match sample["command"]:
        case {"kind": "power", "on": on}:
            command: Command = Power(on)
        case {"kind": "brightness", "percent": percent}:
            command = Brightness(percent)
        case {"kind": "color", "hue": hue, "sat": saturation}:
            command = Color(hue, saturation)
        case {"kind": "colorTemp", "kelvin": kelvin}:
            command = ColorTemperature(kelvin)
        case _:
            pytest.fail("unknown command")

    assert request_for(device, command) == Request(sample["path"], sample["form"])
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

    for texts in (TEXTS, german):
        assert {p: set(t) for p, t in texts["entity"].items()} == used
        assert set(texts["selector"]["controls"]["options"]) == set(Control)
