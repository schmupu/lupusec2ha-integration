"""Can the add-on's MQTT entities move to lupusec2ha without losing anything?

The steps a to e are those of docs/PLAN.md, section 4.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any
from unittest.mock import MagicMock

from homeassistant.config_entries import ConfigEntry, ConfigFlow
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
    label_registry as lr,
)
from homeassistant.setup import async_setup_component
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_mock_service,
    mock_config_flow,
)

from custom_components.lupusec2ha.const import DOMAIN

from . import fake_integration, migration
from .fake_addon import DISCOVERY, PANEL_NODE, Broker

PREFIX = migration.ADDON_PREFIX


def _unique_id(node_suffix: str, key: str) -> str:
    return f"{PREFIX}lupusec_{node_suffix}_{key}"


ALARM = _unique_id("panel", "arm1")
LOCK = _unique_id("1-007-57", "door_lock")
CONTACT = _unique_id("1-001-04", "contact")
USER_DISABLED = _unique_id("1-003-48", "energy")
INTEGRATION_DISABLED = _unique_id("panel", "signal")
CONTACT_NODE = f"{PREFIX}lupusec_1-001-04"

COMPONENTS = {
    component["unique_id"]: component["platform"]
    for device in DISCOVERY["devices"]
    for component in device["config"]["components"].values()
}
NODES = {
    device["config"]["device"]["identifiers"][0] for device in DISCOVERY["devices"]
}


@pytest.fixture
def expected_lingering_timers() -> bool:
    """The mocked MQTT client leaves its housekeeping timer running."""
    return True


@pytest.fixture
def broker(hass: HomeAssistant, mqtt_mock: MagicMock) -> Broker:
    return Broker(hass, mqtt_mock)


@pytest.fixture
def mqtt_entry(hass: HomeAssistant, broker: Broker) -> ConfigEntry:
    return hass.config_entries.async_entries("mqtt")[0]


@pytest.fixture
def new_entry(
    hass: HomeAssistant, mqtt_entry: ConfigEntry
) -> Iterator[MockConfigEntry]:
    fake_integration.register(hass)
    # Setting up an entry needs a flow handler; its steps are never run.
    with mock_config_flow(DOMAIN, type("Flow", (ConfigFlow,), {})):
        entry = MockConfigEntry(domain=DOMAIN, title="lupusec2ha")
        entry.add_to_hass(hass)
        yield entry


def _entity_id(hass: HomeAssistant, platform: str, unique_id: str) -> str:
    entity_id = er.async_get(hass).async_get_entity_id(
        COMPONENTS[unique_id], platform, unique_id
    )
    assert entity_id, unique_id
    return entity_id


def _state(hass: HomeAssistant, entity_id: str) -> str:
    state = hass.states.get(entity_id)
    assert state is not None, entity_id
    return state.state


@dataclass(frozen=True)
class Snapshot:
    """Everything a user can see or has set, which a move must keep."""

    entities: dict[str, dict[str, Any]]
    devices: dict[str, dict[str, Any]]


def _snapshot(hass: HomeAssistant) -> Snapshot:
    """All add-on entities and devices, whatever platform they belong to."""
    entities = {
        e.unique_id: {
            "entity_id": e.entity_id,
            "registry_id": e.id,
            "device_id": e.device_id,
            "area_id": e.area_id,
            "labels": set(e.labels),
            "name": e.name,
            "icon": e.icon,
            "disabled_by": e.disabled_by,
            "entity_category": e.entity_category,
        }
        for e in er.async_get(hass).entities.values()
        if e.unique_id.startswith(PREFIX)
    }
    devices = {
        identifier: {
            "device_id": d.id,
            "area_id": d.area_id,
            "labels": set(d.labels),
            "name_by_user": d.name_by_user,
            "name": d.name,
            "via_device_id": d.via_device_id,
            "disabled_by": d.disabled_by,
        }
        for d in dr.async_get(hass).devices
        for _, identifier in d.identifiers
        if identifier.startswith(PREFIX)
    }
    return Snapshot(entities, devices)


def _assert_no_duplicates(hass: HomeAssistant, platform: str, entry_id: str) -> None:
    entities = [
        e
        for e in er.async_get(hass).entities.values()
        if e.unique_id.startswith(PREFIX)
    ]
    assert sorted(e.unique_id for e in entities) == sorted(COMPONENTS)
    assert {(e.platform, e.config_entry_id) for e in entities} == {(platform, entry_id)}
    devices = [
        d
        for d in dr.async_get(hass).devices
        if any(i.startswith(PREFIX) for _, i in d.identifiers)
    ]
    assert sorted(i for d in devices for i in d.identifiers) == sorted(
        (platform, node) for node in NODES
    )
    assert {d.config_entry_id for d in devices} == {entry_id}


def _assert_all_loaded(hass: HomeAssistant, snapshot: Snapshot) -> None:
    """Every enabled entity is really there, not just restored or missing."""
    for unique_id, entry in snapshot.entities.items():
        state = hass.states.get(entry["entity_id"])
        if entry["disabled_by"]:
            assert state is None, unique_id
        else:
            assert state is not None, unique_id
            assert "restored" not in state.attributes, unique_id
            if COMPONENTS[unique_id] != "button":
                assert state.state not in ("unavailable", "unknown"), unique_id


async def _setup_addon(hass: HomeAssistant, broker: Broker) -> None:
    """Step a: discovery like the add-on's, plus what a user changes."""
    await broker.publish_addon()
    entities = er.async_get(hass)
    devices = dr.async_get(hass)
    area = ar.async_get(hass).async_create("Test Area")
    label = lr.async_get(hass).async_create("test_label")

    contact = _entity_id(hass, "mqtt", CONTACT)
    entities.async_update_entity(
        contact,
        new_entity_id="binary_sensor.renamed_by_user",
        area_id=area.id,
        labels={label.label_id},
        name="Own entity name",
        icon="mdi:test-tube",
    )
    device = devices.async_get_device_by_identifier(
        ("mqtt", CONTACT_NODE), hass.config_entries.async_entries("mqtt")[0].entry_id
    )
    assert device is not None
    devices.async_update_device(
        device.id,
        name_by_user="Own device name",
        area_id=area.id,
        labels={label.label_id},
    )
    entities.async_update_entity(
        _entity_id(hass, "mqtt", USER_DISABLED),
        disabled_by=er.RegistryEntryDisabler.USER,
    )
    await hass.async_block_till_done()


