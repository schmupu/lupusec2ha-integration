"""The add-on as the MQTT broker and Home Assistant see it.

The test plugin mocks the MQTT client, so there is no broker. This keeps the
retained messages the way a broker would, including what Home Assistant itself
publishes.
"""

import json
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import async_fire_mqtt_message

DISCOVERY: dict[str, Any] = json.loads(
    Path(__file__).with_name("discovery.json").read_text()
)
PANEL_NODE = "lupusec2ha_lupusec_panel"
MIGRATE = json.dumps({"migrate_discovery": True})


class Broker:
    """Retained messages plus delivery to Home Assistant."""

    def __init__(self, hass: HomeAssistant, mqtt_mock: MagicMock) -> None:
        """Start empty."""
        self.hass = hass
        self.mqtt_mock = mqtt_mock
        self._retained: dict[str, str] = {}
        self._seen = 0

    @property
    def retained(self) -> dict[str, str]:
        """Retained messages, including those Home Assistant published."""
        calls = self.mqtt_mock.async_publish.call_args_list
        for call in calls[self._seen :]:
            topic, payload, _qos, retain = call.args
            if retain:
                self._store(topic, payload or "")
        self._seen = len(calls)
        return self._retained

    def _store(self, topic: str, payload: str) -> None:
        if payload:
            self._retained[topic] = payload
        else:
            self._retained.pop(topic, None)

    async def publish(self, topic: str, payload: str, *, retain: bool = True) -> None:
        """Publish like the add-on does."""
        if retain:
            self._store(topic, payload)
        async_fire_mqtt_message(self.hass, topic, payload)
        await self.hass.async_block_till_done()

    async def replay(self) -> None:
        """Deliver the retained messages again, as after a new subscription."""
        for topic, payload in list(self.retained.items()):
            async_fire_mqtt_message(self.hass, topic, payload, retain=True)
            await self.hass.async_block_till_done()

    async def publish_addon(self) -> None:
        """What the add-on publishes when it starts."""
        for device in DISCOVERY["devices"]:
            await self.publish(device["config_topic"], json.dumps(device["config"]))
        # A broker hands retained messages to a new subscriber, the mocked client
        # does not: availability and states come after the entities have subscribed.
        await self.publish(DISCOVERY["status_topic"], "online")
        for device in DISCOVERY["devices"]:
            await self.publish(device["state_topic"], json.dumps(device["state"]))

    async def publish_panel_state(self, **values: str) -> None:
        """Change values of the panel's state message."""
        device = DISCOVERY["devices"][0]
        await self.publish(
            device["state_topic"], json.dumps({**device["state"], **values})
        )

    async def start_discovery_migration(self, *, retain: bool = True) -> None:
        """Step b: ask Home Assistant to let go of the entities."""
        for device in DISCOVERY["devices"]:
            await self.publish(device["config_topic"], MIGRATE, retain=retain)

    async def clear_addon_topics(self) -> None:
        """Step e: delete the retained messages of the add-on."""
        for device in DISCOVERY["devices"]:
            await self.publish(device["config_topic"], "")
        for device in DISCOVERY["devices"]:
            await self.publish(device["state_topic"], "")
        await self.publish(DISCOVERY["status_topic"], "")
