"""Moving the add-on's entities to this integration and back."""

from collections.abc import Callable, Iterator
import json
from typing import Any
from unittest.mock import MagicMock, patch

from homeassistant.components import mqtt
from homeassistant.config_entries import ConfigEntryDisabler, ConfigEntryState
from homeassistant.core import Event, HomeAssistant, callback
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
)

from custom_components.lupusec2ha import migration
from custom_components.lupusec2ha.alarm_code import hash_code
from custom_components.lupusec2ha.const import DOMAIN, Control
from custom_components.lupusec2ha.migration import MigrationError

from .fake_panel import FakePanel
from .feasibility.fake_addon import DISCOVERY, Broker

PREFIX = "lupusec2ha_lupusec_"
ALARM = ("alarm_control_panel", f"{PREFIX}panel_arm1")
LOCK = ("lock", f"{PREFIX}1-007-57_door_lock")
CONTACT = ("binary_sensor", f"{PREFIX}1-001-04_contact")
ENERGY = ("sensor", f"{PREFIX}1-003-48_energy")
RELAY = ("switch", f"{PREFIX}1-003-48_relay")
COUNT = sum(len(device["config"]["components"]) for device in DISCOVERY["devices"])
DEVICES = len(DISCOVERY["devices"])


@pytest.fixture
def expected_lingering_timers() -> bool:
    """The mocked MQTT client leaves its housekeeping timer running."""
    return True


@pytest.fixture
def broker(hass: HomeAssistant, mqtt_mock: MagicMock) -> Iterator[Broker]:
    """A broker that also serves what the integration publishes and subscribes to."""
    fake = Broker(hass, mqtt_mock)

    async def publish(
        _hass: HomeAssistant, topic: str, payload: str, _qos: int, retain: bool
    ) -> None:
        await fake.publish(topic, payload, retain=retain)

    async def subscribe(
        _hass: HomeAssistant, topic: str, received: Callable[[Any], None], _qos: int
    ) -> Callable[[], None]:
        if payload := fake.retained.get(topic):
            received(MagicMock(topic=topic, payload=payload))
        return lambda: None

    with (
        patch.object(mqtt, "async_publish", publish),
        patch.object(mqtt, "async_subscribe", subscribe),
        patch.object(migration, "RETAINED_TIMEOUT", 0.05),
    ):
        yield fake


@pytest.fixture
async def entry(
    hass: HomeAssistant,
    broker: Broker,
    config_entry: MockConfigEntry,
    enable_custom_integrations: None,
) -> MockConfigEntry:
    """The add-on has published its entities; the integration duplicates them."""
    await broker.publish_addon()
    config_entry.add_to_hass(hass)
    # The add-on has them all enabled.
    options = {"controls": [str(control) for control in Control]}
    hass.config_entries.async_update_entry(config_entry, options=options)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    await hass.async_block_till_done()
    return config_entry


async def _stop_addon(broker: Broker) -> None:
    await broker.publish(DISCOVERY["status_topic"], "offline")


def _entity(
    hass: HomeAssistant, key: tuple[str, str], platform: str
) -> er.RegistryEntry:
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id(key[0], platform, key[1])
    assert entity_id, key
    entity = registry.async_get(entity_id)
    assert entity
    return entity


def _registry(hass: HomeAssistant, platform: str) -> dict[str, dict[str, Any]]:
    """What must be the same before and after, by registry id."""
    return {
        e.id: {
            "unique_id": e.unique_id,
            "entity_id": e.entity_id,
            "device_id": e.device_id,
            "area_id": e.area_id,
            "labels": e.labels,
            "name": e.name,
            "icon": e.icon,
            "device_class": e.device_class,
            "disabled_by": e.disabled_by,
            "hidden_by": e.hidden_by,
            "options": json.dumps(e.options, default=dict, sort_keys=True),
        }
        for e in er.async_get(hass).entities.values()
        if e.platform == platform and e.unique_id.startswith(PREFIX)
    }


