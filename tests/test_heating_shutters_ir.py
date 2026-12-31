"""Tests of thermostats, shutters and IR buttons in a running Home Assistant."""

import asyncio
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lupusec2ha.const import DOMAIN
from custom_components.lupusec2ha.coordinator import LupusecCoordinator

from .fake_panel import IR_ID, SHUTTER_ID, THERMOSTAT_ID, FakePanel
from .test_control import EXECUTE, _call, _poll_for, _record, _sent, _set_up, _state

THERMO = "/action/deviceEditThermoPost"
FORM = "/action/deviceEditThermoGet"
IR = "/action/deviceDoUPICPost"
THERMOSTAT = "climate.test_thermostat"
OFFSET = "number.test_thermostat_temperature_offset"
SHUTTER = "cover.test_shutter"
POWER = "button.test_remote_test_appliance_power"

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


@pytest.fixture
async def coordinator(
    hass: HomeAssistant, config_entry: MockConfigEntry, panel: FakePanel
) -> LupusecCoordinator:
    panel.ir_devices[0]["mode_name_18"] = "Louder"
    panel.ir_devices[0].update(appliance_2="Second", mode_name_33="Power")
    coordinator = await _set_up(hass, config_entry)
    # The thermostat's form is read next to the first poll.
    await hass.async_block_till_done(wait_background_tasks=True)
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    return coordinator


def _thermo(panel: FakePanel) -> list[dict[str, str]]:
    return [
        {k: v for k, v in r.form.items() if k != "id"}
        for r in panel.requests
        if r.path == THERMO
    ]


def _status(panel: FakePanel) -> str:
    row = panel.device(THERMOSTAT_ID)
    assert row is not None
    return str(row["status"])


async def test_thermostat_shows_what_the_panel_reports(
    hass: HomeAssistant, coordinator: LupusecCoordinator, panel: FakePanel
) -> None:
    state = _state(hass, THERMOSTAT)
    assert state.state == "heat"
    expected = {
        "temperature": 18,
        "current_temperature": 19,
        "hvac_action": "idle",
        "min_temp": 4.5,
        "max_temp": 30,
        "target_temp_step": 0.5,
        "hvac_modes": ["off", "heat", "auto"],
    }
    assert expected.items() <= state.attributes.items()

    row = panel.device(THERMOSTAT_ID)
    assert row is not None
    row["status"] = (
        row["status"].replace("VALVE} 0", "VALVE} 40").replace("MANUAL", "AUTO")
    )
    await coordinator.async_refresh()
    state = _state(hass, THERMOSTAT)
    assert (state.state, state.attributes["hvac_action"]) == ("auto", "heating")


async def test_modes(
    hass: HomeAssistant, coordinator: LupusecCoordinator, panel: FakePanel
) -> None:
    """A thermostat that is off has to be switched on first."""
    for mode in ("off", "auto", "heat"):
        await _call(hass, THERMOSTAT, "set_hvac_mode", hvac_mode=mode)
        assert _state(hass, THERMOSTAT).state == mode
        await coordinator.async_refresh()
        assert _state(hass, THERMOSTAT).state == mode

    assert _thermo(panel) == [
        {"act": "t_mode", "thermo_mode": "0"},
        {"act": "t_mode", "thermo_mode": "4"},
        {"act": "t_schd_setting", "thermo_schd_setting": "1"},
        {"act": "t_schd_setting", "thermo_schd_setting": "0"},
    ]


async def test_quick_mode_changes_reach_the_last_one(
    hass: HomeAssistant, coordinator: LupusecCoordinator, panel: FakePanel
) -> None:
    """None may be skipped: "auto" alone would leave the thermostat off."""
    panel.delays[THERMO] = 0.05
    panel.state_delay = 0.1
    seen = _record(hass, THERMOSTAT, lambda state: state.state)
    wanted = ["off", "heat", "auto"]
    polls = hass.async_create_task(_poll_for(coordinator, 0.8))
    calls = []
    for mode in wanted:
        calls.append(
            hass.async_create_task(
                _call(hass, THERMOSTAT, "set_hvac_mode", hvac_mode=mode)
            )
        )
        await asyncio.sleep(0.01)
    await asyncio.gather(*calls, polls)

    assert seen == wanted
    assert "{WEB_MSG_TRV_AUTO}" in _status(panel)


