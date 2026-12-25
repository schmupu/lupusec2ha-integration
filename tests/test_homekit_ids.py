"""Apple Home must not notice the move: same numbers before and after.

The bridge is a stand-in, but it stores and looks up its numbers with the code of Home
Assistant's HomeKit integration.
"""

import asyncio
from collections.abc import Iterator
from copy import deepcopy
from typing import Any
from unittest.mock import MagicMock, patch

from homeassistant import config_entries
from homeassistant.components.homekit.aidmanager import AccessoryAidStorage
from homeassistant.config_entries import ConfigEntry, ConfigEntryState, ConfigFlow
from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    MockModule,
    mock_config_flow,
    mock_integration,
    mock_platform,
)

from custom_components.lupusec2ha import homekit_ids, migration
from custom_components.lupusec2ha.const import DOMAIN
from custom_components.lupusec2ha.errors import MigrationError

from .feasibility.fake_addon import Broker
from .test_migration import (
    ALARM,
    CONTACT,
    LOCK,
    RELAY,
    _dialog,
    _entity,
    _registry,
    _stop_addon,
    broker,
    entry,
    expected_lingering_timers,
)

__all__ = ["broker", "entry", "expected_lingering_timers"]

OFFERED = (ALARM, CONTACT, LOCK, RELAY)
OTHER = "light.of_another_integration"
# Newer releases of Home Assistant want nothing back from their own integrations.
DONE: Any = (
    None if hasattr(config_entries, "_async_process_entry_method_result") else True
)


class _Flow(ConfigFlow):
    """Has the version Home Assistant asks for."""


class Bridge:
    """Numbers its accessories when it starts, like the real one."""

    def __init__(self, hass: HomeAssistant, entity_ids: list[str]) -> None:
        """Set up the stand-in."""
        self.entity_ids = entity_ids
        self.numbers: dict[str, int] = {}
        self.types: dict[str, str | None] = {}
        self.log: list[str] = []
        self.saves_late = False
        self.storage: AccessoryAidStorage | None = None
        self.entry = MockConfigEntry(domain="homekit", title="Bridge")
        self.key = f"homekit.{self.entry.entry_id}.aids"
        self.entry.add_to_hass(hass)

    async def start(self, hass: HomeAssistant, _entry: ConfigEntry) -> Any:
        """Look up a number for each accessory."""
        self.log.append("start")
        self.storage = AccessoryAidStorage(hass, self.entry.entry_id)
        await self.storage.async_initialize()
        self.numbers = {
            entity_id: self.storage.get_or_allocate_aid_for_entity_id(entity_id)
            for entity_id in self.entity_ids
        }
        self.types = {
            entity_id: self.storage.get_accessory_type(entity_id)
            for entity_id in self.entity_ids
        }
        if not self.saves_late:
            await self.storage.async_save()
        return DONE

    async def stop(self, _hass: HomeAssistant, _entry: ConfigEntry) -> Any:
        """Leave a pending save behind, like the real one."""
        self.log.append("stop")
        return DONE


@pytest.fixture(autouse=True)
def no_waiting() -> Iterator[None]:
    """The stand-in saves at once, unless a test says otherwise."""
    with patch.object(homekit_ids, "FLUSH_TIME", 0):
        yield


@pytest.fixture
async def bridge(
    hass: HomeAssistant, entry: MockConfigEntry, hass_storage: dict[str, Any]
) -> Any:
    """A running bridge with entities of the add-on and one of somebody else."""
    ids = [_entity(hass, key, "mqtt").entity_id for key in OFFERED]
    fake = Bridge(hass, [*ids, OTHER])
    # Numbers of an old Home Assistant, not those it would hand out by itself.
    hass_storage[fake.key] = {
        "version": 1,
        "minor_version": 1,
        "key": fake.key,
        "data": {
            "allocations": {
                **{
                    f"mqtt.{domain}.{unique_id}": 1000 + index
                    for index, (domain, unique_id) in enumerate(OFFERED[:-1])
                },
                ids[-1]: 2000,  # by entity id
                OTHER: 3000,
            },
            "accessory_types": {f"mqtt.{LOCK[0]}.{LOCK[1]}": "lock"},
        },
    }
    mock_integration(
        hass,
        MockModule(
            "homekit",
            async_setup_entry=fake.start,
            async_unload_entry=fake.stop,
        ),
    )
    mock_platform(hass, "homekit.config_flow", MagicMock())
    with mock_config_flow("homekit", _Flow):
        assert await hass.config_entries.async_setup(fake.entry.entry_id)
        assert list(fake.numbers.values()) == [1000, 1001, 1002, 2000, 3000]
        fake.log.clear()
        yield fake