async def _migrate(
    hass: HomeAssistant,
    broker: Broker,
    mqtt_entry: ConfigEntry,
    new_entry: MockConfigEntry,
    *,
    mark_unavailable: bool = True,
) -> migration.Record:
    """Steps b to e."""
    await broker.start_discovery_migration()
    record = migration.async_to_integration(
        hass, mqtt_entry.entry_id, new_entry.entry_id
    )
    await hass.async_block_till_done()
    if mark_unavailable:
        migration.async_mark_unavailable(hass, record)
        await hass.async_block_till_done()
    assert await hass.config_entries.async_setup(new_entry.entry_id)
    await hass.async_block_till_done()
    _assert_all_loaded(hass, _snapshot(hass))
    await broker.clear_addon_topics()
    return record


async def _way_back(
    hass: HomeAssistant,
    broker: Broker,
    mqtt_entry: ConfigEntry,
    new_entry: MockConfigEntry,
    record: migration.Record,
) -> None:
    assert await hass.config_entries.async_unload(new_entry.entry_id)
    await hass.async_block_till_done()
    migration.async_to_mqtt(hass, record, mqtt_entry.entry_id)
    await hass.async_block_till_done()
    await broker.publish_addon()


async def test_a_addon_setup(hass: HomeAssistant, broker: Broker) -> None:
    await _setup_addon(hass, broker)

    before = _snapshot(hass)
    assert set(before.entities) == set(COMPONENTS)
    assert set(before.devices) == NODES
    assert set(COMPONENTS.values()) == set(fake_integration.PLATFORMS)
    panel_id = before.devices[PANEL_NODE]["device_id"]
    assert before.devices[CONTACT_NODE]["via_device_id"] == panel_id
    assert before.entities[USER_DISABLED]["disabled_by"] == "user"
    assert before.entities[INTEGRATION_DISABLED]["disabled_by"] == "integration"
    assert _state(hass, _entity_id(hass, "mqtt", ALARM)) == "disarmed"
    assert _state(hass, _entity_id(hass, "mqtt", LOCK)) == "locked"