def _node_owners(hass: HomeAssistant) -> dict[str, set[str]]:
    """Which integrations have a device, by the add-on's name for it."""
    owners: dict[str, set[str]] = {}
    for device in dr.async_get(hass).devices:
        for domain, node in device.identifiers:
            if node.startswith(PREFIX):
                owners.setdefault(node, set()).add(domain)
    return owners


def _customize(hass: HomeAssistant) -> None:
    """Settings of the user, on an entity of each kind."""
    registry = er.async_get(hass)
    contact = _entity(hass, CONTACT, "mqtt")
    registry.async_update_entity(
        contact.entity_id,
        new_entity_id="binary_sensor.renamed",
        name="Own name",
        icon="mdi:test-tube",
        device_class="window",
        area_id=ar.async_get(hass).async_create("Test area").id,
        labels={lr.async_get(hass).async_create("Test label").label_id},
        hidden_by=er.RegistryEntryHider.USER,
    )
    registry.async_update_entity_options(
        _entity(hass, ENERGY, "mqtt").entity_id, "sensor", {"display_precision": 0}
    )
    registry.async_update_entity(
        _entity(hass, RELAY, "mqtt").entity_id,
        disabled_by=er.RegistryEntryDisabler.USER,
    )


async def _dialog(
    hass: HomeAssistant, entry: MockConfigEntry, step: str, *answers: bool
) -> Any:
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    assert step in flow["menu_options"]
    flow = await hass.config_entries.options.async_configure(
        flow["flow_id"], {"next_step_id": step}
    )
    for confirm in answers:
        flow = await hass.config_entries.options.async_configure(
            flow["flow_id"], {"confirm": confirm}
        )
    await hass.async_block_till_done()
    return flow


async def test_there_and_back(
    hass: HomeAssistant, broker: Broker, entry: MockConfigEntry
) -> None:
    _customize(hass)
    await hass.async_block_till_done()
    before = _registry(hass, "mqtt")
    assert len(before) == COUNT
    assert {"mqtt", DOMAIN} in _node_owners(hass).values()
    await _stop_addon(broker)

    form = await _dialog(hass, entry, "to_integration")
    report = form["description_placeholders"]
    assert (report["entities"], report["devices"]) == (str(COUNT), str(DEVICES))
    assert _entity(hass, ALARM, "mqtt").entity_id not in report["without_match"]
    assert _entity(hass, LOCK, "mqtt").entity_id not in report["without_match"]
    assert _registry(hass, "mqtt") == before  # looking changes nothing

    done = await _dialog(hass, entry, "to_integration", False, True)
    assert done["reason"] == "moved"
    assert done["description_placeholders"]["differences"] == "–"  # noqa: RUF001
    moved = _registry(hass, DOMAIN)
    assert {key: moved.get(key) for key in before} == before
    assert not _registry(hass, "mqtt")
    assert all(owners == {DOMAIN} for owners in _node_owners(hass).values())
    assert not [e for e in moved.values() if e["entity_id"].endswith("_contact_2")]
    assert not [topic for topic in broker.retained if "lupusec" in topic]
    # Really served by the integration.
    state = hass.states.get("binary_sensor.renamed")
    assert state
    assert state.state in ("on", "off")
    assert state.attributes["device_class"] == "window"
    assert hass.states.is_state(_entity(hass, LOCK, DOMAIN).entity_id, "locked")
    assert hass.states.is_state(_entity(hass, ALARM, DOMAIN).entity_id, "disarmed")

    # A restart must not lose anything either.
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert {key: _registry(hass, DOMAIN).get(key) for key in before} == before

    done = await _dialog(hass, entry, "to_mqtt", False, True)
    assert done["reason"] == "moved_back"
    assert done["description_placeholders"]["differences"] == "–"  # noqa: RUF001
    assert entry.disabled_by is ConfigEntryDisabler.USER
    assert _registry(hass, "mqtt") == before
    # Those of devices the add-on never had stay, disabled.
    kept = {e["unique_id"] for e in _registry(hass, DOMAIN).values()}
    assert kept.isdisjoint(e["unique_id"] for e in before.values())

    await broker.publish_addon()
    assert _registry(hass, "mqtt") == before
    assert {"mqtt", DOMAIN} not in _node_owners(hass).values()
    state = hass.states.get("binary_sensor.renamed")
    assert state
    assert state.state in ("on", "off")