def _keys(hass_storage: dict[str, Any], bridge: Bridge, platform: str) -> list[str]:
    allocations = hass_storage[bridge.key]["data"]["allocations"]
    return [key for key in allocations if key.startswith(f"{platform}.")]


async def test_numbers_survive_both_ways(
    hass: HomeAssistant,
    broker: Broker,
    entry: MockConfigEntry,
    bridge: Bridge,
    hass_storage: dict[str, Any],
) -> None:
    numbers, types = dict(bridge.numbers), dict(bridge.types)
    assert "lock" in types.values()
    stored = deepcopy(hass_storage[bridge.key]["data"])
    await _stop_addon(broker)

    form = await _dialog(hass, entry, "to_integration")
    assert form["description_placeholders"]["homekit"] == str(len(OFFERED))
    assert hass_storage[bridge.key]["data"] == stored  # looking changes nothing
    assert not bridge.log

    done = await _dialog(hass, entry, "to_integration", True)
    assert done["reason"] == "moved"
    assert done["description_placeholders"]["homekit"] == str(len(OFFERED))
    assert bridge.log == ["stop", "start"]
    assert bridge.numbers == numbers
    assert bridge.types == types
    # Else a second set of entities would claim the same numbers.
    assert not _keys(hass_storage, bridge, "mqtt")
    assert len(_keys(hass_storage, bridge, DOMAIN)) == len(OFFERED)

    done = await _dialog(hass, entry, "to_mqtt", True)
    assert done["reason"] == "moved_back"
    assert done["description_placeholders"]["homekit"] == str(len(OFFERED))
    assert bridge.log == ["stop", "start"] * 2
    assert bridge.numbers == numbers
    assert bridge.types == types
    assert not _keys(hass_storage, bridge, DOMAIN)


async def test_the_bridge_is_off_while_entities_move(
    hass: HomeAssistant, broker: Broker, entry: MockConfigEntry, bridge: Bridge
) -> None:
    """It starts only when the entities are there again."""
    seen: list[ConfigEntryState] = []
    hand_over = migration._hand_over

    def spy(*args: Any, **kwargs: Any) -> None:
        seen.append(bridge.entry.state)
        hand_over(*args, **kwargs)

    async def start(hass: HomeAssistant, started: ConfigEntry) -> Any:
        assert all(hass.states.get(i) for i in bridge.entity_ids[:3])
        assert entry.state is ConfigEntryState.LOADED
        return await Bridge.start(bridge, hass, started)

    await _stop_addon(broker)
    mock_integration(
        hass,
        MockModule("homekit", async_setup_entry=start, async_unload_entry=bridge.stop),
    )
    with patch.object(migration, "_hand_over", spy):
        assert (await _dialog(hass, entry, "to_integration", True))["reason"] == "moved"
    assert seen == [ConfigEntryState.NOT_LOADED]
    assert bridge.entry.state is ConfigEntryState.LOADED


async def test_a_number_of_the_duplicate_gives_way(
    hass: HomeAssistant,
    broker: Broker,
    entry: MockConfigEntry,
    bridge: Bridge,
    hass_storage: dict[str, Any],
) -> None:
    """Both sides may have been offered while they ran side by side."""
    duplicate = _entity(hass, LOCK, DOMAIN).entity_id
    numbers = dict(bridge.numbers)
    bridge.entity_ids.append(duplicate)
    await hass.config_entries.async_reload(bridge.entry.entry_id)
    assert bridge.numbers[duplicate] not in numbers.values()
    bridge.entity_ids.remove(duplicate)
    await _stop_addon(broker)

    await _dialog(hass, entry, "to_integration", True)
    assert bridge.numbers == numbers


async def test_a_late_save_does_not_win(
    hass: HomeAssistant,
    broker: Broker,
    entry: MockConfigEntry,
    bridge: Bridge,
    hass_storage: dict[str, Any],
) -> None:
    """A bridge writes up to two seconds after it was stopped."""
    numbers = dict(bridge.numbers)
    await _stop_addon(broker)
    bridge.saves_late = True
    assert bridge.storage
    bridge.storage.async_schedule_save()
    with patch.object(homekit_ids, "FLUSH_TIME", 3.0):
        await _dialog(hass, entry, "to_integration", True)
    await asyncio.sleep(2.5)
    assert len(_keys(hass_storage, bridge, DOMAIN)) == len(OFFERED)
    await hass.config_entries.async_reload(bridge.entry.entry_id)
    assert bridge.numbers == numbers