async def test_b_migrate_discovery_unloads_and_keeps_registry(
    hass: HomeAssistant, broker: Broker, mqtt_entry: ConfigEntry
) -> None:
    await _setup_addon(hass, broker)
    before = _snapshot(hass)
    ids = [e["entity_id"] for e in before.entities.values()]
    # A loaded entity cannot change its platform.
    with pytest.raises(ValueError, match="haven't been loaded"):
        er.async_get(hass).async_update_entity_platform(
            _entity_id(hass, "mqtt", ALARM),
            DOMAIN,
            new_config_entry_id=mqtt_entry.entry_id,
        )
    published = dict(broker.retained)

    await broker.start_discovery_migration()

    assert _snapshot(hass) == before
    # The states are gone, not merely "unavailable".
    assert [hass.states.get(entity_id) for entity_id in ids] == [None] * len(ids)
    # Home Assistant itself published nothing: the topics hold what we sent.
    configs = {d["config_topic"] for d in DISCOVERY["devices"]}
    assert set(broker.retained) == set(published)
    assert all("migrate_discovery" in broker.retained[t] for t in configs)


async def test_passing_the_unchanged_unique_id_is_rejected(
    hass: HomeAssistant,
    broker: Broker,
    mqtt_entry: ConfigEntry,
    new_entry: MockConfigEntry,
) -> None:
    """docs/PLAN.md assumed new_unique_id=<same>; the argument must be left out."""
    await _setup_addon(hass, broker)
    await broker.start_discovery_migration()

    with pytest.raises(ValueError, match="already in use"):
        er.async_get(hass).async_update_entity_platform(
            _entity_id(hass, "mqtt", ALARM),
            DOMAIN,
            new_config_entry_id=new_entry.entry_id,
            new_unique_id=ALARM,
        )


async def test_moving_devices_first_deletes_entities(
    hass: HomeAssistant,
    broker: Broker,
    mqtt_entry: ConfigEntry,
    new_entry: MockConfigEntry,
) -> None:
    """Why the order of step c matters."""
    await _setup_addon(hass, broker)
    await broker.start_discovery_migration()
    record = migration.async_find(hass, mqtt_entry.entry_id, "mqtt")

    migration.async_move_devices(hass, record, "mqtt", DOMAIN, new_entry.entry_id)
    await hass.async_block_till_done()

    assert _snapshot(hass).entities == {}


async def test_migration_keeps_everything(
    hass: HomeAssistant,
    broker: Broker,
    mqtt_entry: ConfigEntry,
    new_entry: MockConfigEntry,
) -> None:
    """Steps a to e, then a reload of the new entry and a restart of MQTT."""
    await _setup_addon(hass, broker)
    before = _snapshot(hass)

    await broker.start_discovery_migration()
    record = migration.async_to_integration(
        hass, mqtt_entry.entry_id, new_entry.entry_id
    )
    await hass.async_block_till_done()
    # c: moved before anything of the new integration was loaded
    assert len(record.entity_ids) == len(COMPONENTS)
    assert len(record.device_ids) == len(NODES)
    assert _snapshot(hass) == before
    _assert_no_duplicates(hass, DOMAIN, new_entry.entry_id)

    # d
    migration.async_mark_unavailable(hass, record)
    for unique_id, entry in before.entities.items():
        state = hass.states.get(entry["entity_id"])
        if entry["disabled_by"]:
            assert state is None, unique_id
        else:
            assert state is not None, unique_id
            assert state.state == "unavailable"
            assert state.attributes["restored"] is True

    # e
    assert await hass.config_entries.async_setup(new_entry.entry_id)
    await hass.async_block_till_done()
    assert _snapshot(hass) == before
    _assert_no_duplicates(hass, DOMAIN, new_entry.entry_id)
    assert _state(hass, _entity_id(hass, DOMAIN, ALARM)) == "disarmed"
    assert _state(hass, _entity_id(hass, DOMAIN, LOCK)) == "locked"
    assert _state(hass, "binary_sensor.renamed_by_user") == "off"
    _assert_all_loaded(hass, before)

    await broker.clear_addon_topics()
    assert _snapshot(hass) == before
    _assert_no_duplicates(hass, DOMAIN, new_entry.entry_id)
    assert broker.retained == {}

    assert await hass.config_entries.async_reload(new_entry.entry_id)
    await hass.async_block_till_done()
    assert _snapshot(hass) == before
    _assert_no_duplicates(hass, DOMAIN, new_entry.entry_id)
    _assert_all_loaded(hass, before)

    assert await hass.config_entries.async_reload(mqtt_entry.entry_id)
    await hass.async_block_till_done()
    await broker.replay()
    assert _snapshot(hass) == before
    _assert_no_duplicates(hass, DOMAIN, new_entry.entry_id)