async def test_the_door_stays_locked(
    hass: HomeAssistant, broker: Broker, entry: MockConfigEntry
) -> None:
    """The alarm must not appear as disarmed out of nothing, in either direction."""
    unlock = async_mock_service(hass, "lock", "unlock")
    alarm = _entity(hass, ALARM, "mqtt").entity_id
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": {
                "alias": "unlock",
                "trigger": {
                    "platform": "state",
                    "entity_id": alarm,
                    "to": "disarmed",
                    "not_from": ["unavailable", "unknown"],
                },
                "action": {
                    "service": "lock.unlock",
                    "target": {"entity_id": _entity(hass, LOCK, "mqtt").entity_id},
                },
            }
        },
    )
    seen: list[tuple[str | None, str | None]] = []

    @callback
    def changed(event: Event[Any]) -> None:
        if event.data["entity_id"] == alarm:
            old, new = event.data["old_state"], event.data["new_state"]
            seen.append((old and old.state, new and new.state))

    hass.bus.async_listen("state_changed", changed)
    await _stop_addon(broker)
    form = await _dialog(hass, entry, "to_integration")
    assert form["description_placeholders"]["risky"] == "- `automation.unlock`"
    await _dialog(hass, entry, "to_integration", True)
    await _dialog(hass, entry, "to_mqtt", True)
    await broker.publish_addon()

    assert hass.states.is_state(alarm, "disarmed")
    assert (None, "disarmed") not in seen
    assert (None, "unavailable") in seen
    assert not unlock


async def test_refused_while_the_addon_runs(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    before = _registry(hass, "mqtt")
    flow = await _dialog(hass, entry, "to_integration", True)
    assert flow["errors"] == {"base": "addon_running"}
    assert _registry(hass, "mqtt") == before
    assert entry.state is ConfigEntryState.LOADED
    assert not await migration.async_has_moved(hass, entry)


async def test_refused_if_a_control_would_be_lost(
    hass: HomeAssistant, broker: Broker, entry: MockConfigEntry
) -> None:
    """Loading deletes entities of controls that are off."""
    hass.config_entries.async_update_entry(entry, options={"controls": ["light"]})
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    await _stop_addon(broker)
    before = _registry(hass, "mqtt")

    flow = await _dialog(hass, entry, "to_integration", True)

    assert flow["errors"] == {"base": "controls_differ"}
    assert "switch" in flow["description_placeholders"]["controls"]
    assert _registry(hass, "mqtt") == before


async def test_refused_if_the_alarm_code_would_be_lost(
    hass: HomeAssistant, broker: Broker, entry: MockConfigEntry
) -> None:
    """Else everybody could disarm after the move."""
    topic = f"homeassistant/device/{PREFIX}panel/config"
    config = json.loads(broker.retained[topic])
    config["components"]["arm1"]["code"] = "REMOTE_CODE"
    await broker.publish(topic, json.dumps(config))
    await _stop_addon(broker)

    flow = await _dialog(hass, entry, "to_integration", True)
    assert flow["errors"] == {"base": "alarm_code_missing"}
    assert _registry(hass, "mqtt")

    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "alarm_code": await _hashed(hass)}
    )
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert (await _dialog(hass, entry, "to_integration", True))["reason"] == "moved"


async def _hashed(hass: HomeAssistant) -> dict[str, Any]:
    return await hass.async_add_executor_job(hash_code, "invented-code")


