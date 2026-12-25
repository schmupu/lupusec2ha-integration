"""Tests of switching and dimming in a running Home Assistant.

Polls run next to the commands every 20 ms, and the panel answers and applies a
command late: the conditions under which values can jump back.
"""

import asyncio
from collections.abc import Callable
from typing import Any

from homeassistant.const import ATTR_ENTITY_ID, EVENT_STATE_CHANGED
from homeassistant.core import Event, HomeAssistant, State, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lupusec2ha import control
from custom_components.lupusec2ha.const import DOMAIN
from custom_components.lupusec2ha.coordinator import LupusecCoordinator

from .fake_panel import HUE_ID, POWER_SWITCH_ID, FakePanel

EXECUTE = "/action/haExecutePost"
DIMMER = "/action/deviceSwitchDimmerPost"
LAMP_UID = "lupusec2ha_lupusec_1-004-74"
PLUG_UID = "lupusec2ha_lupusec_1-003-48"
LAMP = "light.test_lamp"
PLUG = "switch.test_plug"

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


async def _set_up(
    hass: HomeAssistant, entry: MockConfigEntry, **options: Any
) -> LupusecCoordinator:
    if entry not in hass.config_entries.async_entries():
        entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        entry, options={"scan_interval": 60, **options}
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator: LupusecCoordinator = entry.runtime_data
    return coordinator