@pytest.mark.parametrize("retain", [True, False])
async def test_restart_before_the_topics_are_cleared(
    hass: HomeAssistant,
    broker: Broker,
    mqtt_entry: ConfigEntry,
    new_entry: MockConfigEntry,
    retain: bool,
) -> None:
    """An interrupted migration is only safe if the request was sent retained.

    Otherwise the broker still holds the add-on's discovery and MQTT creates a
    second set of entities after a restart.
    """
    await _setup_addon(hass, broker)
    await broker.start_discovery_migration(retain=retain)
    migration.async_to_integration(hass, mqtt_entry.entry_id, new_entry.entry_id)
    await hass.async_block_till_done()

    assert await hass.config_entries.async_reload(mqtt_entry.entry_id)
    await hass.async_block_till_done()
    await broker.replay()

    platforms = {
        e.platform
        for e in er.async_get(hass).entities.values()
        if e.unique_id.startswith(PREFIX)
    }
    assert platforms == ({DOMAIN} if retain else {DOMAIN, "mqtt"})


async def _setup_door_automation(
    hass: HomeAssistant, broker: Broker
) -> list[ServiceCall]:
    """The automation to fear: open the door when the alarm gets disarmed."""
    alarm = _entity_id(hass, "mqtt", ALARM)
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": {
                "alias": "test unlock on disarm",
                "triggers": {
                    "trigger": "state",
                    "entity_id": alarm,
                    "to": "disarmed",
                    "not_from": ["unavailable", "unknown"],
                },
                "actions": {
                    "action": "lock.unlock",
                    "target": {"entity_id": _entity_id(hass, "mqtt", LOCK)},
                },
            }
        },
    )
    await hass.async_block_till_done()
    calls = async_mock_service(hass, "lock", "unlock")

    # It works: disarming unlocks.
    await broker.publish_panel_state(arm1="armed_away")
    assert calls == []
    await broker.publish_panel_state(arm1="disarmed")
    assert len(calls) == 1
    calls.clear()
    return calls


@pytest.mark.parametrize(
    ("mark_unavailable", "unlocks"),
    [(False, 1), (True, 0)],
    ids=["without step d", "with step d"],
)
async def test_safety_door_automation(
    hass: HomeAssistant,
    broker: Broker,
    mqtt_entry: ConfigEntry,
    new_entry: MockConfigEntry,
    mark_unavailable: bool,
    unlocks: int,
) -> None:
    """The alarm was disarmed before and is disarmed after: nobody disarmed it."""
    await _setup_addon(hass, broker)
    calls = await _setup_door_automation(hass, broker)

    await _migrate(
        hass, broker, mqtt_entry, new_entry, mark_unavailable=mark_unavailable
    )

    assert _state(hass, _entity_id(hass, DOMAIN, ALARM)) == "disarmed"
    assert len(calls) == unlocks

    # The automation still works, so no call above means it was held back.
    calls.clear()
    alarm = _entity_id(hass, DOMAIN, ALARM)
    hass.states.async_set(alarm, "armed_away")
    hass.states.async_set(alarm, "disarmed")
    await hass.async_block_till_done()
    assert len(calls) == 1


async def test_way_back(
    hass: HomeAssistant,
    broker: Broker,
    mqtt_entry: ConfigEntry,
    new_entry: MockConfigEntry,
) -> None:
    await _setup_addon(hass, broker)
    before = _snapshot(hass)
    calls = await _setup_door_automation(hass, broker)
    record = await _migrate(hass, broker, mqtt_entry, new_entry)

    await _way_back(hass, broker, mqtt_entry, new_entry, record)

    assert _snapshot(hass) == before
    _assert_no_duplicates(hass, "mqtt", mqtt_entry.entry_id)
    assert _state(hass, _entity_id(hass, "mqtt", ALARM)) == "disarmed"
    assert _state(hass, "binary_sensor.renamed_by_user") == "off"
    assert calls == []
    _assert_all_loaded(hass, before)
    # The entities really are MQTT entities again.
    await broker.publish_panel_state(arm1="armed_away")
    assert _state(hass, _entity_id(hass, "mqtt", ALARM)) == "armed_away"
    await broker.publish_panel_state(arm1="disarmed")
    assert len(calls) == 1

    # Removing the unused entry takes nothing with it.
    await hass.config_entries.async_remove(new_entry.entry_id)
    await hass.async_block_till_done()
    assert _snapshot(hass) == before
