"""Tests of the alarm and the lock in a running Home Assistant."""

import asyncio
import json
from typing import Any

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import ATTR_ENTITY_ID, EVENT_STATE_CHANGED
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lupusec2ha import alarm_code, control, coordinator as polling
from custom_components.lupusec2ha.api.expectations import Expected
from custom_components.lupusec2ha.const import DEFAULT_CONTROLS, DOMAIN, Control
from custom_components.lupusec2ha.coordinator import LupusecCoordinator
from custom_components.lupusec2ha.diagnostics import async_get_config_entry_diagnostics

from .fake_panel import CONTACT_ID, NUKI_ID, FakePanel

ARM = "/action/panelCondPost"
MOVE = "/action/nukiCmd"
PREFIX = "lupusec2ha_lupusec_"
LOCK_UID = f"{PREFIX}1-007-57_door_lock"
CODE = "482913"

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


@pytest.fixture(autouse=True)
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(polling, "CONFIRM_WITHIN", 0.5)
    monkeypatch.setattr(polling, "CONFIRM_EVERY", 0.02)
    monkeypatch.setattr(control, "LOCK_PAUSE", 0.02)


async def _set_up(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    code: str | None = None,
    **options: Any,
) -> LupusecCoordinator:
    entry.add_to_hass(hass)
    data = dict(entry.data)
    if code:
        data["alarm_code"] = await hass.async_add_executor_job(
            alarm_code.hash_code, code
        )
    controls = [str(item) for item in Control]
    hass.config_entries.async_update_entry(
        entry,
        data=data,
        options={"scan_interval": 60, "controls": controls, **options},
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator: LupusecCoordinator = entry.runtime_data
    return coordinator


def _id(hass: HomeAssistant, domain: str, unique_id: str) -> str:
    entity_id = er.async_get(hass).async_get_entity_id(domain, DOMAIN, unique_id)
    assert entity_id
    return entity_id


def _area(hass: HomeAssistant, area: int = 1) -> str:
    return _id(hass, "alarm_control_panel", f"{PREFIX}panel_arm{area}")


def _lock(hass: HomeAssistant) -> str:
    return _id(hass, "lock", LOCK_UID)


def _state(hass: HomeAssistant, entity_id: str) -> str:
    state = hass.states.get(entity_id)
    assert state
    return state.state


async def _call(hass: HomeAssistant, entity_id: str, service: str, **data: Any) -> None:
    await hass.services.async_call(
        entity_id.split(".", maxsplit=1)[0],
        service,
        {ATTR_ENTITY_ID: entity_id, **data},
        blocking=True,
    )


def _sent(panel: FakePanel, path: str) -> list[dict[str, str]]:
    return [r.form for r in panel.requests if r.path == path]


def _record(hass: HomeAssistant, entity_id: str) -> list[str]:
    seen: list[str] = []

    @callback
    def changed(event: Event[Any]) -> None:
        state = event.data["new_state"]
        if (
            event.data["entity_id"] == entity_id
            and state
            and (not seen or seen[-1] != state.state)
        ):
            seen.append(state.state)

    hass.bus.async_listen(EVENT_STATE_CHANGED, changed)
    return seen


# ---- both ---------------------------------------------------------------------------


async def test_off_until_allowed(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    await _set_up(hass, config_entry, controls=[str(c) for c in DEFAULT_CONTROLS])

    entities = er.async_entries_for_config_entry(
        er.async_get(hass), config_entry.entry_id
    )
    assert not {e.domain for e in entities} & {"lock", "alarm_control_panel"}
    assert not [e for e in entities if e.unique_id.endswith("_door_open")]
    assert _state(hass, _id(hass, "sensor", f"{PREFIX}1-007-57_lock")) == "locked"


# ---- alarm --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("service", "mode", "state"),
    [
        ("alarm_arm_away", 1, "armed_away"),
        ("alarm_arm_home", 3, "armed_home"),
        ("alarm_arm_night", 2, "armed_night"),
        ("alarm_arm_custom_bypass", 4, "armed_custom_bypass"),
    ],
)
@pytest.mark.parametrize("area", [1, 2])
async def test_arm_and_disarm(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    panel: FakePanel,
    area: int,
    service: str,
    mode: int,
    state: str,
) -> None:
    await _set_up(hass, config_entry)
    entity_id = _area(hass, area)
    assert _state(hass, entity_id) == "disarmed"

    await _call(hass, entity_id, service)
    assert _state(hass, entity_id) == state
    assert _state(hass, _area(hass, 3 - area)) == "disarmed"
    await _call(hass, entity_id, "alarm_disarm")
    assert _state(hass, entity_id) == "disarmed"

    assert _sent(panel, ARM) == [
        {"area": str(area), "mode": str(mode)},
        {"area": str(area), "mode": "0"},
    ]


async def test_alarm_state_is_never_shown_in_advance(
    hass: HomeAssistant, config_entry: MockConfigEntry, panel: FakePanel
) -> None:
    """And the service ends only once the panel has reported the new mode."""
    panel.modes[1] = 1
    await _set_up(hass, config_entry)
    panel.delays[ARM] = 0.1
    panel.state_delay = 0.15
    seen = _record(hass, _area(hass))
    call = hass.async_create_task(_call(hass, _area(hass), "alarm_disarm"))
    while panel.modes[1]:
        assert _state(hass, _area(hass)) == "armed_away"
        assert not call.done()
        await asyncio.sleep(0.01)
    await call

    assert seen == ["disarmed"]


async def test_expected_values_never_reach_the_alarm(
    hass: HomeAssistant, config_entry: MockConfigEntry, panel: FakePanel
) -> None:
    """Even if a command had some by mistake."""
    panel.modes[1] = 1
    coordinator = await _set_up(hass, config_entry)
    coordinator.expectations.expect(object(), "panel", [Expected("mode1", 0)])
    coordinator.async_show_expectations()

    assert _state(hass, _area(hass)) == "armed_away"


@pytest.mark.parametrize("fault", ["ignored", "refused", "lost", "offline"])
async def test_failed_disarming_is_an_error_and_stays_armed(
    hass: HomeAssistant, config_entry: MockConfigEntry, panel: FakePanel, fault: str
) -> None:
    """A script that disarms and then opens the door must stop here."""
    panel.modes[1] = 1
    await _set_up(hass, config_entry)
    seen = _record(hass, _area(hass))
    match fault:
        case "ignored":
            panel.arming_ignored = True
        case "refused":
            panel.read_only = True
        case "lost":
            panel.drops[ARM] = 2
        case "offline":
            panel.drops["/action/panelCondGet"] = 1000

    with pytest.raises(HomeAssistantError) as error:
        await _call(hass, _area(hass), "alarm_disarm")

    assert (
        error.value.translation_key
        == {
            "ignored": "alarm_not_confirmed",
            "refused": "command_refused",
            "lost": "command_failed",
            "offline": "alarm_not_confirmed",
        }[fault]
    )
    assert "disarmed" not in seen


async def test_failed_read_does_not_confirm(
    hass: HomeAssistant, config_entry: MockConfigEntry, panel: FakePanel
) -> None:
    """The last known mode equals the wanted one, but it is old."""
    await _set_up(hass, config_entry)
    panel.drops["/action/panelCondGet"] = 1000

    with pytest.raises(HomeAssistantError):
        await _call(hass, _area(hass), "alarm_disarm")


async def test_overtaken_disarming_is_an_error(
    hass: HomeAssistant, config_entry: MockConfigEntry, panel: FakePanel
) -> None:
    """Every command is sent, in order; only the last one is in effect."""
    panel.modes[1] = 2
    await _set_up(hass, config_entry)
    panel.delays[ARM] = 0.1
    disarm = hass.async_create_task(_call(hass, _area(hass), "alarm_disarm"))
    await asyncio.sleep(0.02)
    arm = hass.async_create_task(_call(hass, _area(hass), "alarm_arm_away"))
    other = hass.async_create_task(_call(hass, _area(hass, 2), "alarm_arm_away"))
    await asyncio.gather(disarm, arm, other, return_exceptions=True)

    assert [(f["area"], f["mode"]) for f in _sent(panel, ARM)] == [
        ("1", "0"),
        ("1", "1"),
        ("2", "1"),
    ]
    assert arm.exception() is None
    assert other.exception() is None
    assert _state(hass, _area(hass)) == "armed_away"


async def test_triggered(
    hass: HomeAssistant, config_entry: MockConfigEntry, panel: FakePanel
) -> None:
    coordinator = await _set_up(hass, config_entry)
    panel.modes = {1: 1, 2: 1}
    panel.alarm_ex = 2
    await coordinator.async_refresh()

    assert _state(hass, _area(hass, 1)) == "armed_away"
    assert _state(hass, _area(hass, 2)) == "triggered"


async def test_code(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    panel: FakePanel,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level("DEBUG")
    await _set_up(hass, config_entry, CODE)
    state = hass.states.get(_area(hass))
    assert state
    assert state.attributes["code_format"] == "number"
    assert state.attributes["code_arm_required"] is True

    for service in ("alarm_arm_away", "alarm_disarm"):
        for wrong in ({}, {"code": "482914"}, {"code": "0"}):
            with pytest.raises(ServiceValidationError):
                await _call(hass, _area(hass), service, **wrong)
    assert not _sent(panel, ARM)
    await _call(hass, _area(hass), "alarm_arm_away", code=CODE)
    await _call(hass, _area(hass), "alarm_disarm", code=CODE)

    assert [f["mode"] for f in _sent(panel, ARM)] == ["1", "0"]
    ours = [r.getMessage() for r in caplog.records if DOMAIN in r.name]
    assert not [line for line in ours if CODE in line or "482914" in line]
    stored = config_entry.data["alarm_code"]
    assert CODE not in json.dumps(stored)
    report = json.dumps(await async_get_config_entry_diagnostics(hass, config_entry))
    assert stored["hash"] not in report
    assert stored["salt"] not in report


async def test_no_code_set(hass: HomeAssistant, config_entry: MockConfigEntry) -> None:
    await _set_up(hass, config_entry)
    state = hass.states.get(_area(hass))
    assert state
    assert state.attributes["code_format"] is None
    assert state.attributes["code_arm_required"] is False


async def test_text_code(hass: HomeAssistant, config_entry: MockConfigEntry) -> None:
    await _set_up(hass, config_entry, "Größe 7")
    state = hass.states.get(_area(hass))
    assert state
    assert state.attributes["code_format"] == "text"
    await _call(hass, _area(hass), "alarm_arm_away", code="Größe 7")


async def test_five_wrong_codes_block_both_areas(
    hass: HomeAssistant, config_entry: MockConfigEntry, panel: FakePanel
) -> None:
    coordinator = await _set_up(hass, config_entry, CODE)
    now = 1000.0
    coordinator.code_guard._clock = lambda: now

    async def attempt(area: int, code: str | None) -> str | None:
        data = {} if code is None else {"code": code}
        try:
            await _call(hass, _area(hass, area), "alarm_disarm", **data)
        except ServiceValidationError as err:
            return err.translation_key
        return None

    for _ in range(4):
        assert await attempt(1, "1") == "alarm_code_wrong"
    assert await attempt(1, CODE) is None  # starts counting anew
    for _ in range(6):
        assert await attempt(1, None) == "alarm_code_needed"  # does not count
    # All at once, they must not slip through.
    tries = await asyncio.gather(*(attempt(1 + n % 2, "1") for n in range(8)))
    assert tries.count("alarm_code_wrong") == 5
    assert tries.count("alarm_blocked") == 3
    assert await attempt(2, CODE) == "alarm_blocked"
    now += alarm_code.BLOCKED_FOR - 1
    assert await attempt(1, CODE) == "alarm_blocked"
    now += 1
    assert await attempt(1, CODE) is None
    assert len(_sent(panel, ARM)) == 2


# ---- lock ---------------------------------------------------------------------------


async def test_lock_shows_what_it_does(
    hass: HomeAssistant, config_entry: MockConfigEntry, panel: FakePanel
) -> None:
    """The panel still reports the old state for a while after the lock has moved."""
    coordinator = await _set_up(hass, config_entry)
    lock = _lock(hass)
    assert _state(hass, lock) == "locked"
    panel.delays[MOVE] = 0.1
    panel.state_delay = 0.2
    seen = _record(hass, lock)

    async def poll() -> None:
        while True:
            await coordinator.async_refresh()
            await asyncio.sleep(0.01)

    polls = hass.async_create_background_task(poll(), "poll")
    await _call(hass, lock, "unlock")
    await asyncio.sleep(0.4)
    await _call(hass, lock, "lock")
    await asyncio.sleep(0.4)
    polls.cancel()

    assert seen == ["unlocking", "unlocked", "locking", "locked"]
    assert _sent(panel, MOVE) == [
        {"id": NUKI_ID, "action": "1"},
        {"id": NUKI_ID, "action": "2"},
    ]


async def test_lock_used_by_hand_shows_once_confirmed(
    hass: HomeAssistant, config_entry: MockConfigEntry, panel: FakePanel
) -> None:
    coordinator = await _set_up(hass, config_entry)
    await _call(hass, _lock(hass), "unlock")
    await coordinator.async_refresh()
    row = panel.device(NUKI_ID)
    assert row
    row["nuki"] = 1
    await coordinator.async_refresh()

    assert _state(hass, _lock(hass)) == "locked"


@pytest.mark.parametrize("by", ["service", "button"])
async def test_open(
    hass: HomeAssistant, config_entry: MockConfigEntry, panel: FakePanel, by: str
) -> None:
    """The panel reports "locked" for a while although the door can be opened."""
    coordinator = await _set_up(hass, config_entry)
    panel.state_delay = 0.2
    seen = _record(hass, _lock(hass))
    if by == "service":
        await _call(hass, _lock(hass), "open")
    else:
        button = _id(hass, "button", f"{PREFIX}1-007-57_door_open")
        await _call(hass, button, "press")
    await coordinator.async_refresh()
    await asyncio.sleep(0.25)
    await coordinator.async_refresh()

    assert _sent(panel, MOVE) == [{"id": NUKI_ID, "action": "3"}]
    assert seen == ["unlocking", "unlocked"]

    # Confirmed, so what the panel reports counts again, such as locking by itself.
    row = panel.device(NUKI_ID)
    assert row
    row["nuki"] = 1
    await coordinator.async_refresh()
    assert _state(hass, _lock(hass)) == "locked"


async def test_lock_is_tried_again(
    hass: HomeAssistant, config_entry: MockConfigEntry, panel: FakePanel
) -> None:
    await _set_up(hass, config_entry)
    panel.nuki_failures = 3
    await _call(hass, _lock(hass), "unlock")

    assert len(_sent(panel, MOVE)) == 4
    assert _state(hass, _lock(hass)) == "unlocked"


async def test_lock_that_does_not_move(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    panel: FakePanel,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _set_up(hass, config_entry)
    panel.nuki_failures = 1000
    seen = _record(hass, _lock(hass))
    with pytest.raises(HomeAssistantError):
        await _call(hass, _lock(hass), "unlock")
    assert len(_sent(panel, MOVE)) == control.LOCK_TRIES
    assert seen == ["unlocking", "locked"]

    monkeypatch.setattr(control, "LOCK_RETRY_FOR", 0.0)
    with pytest.raises(HomeAssistantError):
        await _call(hass, _lock(hass), "unlock")
    assert len(_sent(panel, MOVE)) == control.LOCK_TRIES + 1


async def test_lock_commands_wait_for_each_other(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    panel: FakePanel,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Longer than others, but not for ever: a door must not open much later."""
    await _set_up(hass, config_entry)
    lock = _lock(hass)
    monkeypatch.setattr(control, "COMMAND_MAX_WAIT", 0.05)
    panel.delays[MOVE] = 0.15
    unlock = hass.async_create_task(_call(hass, lock, "unlock"))
    await asyncio.sleep(0.02)
    await _call(hass, lock, "lock")
    await unlock
    assert [f["action"] for f in _sent(panel, MOVE)] == ["1", "2"]
    assert _state(hass, lock) == "locked"

    monkeypatch.setattr(control, "LOCK_MAX_WAIT", 0.05)
    first = hass.async_create_task(_call(hass, lock, "lock"))
    await asyncio.sleep(0.02)
    with pytest.raises(HomeAssistantError):
        await _call(hass, lock, "unlock")
    await first
    assert [f["action"] for f in _sent(panel, MOVE)] == ["1", "2", "2"]


async def test_linked_door_contact(
    hass: HomeAssistant, config_entry: MockConfigEntry, panel: FakePanel
) -> None:
    coordinator = await _set_up(
        hass, config_entry, door_contacts={"1-007-57": "1-001-04"}
    )
    contact = panel.device(CONTACT_ID)
    nuki = panel.device(NUKI_ID)
    assert contact
    assert nuki
    contact["status_ex"] = 1
    contact["status"] = "{WEB_MSG_DC_OPEN}"
    await coordinator.async_refresh()
    assert _state(hass, _lock(hass)) == "locked"
    await _call(hass, _lock(hass), "unlock")
    await coordinator.async_refresh()
    assert _state(hass, _lock(hass)) == "open"
    contact["status_ex"] = 0
    contact["status"] = "{WEB_MSG_DC_CLOSE}"
    await coordinator.async_refresh()
    assert _state(hass, _lock(hass)) == "unlocked"


# ---- options ------------------------------------------------------------------------


async def test_options_of_alarm_and_lock(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    """The code never gets into the options, and setting only it takes effect."""
    await _set_up(hass, config_entry, controls=["light"])
    options = hass.config_entries.options

    async def walk(code: dict[str, Any], contact: dict[str, Any]) -> None:
        flow = await options.async_init(config_entry.entry_id)
        flow = await options.async_configure(
            flow["flow_id"], {"scan_interval": 60, "controls": ["alarm", "lock"]}
        )
        assert flow["step_id"] == "alarm_code"
        flow = await options.async_configure(flow["flow_id"], code)
        assert flow["step_id"] == "door_contacts"
        assert flow["data_schema"]
        assert list(flow["data_schema"].schema) == ["Test Lock (1-007-57)"]
        await options.async_configure(flow["flow_id"], contact)
        await hass.async_block_till_done()
        assert config_entry.state is ConfigEntryState.LOADED

    link = {"Test Lock (1-007-57)": "1-001-04"}
    await walk({"new_code": CODE}, link)
    expected = {
        "scan_interval": 60,
        "controls": ["alarm", "lock"],
        "door_contacts": {"1-007-57": "1-001-04"},
    }
    assert config_entry.options == expected
    with pytest.raises(ServiceValidationError):
        await _call(hass, _area(hass), "alarm_arm_away", code="1")
    await _call(hass, _area(hass), "alarm_arm_away", code=CODE)

    await walk({}, link)  # nothing new
    await _call(hass, _area(hass), "alarm_disarm", code=CODE)
    await walk({"new_code": "135790"}, link)
    assert config_entry.options == expected
    with pytest.raises(ServiceValidationError):
        await _call(hass, _area(hass), "alarm_arm_away", code=CODE)
    await _call(hass, _area(hass), "alarm_arm_away", code="135790")
    await walk({"remove_code": True}, {})
    assert "alarm_code" not in config_entry.data
    assert config_entry.data["password"]
    assert config_entry.options["door_contacts"] == {}
    await _call(hass, _area(hass), "alarm_disarm")


async def test_new_code_and_removing_it_contradict(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    await _set_up(hass, config_entry, CODE)
    options = hass.config_entries.options
    flow = await options.async_init(config_entry.entry_id)
    flow = await options.async_configure(
        flow["flow_id"], {"scan_interval": 60, "controls": ["alarm"]}
    )
    flow = await options.async_configure(
        flow["flow_id"], {"new_code": "1", "remove_code": True}
    )
    assert flow["errors"] == {"base": "code_or_remove"}
