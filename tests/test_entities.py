"""Tests of the entities in a running Home Assistant."""

import json

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lupusec2ha import async_remove_config_entry_device
from custom_components.lupusec2ha.const import DOMAIN
from custom_components.lupusec2ha.coordinator import LupusecCoordinator
from custom_components.lupusec2ha.diagnostics import async_get_config_entry_diagnostics

from .fake_panel import (
    CONTACT_ID,
    ROOM_SENSOR_ID,
    SHUTTER_ID,
    FakePanel,
    Outage,
    default_sensors,
)

CONTACT = "lupusec2ha_lupusec_1-001-04"
ROOM = "lupusec2ha_lupusec_1-002-54"
SHUTTER = "lupusec2ha_lupusec_1-005-76"
PANEL = "lupusec2ha_lupusec_panel"

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


async def _set_up(hass: HomeAssistant, entry: MockConfigEntry) -> LupusecCoordinator:
    """Set up; the interval is long, so that only the tests poll."""
    entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(entry, options={"scan_interval": 60})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator: LupusecCoordinator = entry.runtime_data
    return coordinator


async def _poll(hass: HomeAssistant, coordinator: LupusecCoordinator) -> None:
    await coordinator.async_refresh()
    await hass.async_block_till_done()


def _entity_id(hass: HomeAssistant, platform: str, unique_id: str) -> str | None:
    return er.async_get(hass).async_get_entity_id(platform, DOMAIN, unique_id)


def _state(hass: HomeAssistant, platform: str, unique_id: str) -> str | None:
    entity_id = _entity_id(hass, platform, unique_id)
    state = hass.states.get(entity_id) if entity_id else None
    return state.state if state else None


async def test_states_follow_the_panel(
    hass: HomeAssistant, config_entry: MockConfigEntry, panel: FakePanel
) -> None:
    coordinator = await _set_up(hass, config_entry)
    assert _state(hass, "binary_sensor", f"{CONTACT}_contact") == STATE_OFF
    assert _state(hass, "sensor", f"{ROOM}_temperature") == "19.5"
    assert _state(hass, "sensor", f"{PANEL}_mode1") == "disarmed"

    contact = panel.device(CONTACT_ID)
    assert contact is not None
    contact.update(status="{WEB_MSG_DC_OPEN}", status_ex="1")
    panel.modes[1] = 1
    await _poll(hass, coordinator)

    assert _state(hass, "binary_sensor", f"{CONTACT}_contact") == STATE_ON
    assert _state(hass, "sensor", f"{PANEL}_mode1") == "armed"