async def test_undone_if_mqtt_keeps_the_entities(
    hass: HomeAssistant, broker: Broker, entry: MockConfigEntry
) -> None:
    await _stop_addon(broker)
    before = _registry(hass, "mqtt")
    retained = dict(broker.retained)
    with patch.object(migration, "_wait_until_unloaded", return_value=False):
        flow = await _dialog(hass, entry, "to_integration", True)
    assert flow["reason"] == "not_released"
    assert broker.retained == retained
    assert _registry(hass, "mqtt") == before
    assert entry.state is ConfigEntryState.LOADED
    # MQTT serves them again.
    await broker.publish_addon()
    assert hass.states.is_state(_entity(hass, ALARM, "mqtt").entity_id, "disarmed")


@pytest.mark.parametrize("step", ["_wait_until_unloaded", "_remove", "_hand_over"])
async def test_continues_after_a_crash(
    hass: HomeAssistant, broker: Broker, entry: MockConfigEntry, step: str
) -> None:
    """Up to the handover nothing is lost, and the move can be started again."""
    await _stop_addon(broker)
    before = _registry(hass, "mqtt")
    with (
        patch.object(migration, step, side_effect=RuntimeError("crash")),
        pytest.raises(RuntimeError, match="crash"),
    ):
        await migration.async_to_integration(hass, entry)
    assert _registry(hass, "mqtt") == before

    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    done = await _dialog(hass, entry, "to_integration", True)
    assert done["reason"] == "moved"
    moved = _registry(hass, DOMAIN)
    assert {key: moved.get(key) for key in before} == before


async def test_addon_started_again_after_the_move(
    hass: HomeAssistant, broker: Broker, entry: MockConfigEntry
) -> None:
    """Its new entities must never replace those with the history."""
    await _stop_addon(broker)
    before = _registry(hass, "mqtt")
    await _dialog(hass, entry, "to_integration", True)
    await broker.publish_addon()
    assert len(_registry(hass, "mqtt")) == COUNT

    with pytest.raises(MigrationError, match="already_moved"):
        await migration.async_plan(hass, entry)
    refused = await _dialog(hass, entry, "to_mqtt", True)
    assert refused["reason"] == "addon_running"
    assert before.keys() <= _registry(hass, DOMAIN).keys()
    assert entry.state is ConfigEntryState.LOADED

    await _stop_addon(broker)
    done = await _dialog(hass, entry, "to_mqtt", True)
    assert done["reason"] == "moved_back"
    assert _registry(hass, "mqtt") == before


async def test_record_has_no_secrets_and_goes_with_the_entry(
    hass: HomeAssistant,
    broker: Broker,
    entry: MockConfigEntry,
    panel: FakePanel,
    hass_storage: dict[str, Any],
) -> None:
    await _stop_addon(broker)
    await _dialog(hass, entry, "to_integration", True)
    key = f"{DOMAIN}.{entry.entry_id}.migration"
    text = json.dumps(hass_storage[key])
    assert panel.password not in text
    assert panel.username not in text
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert key not in hass_storage


@pytest.mark.parametrize(
    ("node", "ours"),
    [
        ("lupusec2ha_lupusec_panel", True),
        ("lupusec2ha_lupusec_1-046-74", True),
        ("lupusec2ha_lupusec_1-008-52-a1", True),
        ("lupusec2ha_lupusec_RF_00aa0001", True),
        ("lupusec2ha_lupusec_2_panel", False),
        ("lupusec2ha_lupusec_A_panel", False),
        ("lupusec2ha_lupusec_2_1-046-74", False),
        ("lupusec2ha_other_panel", False),
        ("zigbee2mqtt_panel", False),
    ],
)
def test_second_panel_is_left_alone(
    config_entry: MockConfigEntry, node: str, ours: bool
) -> None:
    assert migration._is_ours(config_entry, node) is ours