@pytest.mark.parametrize(
    "change",
    [
        {"version": 2},
        {"minor_version": 2},
        {"data": []},
        {"data": {"allocations": []}},
        {"data": {"allocations": {"a": "1"}}},
        {"data": {"allocations": {}, "accessory_types": []}},
    ],
)
async def test_refused_if_the_layout_is_unknown(
    hass: HomeAssistant,
    broker: Broker,
    entry: MockConfigEntry,
    bridge: Bridge,
    hass_storage: dict[str, Any],
    change: dict[str, Any],
) -> None:
    hass_storage[bridge.key].update(change)
    stored = deepcopy(hass_storage[bridge.key])
    before = _registry(hass, "mqtt")
    await _stop_addon(broker)

    flow = await _dialog(hass, entry, "to_integration")

    assert flow["reason"] == "homekit_unknown"
    assert hass_storage[bridge.key] == stored
    assert _registry(hass, "mqtt") == before
    assert not bridge.log


async def test_nothing_moves_if_the_bridge_does_not_stop(
    hass: HomeAssistant, broker: Broker, entry: MockConfigEntry, bridge: Bridge
) -> None:
    before = _registry(hass, "mqtt")
    await _stop_addon(broker)
    with patch.object(hass.config_entries, "async_unload", return_value=False):
        flow = await _dialog(hass, entry, "to_integration", True)
    assert flow["reason"] == "homekit_not_stopped"
    assert _registry(hass, "mqtt") == before
    assert not await migration.async_has_moved(hass, entry)


async def test_nothing_moves_if_the_numbers_are_not_saved(
    hass: HomeAssistant, broker: Broker, entry: MockConfigEntry, bridge: Bridge
) -> None:
    numbers, before = dict(bridge.numbers), _registry(hass, "mqtt")
    await _stop_addon(broker)
    with patch.object(homekit_ids._AidStore, "async_save"):
        flow = await _dialog(hass, entry, "to_integration", True)
    assert flow["reason"] == "homekit_not_saved"
    assert _registry(hass, "mqtt") == before
    assert bridge.log == ["stop", "start"]
    assert bridge.numbers == numbers


async def test_undone_with_the_move(
    hass: HomeAssistant,
    broker: Broker,
    entry: MockConfigEntry,
    bridge: Bridge,
    hass_storage: dict[str, Any],
) -> None:
    """MQTT does not let go of the entities: everything as before."""
    stored = deepcopy(hass_storage[bridge.key]["data"])
    numbers = dict(bridge.numbers)
    await _stop_addon(broker)
    with patch.object(migration, "_wait_until_unloaded", return_value=False):
        flow = await _dialog(hass, entry, "to_integration", True)
    assert flow["reason"] == "not_released"
    assert hass_storage[bridge.key]["data"] == stored
    assert bridge.log == ["stop", "start"]
    assert bridge.numbers == numbers


async def test_a_crash_in_between_loses_nothing(
    hass: HomeAssistant, broker: Broker, entry: MockConfigEntry, bridge: Bridge
) -> None:
    """Halfway through, either side finds the numbers."""
    await _stop_addon(broker)
    accessories = [
        homekit_ids.Accessory(*key, _entity(hass, key, "mqtt").entity_id)
        for key in OFFERED
    ]
    async with homekit_ids.async_kept(hass, "mqtt", DOMAIN, accessories) as count:
        assert count == len(OFFERED)
        storage = AccessoryAidStorage(hass, bridge.entry.entry_id)
        await storage.async_initialize()
        for accessory in accessories:
            numbers = {
                accessory.number(storage.allocations, platform)
                for platform in ("mqtt", DOMAIN)
            }
            assert numbers == {bridge.numbers[accessory.entity_id]}


async def test_disabled_bridges_are_updated_but_stay_off(
    hass: HomeAssistant,
    broker: Broker,
    entry: MockConfigEntry,
    bridge: Bridge,
    hass_storage: dict[str, Any],
) -> None:
    numbers = dict(bridge.numbers)
    await hass.config_entries.async_unload(bridge.entry.entry_id)
    bridge.log.clear()
    hass_storage[bridge.key]["data"]["later_section"] = {"kept": True}
    await _stop_addon(broker)
    await _dialog(hass, entry, "to_integration", True)
    assert not bridge.log
    assert hass_storage[bridge.key]["data"]["later_section"] == {"kept": True}
    await hass.config_entries.async_setup(bridge.entry.entry_id)
    assert bridge.numbers == numbers


async def test_bridges_without_our_entities_keep_running(
    hass: HomeAssistant,
    broker: Broker,
    entry: MockConfigEntry,
    bridge: Bridge,
    hass_storage: dict[str, Any],
) -> None:
    """Cameras and single accessories do not notice the move."""
    hass_storage[bridge.key]["data"]["allocations"] = {OTHER: 3000}
    await _stop_addon(broker)
    done = await _dialog(hass, entry, "to_integration", True)
    assert done["reason"] == "moved"
    assert done["description_placeholders"]["homekit"] == "0"
    assert not bridge.log


async def test_errors_carry_a_reason() -> None:
    assert MigrationError("homekit_unknown").reason == "homekit_unknown"