@pytest.fixture
async def coordinator(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> LupusecCoordinator:
    return await _set_up(hass, config_entry)


def _state(hass: HomeAssistant, entity_id: str) -> State:
    state = hass.states.get(entity_id)
    assert state is not None
    return state


async def _call(hass: HomeAssistant, entity_id: str, service: str, **data: Any) -> None:
    await hass.services.async_call(
        entity_id.split(".", maxsplit=1)[0],
        service,
        {ATTR_ENTITY_ID: entity_id, **data},
        blocking=True,
    )


def _sent(panel: FakePanel, path: str, key: str) -> list[str]:
    return [r.form[key] for r in panel.requests if r.path == path]


def _record(
    hass: HomeAssistant, entity_id: str, read: Callable[[State], Any]
) -> list[Any]:
    """Every value that is ever shown, without repetitions."""
    seen: list[Any] = []

    @callback
    def changed(event: Event[Any]) -> None:
        state = event.data["new_state"]
        if event.data["entity_id"] == entity_id and state:
            value = read(state)
            if not seen or seen[-1] != value:
                seen.append(value)

    hass.bus.async_listen(EVENT_STATE_CHANGED, changed)
    return seen


async def _poll_for(coordinator: LupusecCoordinator, seconds: float) -> None:
    until = coordinator.hass.loop.time() + seconds
    while coordinator.hass.loop.time() < until:
        await coordinator.async_refresh()
        await asyncio.sleep(0.02)


@pytest.mark.parametrize("gap", [0.0, 0.03, 0.2], ids=["burst", "quick", "slow"])
@pytest.mark.parametrize("last", ["on", "off"])
async def test_quick_switching_never_jumps_back(
    hass: HomeAssistant,
    coordinator: LupusecCoordinator,
    panel: FakePanel,
    gap: float,
    last: str,
) -> None:
    """Shown is always what was asked for last, whatever the panel still reports."""
    panel.delays[EXECUTE] = 0.1
    panel.state_delay = 0.15
    seen = _record(hass, PLUG, lambda state: state.state)
    wanted = ["on", "off"] * 4 + (["on"] if last == "on" else [])
    polls = hass.async_create_task(_poll_for(coordinator, len(wanted) * gap + 1))
    calls = []
    for state in wanted:
        calls.append(hass.async_create_task(_call(hass, PLUG, f"turn_{state}")))
        await asyncio.sleep(gap)
        assert _state(hass, PLUG).state == state
    await asyncio.gather(*calls, polls)

    assert seen == wanted
    row = panel.device(POWER_SWITCH_ID)
    assert row is not None
    assert row["status_ex"] == (last == "on")


async def test_switching_by_hand_shows_once_the_panel_confirmed(
    hass: HomeAssistant, coordinator: LupusecCoordinator, panel: FakePanel
) -> None:
    await _call(hass, PLUG, "turn_on")
    await coordinator.async_refresh()
    meter = panel.power_switches[0]
    assert "PSS_ON" in meter["status"]
    meter["status"] = meter["status"].replace("PSS_ON", "PSS_OFF")
    await coordinator.async_refresh()

    assert _state(hass, PLUG).state == "off"


async def test_slider_never_jumps_back(
    hass: HomeAssistant, coordinator: LupusecCoordinator, panel: FakePanel
) -> None:
    """The first and the last value reach the panel, few of those in between."""
    panel.delays[DIMMER] = 0.1
    panel.state_delay = 0.2
    levels = list(range(10, 100, 5))
    seen = _record(hass, LAMP, lambda state: state.attributes.get("brightness"))
    polls = hass.async_create_task(_poll_for(coordinator, 1.5))
    calls = []
    started = hass.loop.time()
    for level in levels:
        calls.append(
            hass.async_create_task(_call(hass, LAMP, "turn_on", brightness_pct=level))
        )
        await asyncio.sleep(0.02)
    dragged = hass.loop.time() - started
    await asyncio.gather(*calls, polls)

    assert seen == sorted(seen)
    assert len(seen) == len(levels)
    sent = [int(level) for level in _sent(panel, DIMMER, "level")]
    assert sent[0] == levels[0]
    assert sent[-1] == levels[-1]
    # One at a time: as many as fit into the drag, and the last one.
    assert len(sent) <= dragged / panel.delays[DIMMER] + 2
    assert not _sent(panel, EXECUTE, "exec")
    row = panel.device(HUE_ID)
    assert row is not None
    assert row["level"] == levels[-1]


async def test_off_during_a_slider_drag_stays_off(
    hass: HomeAssistant, coordinator: LupusecCoordinator, panel: FakePanel
) -> None:
    panel.delays[DIMMER] = 0.1
    calls = [
        hass.async_create_task(_call(hass, LAMP, "turn_on", brightness_pct=level))
        for level in (20, 40)
    ]
    await asyncio.sleep(0.03)
    calls += [
        hass.async_create_task(_call(hass, LAMP, "turn_on", brightness_pct=60)),
        hass.async_create_task(_call(hass, LAMP, "turn_off")),
    ]
    await asyncio.gather(*calls)

    assert _state(hass, LAMP).state == "off"
    assert "60" not in _sent(panel, DIMMER, "level")
    assert _sent(panel, EXECUTE, "exec") == ["a=1&z=4&sw=off&pd="]


async def test_on_after_a_brightness_is_not_sent(
    hass: HomeAssistant, coordinator: LupusecCoordinator, panel: FakePanel
) -> None:
    """Sent as well, it would set the brightness from before."""
    panel.delays[DIMMER] = 0.1
    await asyncio.gather(
        _call(hass, LAMP, "turn_on", brightness_pct=40), _call(hass, LAMP, "turn_on")
    )

    assert _sent(panel, DIMMER, "level") == ["40"]
    assert not _sent(panel, EXECUTE, "exec")


async def test_light_commands_and_attributes(
    hass: HomeAssistant, coordinator: LupusecCoordinator, panel: FakePanel
) -> None:
    await _call(hass, LAMP, "turn_on")
    assert _state(hass, LAMP).state == "on"
    await _call(hass, LAMP, "turn_on", hs_color=[120, 50], brightness=128)
    state = _state(hass, LAMP)
    assert state.attributes["color_mode"] == "hs"
    assert state.attributes["hs_color"] == (120, 50)
    assert state.attributes["brightness"] == 128
    await _call(hass, LAMP, "turn_on", color_temp_kelvin=2700)
    state = _state(hass, LAMP)
    assert state.attributes["color_mode"] == "color_temp"
    assert state.attributes["color_temp_kelvin"] == 2700
    assert state.attributes["supported_color_modes"] == ["color_temp", "hs"]
    await _call(hass, LAMP, "turn_on", brightness=1)

    assert _sent(panel, EXECUTE, "exec") == [
        "a=1&z=4&sw=on&pd=",
        "a=1&z=4&dimmer=on&hue=84,127,-1,-1,-1&pd=",
        "a=1&z=4&dimmer=on&hue=-1,-1,461,-1,-1&pd=",
    ]
    assert _sent(panel, DIMMER, "level") == ["50", "1"]
    assert _sent(panel, DIMMER, "id") == [HUE_ID] * 2


async def test_result_is_read_soon(
    hass: HomeAssistant,
    coordinator: LupusecCoordinator,
    panel: FakePanel,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without waiting for the next poll, and once per pause for many commands."""
    monkeypatch.setattr(
        "custom_components.lupusec2ha.coordinator.READ_BACK_AFTER", (0.1, 0.2)
    )
    before = panel.paths().count("/action/deviceListGet")
    for state in ("on", "off", "on"):
        await _call(hass, PLUG, f"turn_{state}")
    await asyncio.sleep(0.4)

    assert panel.paths().count("/action/deviceListGet") == before + 2


async def test_failed_command_is_reported_and_taken_back(
    hass: HomeAssistant, coordinator: LupusecCoordinator, panel: FakePanel
) -> None:
    panel.drops[EXECUTE] = 2
    seen = _record(hass, PLUG, lambda state: state.state)

    with pytest.raises(HomeAssistantError) as error:
        await _call(hass, PLUG, "turn_on")

    assert error.value.translation_key == "command_failed"
    assert "Test Plug" in str(error.value)
    assert seen == ["on", "off"]


async def test_failure_during_a_poll_is_shown(
    hass: HomeAssistant, coordinator: LupusecCoordinator, panel: FakePanel
) -> None:
    """The poll began before and ended after it, with unchanged data."""
    panel.drops[EXECUTE] = 2
    panel.delays["/action/deviceListGet"] = 0.2
    poll = hass.async_create_task(coordinator.async_refresh())
    await asyncio.sleep(0.05)
    with pytest.raises(HomeAssistantError):
        await _call(hass, PLUG, "turn_on")
    await poll
    await hass.async_block_till_done()

    assert _state(hass, PLUG).state == "off"


async def test_user_without_rights(
    hass: HomeAssistant, coordinator: LupusecCoordinator, panel: FakePanel
) -> None:
    panel.read_only = True

    with pytest.raises(HomeAssistantError) as error:
        await _call(hass, PLUG, "turn_on")

    assert error.value.translation_key == "command_refused"
    assert _state(hass, PLUG).state == "off"
    assert not list(hass.config_entries.flow.async_progress())


async def test_command_that_waited_too_long_is_not_sent(
    hass: HomeAssistant,
    coordinator: LupusecCoordinator,
    panel: FakePanel,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(control, "COMMAND_MAX_WAIT", 0.05)
    panel.delays[EXECUTE] = 0.2
    first = hass.async_create_task(_call(hass, PLUG, "turn_on"))
    await asyncio.sleep(0.02)

    with pytest.raises(HomeAssistantError):
        await _call(hass, PLUG, "turn_off")
    await first

    assert len(_sent(panel, EXECUTE, "exec")) == 1
    await coordinator.async_refresh()
    assert _state(hass, PLUG).state == "on"


async def test_unload_during_a_command(
    hass: HomeAssistant,
    coordinator: LupusecCoordinator,
    config_entry: MockConfigEntry,
    panel: FakePanel,
) -> None:
    panel.delays[EXECUTE] = 5
    call = hass.async_create_task(_call(hass, PLUG, "turn_on"))
    await asyncio.sleep(0.05)
    assert await hass.config_entries.async_unload(config_entry.entry_id)

    with pytest.raises(HomeAssistantError):
        await asyncio.wait_for(call, 1)


async def test_controls_replace_the_read_only_entities(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    """And the other way round; settings of the user survive."""
    registry = er.async_get(hass)

    def ids() -> dict[str, str]:
        return {
            f"{e.domain}.{e.unique_id}": e.entity_id
            for e in er.async_entries_for_config_entry(registry, config_entry.entry_id)
        }

    await _set_up(hass, config_entry, controls=[])
    stand_ins = {
        f"binary_sensor.{PLUG_UID}_switch",
        f"binary_sensor.{LAMP_UID}_switch",
        f"sensor.{LAMP_UID}_level",
    }
    controls = {f"switch.{PLUG_UID}_relay", f"light.{LAMP_UID}_light"}
    before = ids()
    assert stand_ins <= set(before)
    assert not controls & set(before)
    sensor = before[f"sensor.{LAMP_UID}_level"]
    registry.async_update_entity(sensor, new_entity_id="sensor.my_own_name")

    hass.config_entries.async_update_entry(
        config_entry, options={"scan_interval": 60, "controls": ["switch", "light"]}
    )
    assert await hass.config_entries.async_reload(config_entry.entry_id)
    await hass.async_block_till_done()
    assert controls <= set(ids())
    assert not stand_ins & set(ids())

    hass.config_entries.async_update_entry(
        config_entry, options={"scan_interval": 60, "controls": []}
    )
    assert await hass.config_entries.async_reload(config_entry.entry_id)
    await hass.async_block_till_done()
    assert not controls & set(ids())
    assert ids()[f"sensor.{LAMP_UID}_level"] == "sensor.my_own_name"
    assert registry.async_get_entity_id("light", DOMAIN, f"{LAMP_UID}_light") is None