async def test_target_temperature_never_jumps_back(
    hass: HomeAssistant, coordinator: LupusecCoordinator, panel: FakePanel
) -> None:
    panel.delays[THERMO] = 0.1
    panel.state_delay = 0.15
    targets = [18.5, 19.0, 19.5, 20.0, 20.5, 21.0, 21.5]
    seen = _record(hass, THERMOSTAT, lambda state: state.attributes["temperature"])
    polls = hass.async_create_task(_poll_for(coordinator, 1))
    calls = []
    for target in targets:
        calls.append(
            hass.async_create_task(
                _call(hass, THERMOSTAT, "set_temperature", temperature=target)
            )
        )
        await asyncio.sleep(0.02)
    await asyncio.gather(*calls, polls)

    assert seen == targets
    sent = [form["thermo_setpoint"] for form in _thermo(panel)]
    assert sent[0] == "1850"
    assert sent[-1] == "2150"
    assert len(sent) < len(targets)
    assert "SETPOINT} 21.5" in _status(panel)


async def test_temperature_together_with_a_mode(
    hass: HomeAssistant, coordinator: LupusecCoordinator, panel: FakePanel
) -> None:
    """The temperature must not replace the mode waiting before it."""
    panel.delays[THERMO] = 0.05
    first = hass.async_create_task(
        _call(hass, THERMOSTAT, "set_temperature", temperature=19)
    )
    await asyncio.sleep(0.02)
    await _call(hass, THERMOSTAT, "set_temperature", temperature=22, hvac_mode="auto")
    await first

    state = _state(hass, THERMOSTAT)
    assert (state.state, state.attributes["temperature"]) == ("auto", 22)
    assert [form["act"] for form in _thermo(panel)] == [
        "t_setpoint",
        "t_schd_setting",
        "t_setpoint",
    ]


async def test_failure_in_the_middle_is_reported(
    hass: HomeAssistant, coordinator: LupusecCoordinator, panel: FakePanel
) -> None:
    panel.drops[THERMO] = 2
    with pytest.raises(HomeAssistantError):
        await _call(hass, THERMOSTAT, "set_hvac_mode", hvac_mode="off")

    assert _state(hass, THERMOSTAT).state == "heat"


