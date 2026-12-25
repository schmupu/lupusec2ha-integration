"""Move the entities of the add-on lupusec2ha from MQTT to this integration, and back.

The unique ids are the same on both sides, so the registry entries can change hands
and keep entity id, history, area, labels, names and device id.

This module is the only one that uses MQTT, and only while something is moved.
"""

import asyncio
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
import json
import logging
import re
from typing import Any, Final

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigEntryDisabler,
    ConfigEntryState,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.entity import entity_sources
from homeassistant.helpers.storage import Store

from . import (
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
from .const import CONF_ALARM_CODE, CONF_INSTANCE, DOMAIN
from .coordinator import LupusecConfigEntry
from .entity import node_id
from .errors import MigrationError
from .homekit_ids import Accessory, async_find_bridges, async_kept

_LOGGER = logging.getLogger(__name__)

MQTT: Final = "mqtt"
MIGRATE: Final = json.dumps({"migrate_discovery": True})
RETAINED_TIMEOUT: Final = 3.0
"""The broker hands out retained messages at once; a missing one never comes."""
RELEASE_TIMEOUT: Final = 30.0

_DESCRIPTIONS: Final = {
    "alarm_control_panel": alarm_control_panel.descriptions,
    "binary_sensor": binary_sensor.descriptions,
    "button": button.descriptions,
    "climate": climate.descriptions,
    "cover": cover.descriptions,
    "light": light.descriptions,
    "lock": lock.descriptions,
    "number": number.descriptions,
    "sensor": sensor.descriptions,
    "switch": switch.descriptions,
}
# How the add-on names its devices: "panel", "1-046-74", "1-038-52-a1" or, without an
# area, "RF_00aa0001". Keeps "lupusec_2" apart from "lupusec".
_DEVICE_ID: Final = re.compile(r"panel|\d+-\d+-\d+(-\w+)*|[A-Z]+_[0-9A-Fa-f]+(-\w+)*")
_KEPT: Final = (
    "entity_id",
    "device_id",
    "area_id",
    "labels",
    "name",
    "icon",
    "device_class",
    "disabled_by",
    "hidden_by",
    "aliases",
    "options",
)
_RISKY: Final = ("alarm_control_panel", "lock")


@dataclass(slots=True)
class Plan:
    """What a move would do. Making one changes nothing."""

    mqtt_entry_id: str
    entity_ids: list[str]
    device_ids: list[str]
    topics: dict[str, str | None]
    """Discovery topic to its retained message."""
    clear: set[str]
    """State and status topics."""
    addon_running: bool
    controls: set[str] = field(default_factory=set)
    """Controls that are not enabled here the way they are in the add-on."""
    code_missing: bool = False
    """The add-on asks for an alarm code, this integration would not."""
    without_match: list[str] = field(default_factory=list)
    """Entities this integration does not offer; they stay unavailable."""
    duplicates: int = 0
    """Entities of this integration that make way for those of the add-on."""
    by_device_id: list[str] = field(default_factory=list)
    """Automations and scripts that use a device id."""
    risky: list[str] = field(default_factory=list)
    """Enabled automations around the alarm or a lock."""
    homekit: int = 0
    """Accessories in Apple Home whose numbers are carried over."""

    @property
    def obstacle(self) -> str | None:
        """Why the move cannot start, as a translation key."""
        if self.addon_running:
            return "addon_running"
        if self.controls:
            return "controls_differ"
        return "alarm_code_missing" if self.code_missing else None


@dataclass(frozen=True, slots=True)
class Result:
    """What came out of a move."""

    entities: int
    devices: int
    homekit: int
    differences: list[str]


def _store(hass: HomeAssistant, entry_id: str) -> Store[dict[str, Any]]:
    return Store(hass, 1, f"{DOMAIN}.{entry_id}.migration")


async def async_has_moved(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Whether this integration holds the devices of the add-on.

    The record alone does not tell: it is written before the move, which may have been
    interrupted. The add-on may also have been started again and have created new
    devices; those recorded are the ones with the history.
    """
    record = await _store(hass, entry.entry_id).async_load()
    own = _nodes(hass, entry, entry.entry_id, DOMAIN)
    return record is not None and not own.keys().isdisjoint(record["device_ids"])


async def async_forget(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Delete the record."""
    await _store(hass, entry.entry_id).async_remove()


# ---- looking ------------------------------------------------------------------------


def _is_ours(entry: ConfigEntry, node: str) -> bool:
    prefix = f"{DOMAIN}_{entry.data[CONF_INSTANCE]}_"
    return node.startswith(prefix) and bool(
        _DEVICE_ID.fullmatch(node.removeprefix(prefix))
    )


@callback
def _nodes(
    hass: HomeAssistant, entry: ConfigEntry, owner_id: str, domain: str
) -> dict[str, str]:
    """Device ids of a config entry and the add-on's name for each."""
    return {
        device.id: node
        for device in dr.async_entries_for_config_entry(dr.async_get(hass), owner_id)
        for identifier_domain, node in device.identifiers
        if identifier_domain == domain and _is_ours(entry, node)
    }


@callback
def _entities(
    hass: HomeAssistant, owner_id: str, nodes: Mapping[str, str]
) -> list[er.RegistryEntry]:
    return [
        entity
        for entity in er.async_entries_for_config_entry(er.async_get(hass), owner_id)
        if (node := nodes.get(entity.device_id or ""))
        and entity.unique_id.startswith(f"{node}_")
    ]


@callback
def async_addon_entry(hass: HomeAssistant, entry: ConfigEntry) -> ConfigEntry | None:
    """The MQTT entry, if it holds devices of the add-on."""
    for mqtt_entry in hass.config_entries.async_entries(MQTT):
        if _nodes(hass, entry, mqtt_entry.entry_id, MQTT):
            return mqtt_entry
    return None


async def async_plan(hass: HomeAssistant, entry: LupusecConfigEntry) -> Plan:
    """Look at everything a move depends on."""
    if await async_has_moved(hass, entry):
        raise MigrationError("already_moved")
    mqtt_entry = async_addon_entry(hass, entry)
    if mqtt_entry is None:
        raise MigrationError("nothing_to_move")
    if mqtt_entry.state is not ConfigEntryState.LOADED:
        raise MigrationError("mqtt_not_loaded")
    if entry.state is not ConfigEntryState.LOADED:
        raise MigrationError("not_loaded")

    nodes = _nodes(hass, entry, mqtt_entry.entry_id, MQTT)
    entities = _entities(hass, mqtt_entry.entry_id, nodes)
    prefix = _discovery_prefix(mqtt_entry)
    configs = {f"{prefix}/device/{node}/config" for node in nodes.values()}
    instance = entry.data[CONF_INSTANCE]
    # An interrupted move has replaced the discovery messages, hence the default.
    base = f"{DOMAIN}/{instance}"
    status = {f"{base}/status"}
    clear = {
        f"{base}/{node.removeprefix(f'{DOMAIN}_{instance}_')}/state"
        for node in nodes.values()
    }
    topics = await async_read_retained(hass, configs)
    for payload in topics.values():
        found_status, found_states = _topics_in(payload)
        status |= found_status
        clear |= found_states
    online = await async_read_retained(hass, status)

    plan = Plan(
        mqtt_entry_id=mqtt_entry.entry_id,
        entity_ids=[entity.entity_id for entity in entities],
        device_ids=list(nodes),
        topics={topic: topics.get(topic) for topic in configs},
        clear=clear | status,
        addon_running="online" in online.values(),
        code_missing=CONF_ALARM_CODE not in entry.data
        and any(_asks_for_code(payload) for payload in topics.values()),
    )
    _compare(entry, entities, plan)
    own = _nodes(hass, entry, entry.entry_id, DOMAIN)
    moving = {(entity.domain, entity.unique_id) for entity in entities}
    plan.duplicates = sum(
        (entity.domain, entity.unique_id) in moving
        for entity in _entities(hass, entry.entry_id, own)
    )
    _find_users(hass, plan)
    plan.homekit = sum(
        (await async_find_bridges(hass, MQTT, _accessories(entities))).values()
    )
    return plan


def _accessories(entities: Iterable[er.RegistryEntry]) -> list[Accessory]:
    return [
        Accessory(entity.domain, entity.unique_id, entity.entity_id)
        for entity in entities
    ]


def _compare(
    entry: LupusecConfigEntry, entities: Iterable[er.RegistryEntry], plan: Plan
) -> None:
    """Find out what this integration would do with each entity."""
    coordinator = entry.runtime_data
    offers = {
        (domain, f"{node_id(entry, device.id)}_{description.key}"): description
        for device in coordinator.data.all_devices()
        for domain, descriptions in _DESCRIPTIONS.items()
        for description in descriptions(device)
    }
    for entity in entities:
        description = offers.get((entity.domain, entity.unique_id))
        if description is None:
            plan.without_match.append(entity.entity_id)
        elif not description.offered_with(coordinator.controls):
            # Loading would delete it, and the way back with it.
            control = description.control or description.hidden_by
            plan.controls.add(str(control))


def _find_users(hass: HomeAssistant, plan: Plan) -> None:
    """Automations and scripts to look after before the move."""
    users: set[str] = set()
    risky: set[str] = set()
    if "automation" in hass.config.components:
        from homeassistant.components import automation  # noqa: PLC0415

        for device_id in plan.device_ids:
            users.update(automation.automations_with_device(hass, device_id))
        for entity_id in plan.entity_ids:
            if entity_id.startswith(tuple(f"{domain}." for domain in _RISKY)):
                risky.update(
                    user
                    for user in automation.automations_with_entity(hass, entity_id)
                    if hass.states.is_state(user, "on")
                )
    if "script" in hass.config.components:
        from homeassistant.components import script  # noqa: PLC0415

        for device_id in plan.device_ids:
            users.update(script.scripts_with_device(hass, device_id))
    plan.by_device_id = sorted(users)
    plan.risky = sorted(risky)


# ---- MQTT ---------------------------------------------------------------------------


def _discovery_prefix(mqtt_entry: ConfigEntry) -> str:
    settings = {**mqtt_entry.data, **mqtt_entry.options}
    return str(settings.get("discovery_prefix", "homeassistant"))


def _topics_in(payload: str) -> tuple[set[str], set[str]]:
    """Status and state topics named in a discovery message."""
    try:
        config = json.loads(payload)
        status = {item["topic"] for item in config.get("availability", [])}
        states = {
            component["state_topic"]
            for component in config.get("components", {}).values()
            if "state_topic" in component
        }
    except AttributeError, KeyError, TypeError, ValueError:
        return set(), set()
    return status, states


def _asks_for_code(payload: str) -> bool:
    """Whether a discovery message holds an alarm panel with a code."""
    try:
        components = json.loads(payload).get("components", {}).values()
        return any(
            item.get("platform") == "alarm_control_panel" and "code" in item
            for item in components
        )
    except AttributeError, TypeError, ValueError:
        return False


async def async_read_retained(
    hass: HomeAssistant, topics: Iterable[str]
) -> dict[str, str]:
    """Read retained messages. Topics without one are missing in the result."""
    from homeassistant.components import mqtt  # noqa: PLC0415

    wanted = set(topics)
    found: dict[str, str] = {}
    complete = asyncio.Event()

    @callback
    def received(message: mqtt.ReceiveMessage) -> None:
        if message.payload:
            found[message.topic] = str(message.payload)
        if wanted <= found.keys():
            complete.set()

    unsubscribe = [
        await mqtt.async_subscribe(hass, topic, received, 1) for topic in wanted
    ]
    try:
        async with asyncio.timeout(RETAINED_TIMEOUT):
            await complete.wait()
    except TimeoutError:
        pass
    finally:
        for stop in unsubscribe:
            stop()
    return found


async def _publish(hass: HomeAssistant, messages: Mapping[str, str]) -> None:
    from homeassistant.components import mqtt  # noqa: PLC0415

    for topic, payload in messages.items():
        await mqtt.async_publish(hass, topic, payload, 1, retain=True)


# ---- moving -------------------------------------------------------------------------


@callback
def _snapshot(
    hass: HomeAssistant, platform: str, keys: Iterable[tuple[str, str]]
) -> dict[str, Any]:
    """Settings of the entities a platform owns, by domain and unique id."""
    wanted = set(keys)
    return {
        f"{entity.domain}.{entity.unique_id}": {
            name: _plain(getattr(entity, name)) for name in _KEPT
        }
        for entity in er.async_get(hass).entities.values()
        if entity.platform == platform and (entity.domain, entity.unique_id) in wanted
    }


def _plain(value: Any) -> Any:
    """Make a registry value comparable with one read from the disk."""
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, set | frozenset | list | tuple):
        return sorted(str(item) for item in value)
    return (
        value if value is None or isinstance(value, bool | int | float) else str(value)
    )


def _differences(before: Mapping[str, Any], after: Mapping[str, Any]) -> list[str]:
    found = []
    for key, settings in before.items():
        if key not in after:
            found.append(f"{settings['entity_id']}: missing")
            continue
        found.extend(
            f"{settings['entity_id']}: {name} {value!r} -> {after[key].get(name)!r}"
            for name, value in settings.items()
            if after[key].get(name) != value
        )
    return found


async def _wait_until_unloaded(hass: HomeAssistant, entity_ids: list[str]) -> bool:
    try:
        async with asyncio.timeout(RELEASE_TIMEOUT):
            while entity_sources(hass).keys() & set(entity_ids):  # noqa: ASYNC110
                await asyncio.sleep(0.05)
    except TimeoutError:
        return False
    return True


@callback
def _hand_over(  # noqa: PLR0913
    hass: HomeAssistant,
    entity_ids: Iterable[str],
    device_ids: Iterable[str],
    *,
    source: str,
    target: str,
    target_entry_id: str,
) -> None:
    """Entities first: a device that leaves takes the entities of its owner along."""
    entities, devices = er.async_get(hass), dr.async_get(hass)
    for entity_id in entity_ids:
        # No new_unique_id: the registry rejects the current one as "already in use".
        entities.async_update_entity_platform(
            entity_id, target, new_config_entry_id=target_entry_id
        )
    for device_id in device_ids:
        if device := devices.async_get(device_id):
            devices.async_update_device(
                device_id,
                new_config_entry_id=target_entry_id,
                new_identifiers={
                    (target if domain == source else domain, name)
                    for domain, name in device.identifiers
                },
            )


@callback
def _mark_unavailable(hass: HomeAssistant, entity_ids: Iterable[str]) -> None:
    """Without this the alarm would appear "from nothing" as disarmed.

    An automation that unlocks a door then runs in spite of ``not_from: unavailable``.
    """
    registry = er.async_get(hass)
    for entity_id in entity_ids:
        if (entity := registry.async_get(entity_id)) and not entity.disabled:
            entity.write_unavailable_state(hass)


@callback
def _remove(hass: HomeAssistant, device_ids: Iterable[str]) -> None:
    entities, devices = er.async_get(hass), dr.async_get(hass)
    for device_id in device_ids:
        for entity in er.async_entries_for_device(
            entities, device_id, include_disabled_entities=True
        ):
            entities.async_remove(entity.entity_id)
        devices.async_remove_device(device_id)


@callback
def _own_duplicates(hass: HomeAssistant, entry: ConfigEntry, plan: Plan) -> list[str]:
    """This integration's devices that have a counterpart in the add-on."""
    moving = _nodes(hass, entry, plan.mqtt_entry_id, MQTT).values()
    return [
        device_id
        for device_id, node in _nodes(hass, entry, entry.entry_id, DOMAIN).items()
        if node in moving
    ]


async def _remove_recreated(
    hass: HomeAssistant, entry: ConfigEntry, mqtt_entry: ConfigEntry, topics: list[str]
) -> None:
    """Remove what the add-on created anew when it was started after the move."""
    nodes = _nodes(hass, entry, mqtt_entry.entry_id, MQTT)
    if not nodes:
        return
    if "online" in (await async_read_retained(hass, topics)).values():
        raise MigrationError("addon_running")
    prefix = _discovery_prefix(mqtt_entry)
    await _publish(
        hass, {f"{prefix}/device/{node}/config": MIGRATE for node in nodes.values()}
    )
    entity_ids = [
        entity.entity_id for entity in _entities(hass, mqtt_entry.entry_id, nodes)
    ]
    if not await _wait_until_unloaded(hass, entity_ids):
        raise MigrationError("not_released")
    _remove(hass, nodes)


async def async_to_integration(
    hass: HomeAssistant, entry: LupusecConfigEntry
) -> Result:
    """Take the entities over from MQTT. The add-on must be stopped."""
    plan = await async_plan(hass, entry)
    if plan.obstacle:
        raise MigrationError(plan.obstacle)
    registry = er.async_get(hass)
    entities = [
        entity
        for entity_id in plan.entity_ids
        if (entity := registry.async_get(entity_id))
    ]
    async with async_kept(hass, MQTT, DOMAIN, _accessories(entities)) as homekit:
        return await _take_over(hass, entry, plan, entities, homekit)


async def _take_over(
    hass: HomeAssistant,
    entry: LupusecConfigEntry,
    plan: Plan,
    entities: list[er.RegistryEntry],
    homekit: int,
) -> Result:
    keys = [(entity.domain, entity.unique_id) for entity in entities]
    before = _snapshot(hass, MQTT, keys)
    # On the disk before anything changes, so that a crash does not lose it.
    store = _store(hass, entry.entry_id)
    await store.async_save(
        {
            "mqtt_entry_id": plan.mqtt_entry_id,
            "entities": [list(key) for key in keys],
            "device_ids": plan.device_ids,
            "topics": sorted({*plan.topics, *plan.clear}),
            "before": before,
        }
    )
    if not await hass.config_entries.async_unload(entry.entry_id):
        await store.async_remove()
        raise MigrationError("not_released")
    # Retained: otherwise MQTT creates everything anew should it restart now.
    await _publish(hass, dict.fromkeys(plan.topics, MIGRATE))
    if not await _wait_until_unloaded(hass, plan.entity_ids):
        # Nothing has moved yet. The old messages bring the entities back.
        await _publish(hass, {t: p for t, p in plan.topics.items() if p is not None})
        await store.async_remove()
        await hass.config_entries.async_setup(entry.entry_id)
        raise MigrationError("not_released")

    _remove(hass, _own_duplicates(hass, entry, plan))
    _hand_over(
        hass,
        plan.entity_ids,
        plan.device_ids,
        source=MQTT,
        target=DOMAIN,
        target_entry_id=entry.entry_id,
    )
    _mark_unavailable(hass, plan.entity_ids)
    await hass.config_entries.async_setup(entry.entry_id)
    await _publish(hass, dict.fromkeys(sorted({*plan.topics, *plan.clear}), ""))
    return _result(hass, DOMAIN, keys, plan.device_ids, homekit, before)


async def async_to_mqtt(hass: HomeAssistant, entry: ConfigEntry) -> Result:
    """Give the entities back. The add-on revives them once it is started again.

    The entry is disabled, or it would create all entities a second time.
    """
    store = _store(hass, entry.entry_id)
    record = await store.async_load()
    if record is None or not await async_has_moved(hass, entry):
        raise MigrationError("nothing_to_move")
    mqtt_entry = hass.config_entries.async_get_entry(record["mqtt_entry_id"])
    if mqtt_entry is None or mqtt_entry.state is not ConfigEntryState.LOADED:
        raise MigrationError("mqtt_not_loaded")
    await _remove_recreated(hass, entry, mqtt_entry, record["topics"])

    keys = [(domain, unique_id) for domain, unique_id in record["entities"]]
    now = _snapshot(hass, DOMAIN, keys)
    registry = er.async_get(hass)
    entities = [
        entity
        for domain, unique_id in keys
        if (entity_id := registry.async_get_entity_id(domain, DOMAIN, unique_id))
        and (entity := registry.async_get(entity_id))
    ]
    async with async_kept(hass, DOMAIN, MQTT, _accessories(entities)) as homekit:
        await _give_back(hass, entry, record, [e.entity_id for e in entities])
    await store.async_remove()
    return _result(hass, MQTT, keys, record["device_ids"], homekit, now)


async def _give_back(
    hass: HomeAssistant,
    entry: ConfigEntry,
    record: Mapping[str, Any],
    entity_ids: list[str],
) -> None:
    if entry.state is not ConfigEntryState.NOT_LOADED and (
        not await hass.config_entries.async_unload(entry.entry_id)
    ):
        raise MigrationError("not_released")
    _hand_over(
        hass,
        entity_ids,
        record["device_ids"],
        source=DOMAIN,
        target=MQTT,
        target_entry_id=record["mqtt_entry_id"],
    )
    _mark_unavailable(hass, entity_ids)
    # Not earlier: disabling an entry disables the entities it still owns.
    await hass.config_entries.async_set_disabled_by(
        entry.entry_id, ConfigEntryDisabler.USER
    )
    # Left over if the move was interrupted; a running add-on must not start with it.
    await _publish(hass, dict.fromkeys(record["topics"], ""))


@callback
def _result(  # noqa: PLR0913, PLR0917
    hass: HomeAssistant,
    platform: str,
    keys: list[tuple[str, str]],
    device_ids: list[str],
    homekit: int,
    before: Mapping[str, Any],
) -> Result:
    after = _snapshot(hass, platform, keys)
    differences = _differences(before, after)
    for difference in differences:
        _LOGGER.warning("Changed by the move: %s", difference)
    _LOGGER.info("Moved %s entities and %s devices", len(after), len(device_ids))
    return Result(len(after), len(device_ids), homekit, differences)