async def test_names_attributes_and_defaults(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    await _set_up(hass, config_entry)
    entity_id = _entity_id(hass, "sensor", f"{ROOM}_temperature")
    assert entity_id == "sensor.test_room_sensor_temperature"
    state = hass.states.get(entity_id)
    assert state is not None
    assert state.name == "Test Room Sensor Temperature"
    assert state.attributes["unit_of_measurement"] == "°C"

    signal = _entity_id(hass, "sensor", f"{ROOM}_signal")
    assert signal is not None
    registered = er.async_get(hass).async_get(signal)
    assert registered is not None
    assert registered.disabled_by is er.RegistryEntryDisabler.INTEGRATION


async def test_devices(
    hass: HomeAssistant, config_entry: MockConfigEntry, panel: FakePanel
) -> None:
    await _set_up(hass, config_entry)
    registry = dr.async_get(hass)
    devices = {
        name: device
        for device in dr.async_entries_for_config_entry(registry, config_entry.entry_id)
        for _, name in device.identifiers
    }

    assert len(devices) == 10
    appliance = devices["lupusec2ha_lupusec_1-008-52-a1"]
    assert appliance.name == "Test Remote Test Appliance"
    remote = devices["lupusec2ha_lupusec_1-008-52"]
    assert appliance.via_device_id == remote.id
    assert remote.via_device_id == devices[PANEL].id
    contact = devices[CONTACT]
    assert contact.name == "Test Contact"
    assert contact.model == "Door/window contact"
    assert contact.serial_number == "1-001-04"
    assert contact.hw_version == CONTACT_ID
    assert contact.via_device_id == devices[PANEL].id
    assert contact.configuration_url == panel.url
    assert devices[PANEL].via_device_id is None


async def test_unavailable_without_panel(
    hass: HomeAssistant, config_entry: MockConfigEntry, panel: FakePanel
) -> None:
    coordinator = await _set_up(hass, config_entry)
    panel.outage = Outage.ERROR
    for expected in (STATE_OFF, STATE_OFF, STATE_UNAVAILABLE):
        await _poll(hass, coordinator)
        assert _state(hass, "binary_sensor", f"{CONTACT}_contact") == expected

    panel.outage = None
    await _poll(hass, coordinator)
    assert _state(hass, "binary_sensor", f"{CONTACT}_contact") == STATE_OFF


async def test_missing_device_becomes_unavailable_and_returns(
    hass: HomeAssistant, config_entry: MockConfigEntry, panel: FakePanel
) -> None:
    """A short gap goes unnoticed; nothing is ever deleted by itself."""
    coordinator = await _set_up(hass, config_entry)
    all_rows = panel.sensors
    panel.sensors = [row for row in all_rows if row["id"] != CONTACT_ID]
    for expected in (STATE_OFF, STATE_OFF, STATE_UNAVAILABLE, STATE_UNAVAILABLE):
        await _poll(hass, coordinator)
        assert _state(hass, "binary_sensor", f"{CONTACT}_contact") == expected
    assert _state(hass, "sensor", f"{ROOM}_temperature") == "19.5"

    panel.sensors = all_rows
    await _poll(hass, coordinator)
    assert _state(hass, "binary_sensor", f"{CONTACT}_contact") == STATE_OFF

    # The count starts again.
    panel.sensors = [row for row in all_rows if row["id"] != CONTACT_ID]
    await _poll(hass, coordinator)
    assert _state(hass, "binary_sensor", f"{CONTACT}_contact") == STATE_OFF


async def test_new_device_and_new_value(
    hass: HomeAssistant, config_entry: MockConfigEntry, panel: FakePanel
) -> None:
    panel.sensors = [row for row in panel.sensors if row["id"] != ROOM_SENSOR_ID]
    coordinator = await _set_up(hass, config_entry)
    assert _state(hass, "sensor", f"{ROOM}_temperature") is None
    assert _state(hass, "sensor", f"{SHUTTER}_level") is None

    panel.sensors.append(
        next(row for row in default_sensors() if row["id"] == ROOM_SENSOR_ID)
    )
    shutter = panel.device(SHUTTER_ID)
    assert shutter is not None
    shutter["level"] = 40
    await _poll(hass, coordinator)

    assert _state(hass, "sensor", f"{ROOM}_temperature") == "19.5"
    assert _state(hass, "sensor", f"{SHUTTER}_level") == "40"


async def test_known_entity_without_value_is_unknown_after_a_restart(
    hass: HomeAssistant, config_entry: MockConfigEntry, panel: FakePanel
) -> None:
    shutter = panel.device(SHUTTER_ID)
    assert shutter is not None
    shutter["level"] = 40
    await _set_up(hass, config_entry)
    assert _state(hass, "sensor", f"{SHUTTER}_level") == "40"

    shutter["level"] = -1
    assert await hass.config_entries.async_reload(config_entry.entry_id)
    await hass.async_block_till_done()

    assert _state(hass, "sensor", f"{SHUTTER}_level") == STATE_UNKNOWN


async def test_unload_and_reload(
    hass: HomeAssistant, config_entry: MockConfigEntry
) -> None:
    await _set_up(hass, config_entry)
    before = set(er.async_get(hass).entities)

    assert await hass.config_entries.async_unload(config_entry.entry_id)
    assert config_entry.state is ConfigEntryState.NOT_LOADED
    assert _state(hass, "binary_sensor", f"{CONTACT}_contact") == STATE_UNAVAILABLE

    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    assert _state(hass, "binary_sensor", f"{CONTACT}_contact") == STATE_OFF
    assert set(er.async_get(hass).entities) == before


async def test_only_missing_devices_can_be_deleted(
    hass: HomeAssistant, config_entry: MockConfigEntry, panel: FakePanel
) -> None:
    coordinator = await _set_up(hass, config_entry)
    registry = dr.async_get(hass)
    entries = dr.async_entries_for_config_entry(registry, config_entry.entry_id)
    [device] = [d for d in entries if (DOMAIN, CONTACT) in d.identifiers]
    [hub] = [d for d in entries if (DOMAIN, PANEL) in d.identifiers]
    assert not await async_remove_config_entry_device(hass, config_entry, device)
    assert not await async_remove_config_entry_device(hass, config_entry, hub)

    all_rows = panel.sensors
    panel.sensors = [row for row in all_rows if row["id"] != CONTACT_ID]
    for _ in range(3):
        await _poll(hass, coordinator)
    assert await async_remove_config_entry_device(hass, config_entry, device)
    registry.async_remove_device(device.id)
    await hass.async_block_till_done()
    assert _entity_id(hass, "binary_sensor", f"{CONTACT}_contact") is None

    # Paired again later.
    panel.sensors = all_rows
    await _poll(hass, coordinator)
    assert _state(hass, "binary_sensor", f"{CONTACT}_contact") == STATE_OFF


async def test_diagnostics_hold_nothing_private(
    hass: HomeAssistant, config_entry: MockConfigEntry, panel: FakePanel
) -> None:
    await _set_up(hass, config_entry)

    text = json.dumps(await async_get_config_entry_diagnostics(hass, config_entry))

    assert '"1-001-04"' in text
    assert "19.5" in text
    for private in (
        panel.username,
        panel.password,
        "127.0.0.1",
        "Test ",
        "Power",
        CONTACT_ID,
        "invented",
    ):
        assert private not in text.replace("Power switch meter", "")