async def test_offset_is_read_back_soon(
    hass: HomeAssistant,
    coordinator: LupusecCoordinator,
    panel: FakePanel,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Even if another command follows at once; otherwise it takes a minute."""
    monkeypatch.setattr(
        "custom_components.lupusec2ha.coordinator.READ_BACK_AFTER", (0.1, 0.2)
    )
    assert _state(hass, OFFSET).state == "-1"
    before = panel.paths().count(FORM)
    await _call(hass, OFFSET, "set_value", value=1.5)
    assert _state(hass, OFFSET).state == "1.5"
    await _call(hass, THERMOSTAT, "set_temperature", temperature=20)
    await asyncio.sleep(0.4)
    assert panel.paths().count(FORM) == before + 2

    # Not only the expected value: a later change by hand shows as well.
    assert panel.thermo_offsets[THERMOSTAT_ID] == 15
    await coordinator.async_refresh()
    assert not coordinator.expectations._items
    assert _state(hass, OFFSET).state == "1.5"
    # Later commands do not read the form.
    await _call(hass, THERMOSTAT, "set_temperature", temperature=21)
    await asyncio.sleep(0.4)
    assert panel.paths().count(FORM) == before + 2


async def test_shutter_without_a_position(
    hass: HomeAssistant, coordinator: LupusecCoordinator, panel: FakePanel
) -> None:
    """The last command is shown."""
    panel.state_delay = 60
    state = _state(hass, SHUTTER)
    assert state.state == "unknown"
    assert state.attributes["assumed_state"] is True
    assert state.attributes["supported_features"] == 11
    for service, shown in (
        ("open_cover", "open"),
        ("stop_cover", "open"),
        ("close_cover", "closed"),
    ):
        await _call(hass, SHUTTER, service)
        assert _state(hass, SHUTTER).state == shown

    assert _sent(panel, EXECUTE, "exec") == [
        "a=1&z=5&shutter=on",
        "a=1&z=5&shutter=stop",
        "a=1&z=5&shutter=off",
    ]


def _shutter(hass: HomeAssistant) -> tuple[str, int | None]:
    state = _state(hass, SHUTTER)
    return state.state, state.attributes.get("current_position")


async def _report(
    coordinator: LupusecCoordinator, panel: FakePanel, level: int
) -> None:
    row = panel.device(SHUTTER_ID)
    assert row is not None
    row["level"] = level
    await coordinator.async_refresh()
    await coordinator.hass.async_block_till_done()


async def test_shutter_shows_the_reported_position(
    hass: HomeAssistant, coordinator: LupusecCoordinator, panel: FakePanel
) -> None:
    """Also after it was moved by hand."""
    for level, shown in ((0, "closed"), (24, "open"), (100, "open"), (0, "closed")):
        await _report(coordinator, panel, level)
        assert _shutter(hass) == (shown, level)

    attributes = _state(hass, SHUTTER).attributes
    assert attributes["supported_features"] == 15
    assert not attributes.get("assumed_state")


@pytest.mark.parametrize(
    ("before", "position", "moving", "arrived"),
    [
        (0, 50, "opening", "open"),
        (100, 50, "closing", "open"),
        (50, 0, "closing", "closed"),
    ],
)
async def test_shutter_position_never_jumps_back(
    hass: HomeAssistant,
    coordinator: LupusecCoordinator,
    panel: FakePanel,
    before: int,
    position: int,
    moving: str,
    arrived: str,
) -> None:
    await _report(coordinator, panel, before)
    panel.state_delay = 0.2
    seen = _record(
        hass, SHUTTER, lambda s: (s.state, s.attributes.get("current_position"))
    )
    await _call(hass, SHUTTER, "set_cover_position", position=position)
    await _poll_for(coordinator, 0.4)

    assert seen == [(moving, position), (arrived, position)]
    dimmer = "/action/deviceSwitchDimmerPost"
    assert [r.form for r in panel.requests if r.path == dimmer] == [
        {"id": SHUTTER_ID, "level": str(position)}
    ]


async def test_stopped_shutter_has_no_position_until_it_is_reported(
    hass: HomeAssistant, coordinator: LupusecCoordinator, panel: FakePanel
) -> None:
    await _report(coordinator, panel, 0)
    panel.state_delay = 60
    await _call(hass, SHUTTER, "open_cover")
    assert _shutter(hass) == ("opening", 100)
    await _call(hass, SHUTTER, "stop_cover")
    await _poll_for(coordinator, 0.1)
    assert _shutter(hass) == ("open", None)
    await _report(coordinator, panel, 24)
    assert _shutter(hass) == ("open", 24)
    # Nothing was moving: the reported position stays.
    await _call(hass, SHUTTER, "stop_cover")
    assert _shutter(hass) == ("open", 24)


async def test_shutter_that_does_not_move(
    hass: HomeAssistant,
    coordinator: LupusecCoordinator,
    panel: FakePanel,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """After a while the panel is right, even without anything new from it."""
    monkeypatch.setattr("custom_components.lupusec2ha.cover.TRAVEL_HOLD", 0.2)
    await _report(coordinator, panel, 100)
    panel.state_delay = 60
    await _call(hass, SHUTTER, "set_cover_position", position=30)
    assert _shutter(hass) == ("closing", 30)
    await asyncio.sleep(0.4)
    assert _shutter(hass) == ("open", 100)


async def test_failed_shutter_position_is_taken_back(
    hass: HomeAssistant, coordinator: LupusecCoordinator, panel: FakePanel
) -> None:
    await _report(coordinator, panel, 100)
    panel.drops["/action/deviceSwitchDimmerPost"] = 2
    with pytest.raises(HomeAssistantError):
        await _call(hass, SHUTTER, "set_cover_position", position=30)

    assert _shutter(hass) == ("open", 100)


async def test_stop_replaces_a_waiting_position(
    hass: HomeAssistant, coordinator: LupusecCoordinator, panel: FakePanel
) -> None:
    await _report(coordinator, panel, 0)
    panel.state_delay = 60
    panel.delays[EXECUTE] = 0.1
    calls = [hass.async_create_task(_call(hass, SHUTTER, "open_cover"))]
    await asyncio.sleep(0.02)
    calls.append(
        hass.async_create_task(_call(hass, SHUTTER, "set_cover_position", position=30))
    )
    await asyncio.sleep(0.02)
    calls.append(hass.async_create_task(_call(hass, SHUTTER, "stop_cover")))
    await asyncio.gather(*calls)

    assert _sent(panel, EXECUTE, "exec") == [
        "a=1&z=5&shutter=on",
        "a=1&z=5&shutter=stop",
    ]
    assert "/action/deviceSwitchDimmerPost" not in panel.paths()
    assert _shutter(hass) == ("open", None)


async def test_failed_shutter_command_changes_nothing(
    hass: HomeAssistant, coordinator: LupusecCoordinator, panel: FakePanel
) -> None:
    panel.drops[EXECUTE] = 2
    with pytest.raises(HomeAssistantError):
        await _call(hass, SHUTTER, "close_cover")

    assert _state(hass, SHUTTER).state == "unknown"


async def test_stop_replaces_a_waiting_movement(
    hass: HomeAssistant, coordinator: LupusecCoordinator, panel: FakePanel
) -> None:
    panel.delays[EXECUTE] = 0.1
    calls = []
    for service in ("open_cover", "close_cover", "stop_cover"):
        calls.append(hass.async_create_task(_call(hass, SHUTTER, service)))
        await asyncio.sleep(0.02)
    await asyncio.gather(*calls)

    assert _sent(panel, EXECUTE, "exec") == [
        "a=1&z=5&shutter=on",
        "a=1&z=5&shutter=stop",
    ]


async def test_every_press_of_a_button_counts(
    hass: HomeAssistant, coordinator: LupusecCoordinator, panel: FakePanel
) -> None:
    """One after the other, also across the appliances of a remote."""
    panel.delays[IR] = 0.05
    louder = "button.test_remote_test_appliance_louder"
    other = "button.test_remote_second_power"
    assert _state(hass, louder).name == "Test Remote Test Appliance Louder"
    panel.peak = 0
    await asyncio.gather(*(_call(hass, b, "press") for b in [louder] * 3 + [other]))

    assert _sent(panel, IR, "mode") == ["18", "18", "18", "33"]
    assert _sent(panel, IR, "id") == [IR_ID] * 4
    assert panel.peak == 1


async def test_button_without_a_name_is_unavailable(
    hass: HomeAssistant, coordinator: LupusecCoordinator, panel: FakePanel
) -> None:
    panel.ir_devices[0]["mode_name_18"] = ""
    panel.ir_devices[0]["mode_name_19"] = "Quieter"
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    louder = _state(hass, "button.test_remote_test_appliance_louder")
    assert louder.state == "unavailable"
    quieter = _state(hass, "button.test_remote_test_appliance_quieter")
    assert quieter.state == "unknown"


async def test_disabled_controls_leave_nothing_behind(
    hass: HomeAssistant, coordinator: LupusecCoordinator, config_entry: MockConfigEntry
) -> None:
    async def reload(controls: list[str]) -> dict[str, Any]:
        hass.config_entries.async_update_entry(
            config_entry, options={"scan_interval": 60, "controls": controls}
        )
        assert await hass.config_entries.async_reload(config_entry.entry_id)
        await hass.async_block_till_done(wait_background_tasks=True)
        # The offset comes with the second poll.
        await config_entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
        found = er.async_entries_for_config_entry(
            er.async_get(hass), config_entry.entry_id
        )
        return {e.entity_id: e.unique_id for e in found}

    def appliances() -> int:
        registry = dr.async_get(hass)
        return sum(
            (DOMAIN, f"lupusec2ha_lupusec_1-008-52-a{number}") in device.identifiers
            for device in dr.async_entries_for_config_entry(
                registry, config_entry.entry_id
            )
            for number in (1, 2)
        )

    controls = {THERMOSTAT, OFFSET, SHUTTER, POWER}
    assert appliances() == 2
    assert not controls & set(await reload([]))
    assert appliances() == 0
    assert controls <= set(await reload(["climate", "cover", "remote"]))
    assert appliances() == 2
