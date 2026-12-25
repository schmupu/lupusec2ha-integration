"""Tests of set-up and polling with the fake panel."""

import asyncio
from collections.abc import Iterator
import logging
from unittest.mock import Mock, patch

from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lupusec2ha import coordinator as module
from custom_components.lupusec2ha.coordinator import LupusecCoordinator

from .fake_panel import THERMOSTAT_ID, FakePanel, Outage

PANEL = "/action/panelCondGet"
FORM = "/action/deviceEditThermoGet"

pytestmark = pytest.mark.usefixtures("enable_custom_integrations", "_no_pause")


@pytest.fixture
def _no_pause() -> Iterator[None]:
    with patch.object(module, "AUTH_RETRY_PAUSE", 0):
        yield


async def _set_up(hass: HomeAssistant, entry: MockConfigEntry) -> LupusecCoordinator:
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    coordinator: LupusecCoordinator = entry.runtime_data
    await _slow_read(coordinator)
    return coordinator


async def _slow_read(coordinator: LupusecCoordinator) -> None:
    assert coordinator._slow_task is not None
    await coordinator._slow_task


async def test_setup_and_unload(
    hass: HomeAssistant, config_entry: MockConfigEntry, panel: FakePanel
) -> None:
    coordinator = await _set_up(hass, config_entry)

    assert config_entry.state is ConfigEntryState.LOADED
    assert coordinator.data.panel.modes == {1: 0, 2: 0}
    assert "1-001-04" in coordinator.data.devices

    assert await hass.config_entries.async_unload(config_entry.entry_id)
    panel.requests.clear()
    await coordinator.async_refresh()
    assert panel.requests == []


async def test_polls_by_itself_while_somebody_listens(
    hass: HomeAssistant, config_entry: MockConfigEntry, panel: FakePanel
) -> None:
    coordinator = await _set_up(hass, config_entry)
    await coordinator.async_refresh()  # now with the slowly read values
    changed = asyncio.Event()
    remove = coordinator.async_add_listener(changed.set)
    panel.modes[1] = 1

    async with asyncio.timeout(4):
        await changed.wait()
    remove()

    assert coordinator.data.panel.modes[1] == 1


async def test_listeners_hear_changes_only(
    hass: HomeAssistant, config_entry: MockConfigEntry, panel: FakePanel
) -> None:
    coordinator = await _set_up(hass, config_entry)
    await coordinator.async_refresh()  # now with the slowly read values
    listener = Mock()
    remove = coordinator.async_add_listener(listener)

    await coordinator.async_refresh()
    listener.assert_not_called()

    panel.modes[1] = 2
    await coordinator.async_refresh()
    listener.assert_called_once()
    remove()


async def test_refresh_during_a_read_reads_again(
    hass: HomeAssistant, config_entry: MockConfigEntry, panel: FakePanel
) -> None:
    """A read that began before a command may still hold the old state."""
    coordinator = await _set_up(hass, config_entry)
    panel.delays["/action/deviceListGet"] = 0.1
    running = hass.async_create_task(coordinator.async_refresh())
    await asyncio.sleep(0.05)
    panel.modes[1] = 1
    assert not running.done()

    await coordinator.async_refresh()

    assert coordinator.data.panel.modes[1] == 1


async def test_slow_values_arrive_and_are_not_read_every_time(
    hass: HomeAssistant, config_entry: MockConfigEntry, panel: FakePanel
) -> None:
    coordinator = await _set_up(hass, config_entry)
    await coordinator.async_refresh()
    await coordinator.async_refresh()

    assert coordinator.data.devices["1-006-79"].values["thermo_offset"] == -1
    assert coordinator.data.devices["1-007-57"].values["reachable"] is True
    assert panel.paths().count(FORM) == 1

    # A minute later; a failed read keeps the last value.
    panel.thermo_offsets[THERMOSTAT_ID] = 15
    coordinator._slow_due = 0
    await coordinator.async_refresh()
    await _slow_read(coordinator)
    await coordinator.async_refresh()
    assert coordinator.data.devices["1-006-79"].values["thermo_offset"] == 1.5

    panel.thermo_offsets.clear()
    coordinator._slow_due = 0
    await coordinator.async_refresh()
    await _slow_read(coordinator)
    await coordinator.async_refresh()
    assert coordinator.data.devices["1-006-79"].values["thermo_offset"] == 1.5


async def test_unavailable_after_three_failures_and_back(
    hass: HomeAssistant, config_entry: MockConfigEntry, panel: FakePanel
) -> None:
    coordinator = await _set_up(hass, config_entry)
    data = coordinator.data
    panel.outage = Outage.DROP

    success, pauses = [], []
    for _ in range(6):
        await coordinator.async_refresh()
        success.append(coordinator.last_update_success)
        pauses.append(getattr(coordinator.last_exception, "retry_after", None))
    assert success == [True, True, False, False, False, False]
    assert pauses == [None, None, 8, 16, 30, 30]
    assert coordinator.data == data

    panel.outage = None
    await coordinator.async_refresh()
    assert coordinator.last_update_success

    # The count starts again.
    panel.outage = Outage.DROP
    await coordinator.async_refresh()
    assert coordinator.last_update_success


async def test_setup_is_retried_without_panel(
    hass: HomeAssistant, config_entry: MockConfigEntry, panel: FakePanel
) -> None:
    panel.outage = Outage.ERROR
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)

    assert config_entry.state is ConfigEntryState.SETUP_RETRY
    assert panel.paths().count("/action/tokenGet") == 1


async def test_setup_with_a_wrong_password_asks_for_it(
    hass: HomeAssistant, config_entry: MockConfigEntry, panel: FakePanel
) -> None:
    panel.password = "changed-password"
    config_entry.add_to_hass(hass)

    await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()

    assert config_entry.state is ConfigEntryState.SETUP_ERROR
    assert _reauth_flows(hass, config_entry) == 1


async def test_setup_survives_a_login_refused_by_mistake(
    hass: HomeAssistant, config_entry: MockConfigEntry, panel: FakePanel
) -> None:
    panel.token_unauthorized = 3

    await _set_up(hass, config_entry)

    assert _reauth_flows(hass, config_entry) == 0


async def test_refused_login_while_running(
    hass: HomeAssistant, config_entry: MockConfigEntry, panel: FakePanel
) -> None:
    """Ask for the login, but go on polling and withdraw the question."""
    coordinator = await _set_up(hass, config_entry)
    password, panel.password = panel.password, "changed-password"
    for expected in (0, 0, 1, 1):
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert _reauth_flows(hass, config_entry) == expected
    assert not coordinator.last_update_success

    panel.password = password
    await coordinator.async_refresh()

    assert coordinator.last_update_success
    assert _reauth_flows(hass, config_entry) == 0


async def test_log_holds_no_secrets(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    panel: FakePanel,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    coordinator = await _set_up(hass, config_entry)
    for outage in (*Outage, None):
        panel.outage = outage
        panel.unauthorized = 0 if outage else 6
        for _ in range(3):
            await coordinator.async_refresh()

    assert "Failure 1" in caplog.text
    # The second is the start of the Basic Auth header.
    for secret in (panel.password, "dGVzdC11c2Vy", "fake-token", "invented"):
        assert secret not in caplog.text


def _reauth_flows(hass: HomeAssistant, entry: MockConfigEntry) -> int:
    return len(list(entry.async_get_active_flows(hass, {SOURCE_REAUTH})))
