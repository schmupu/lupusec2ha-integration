"""Fixtures shared by all tests."""

from collections.abc import AsyncIterator

from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_SSL,
    CONF_USERNAME,
)
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lupusec2ha.const import (
    CONF_INSTANCE,
    DEFAULT_INSTANCE,
    DOMAIN,
)

from .fake_panel import FakePanel


@pytest.fixture
async def panel(socket_enabled: None) -> AsyncIterator[FakePanel]:
    """A running fake panel."""
    async with FakePanel() as fake:
        # Something that answers, and an address the tests may connect to.
        fake.nuki_url = f"127.0.0.1:{fake.port}"
        yield fake


@pytest.fixture
def config_entry(panel: FakePanel) -> MockConfigEntry:
    """A config entry for the fake panel, not added yet."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="Lupusec",
        data={
            CONF_HOST: "127.0.0.1",
            CONF_PORT: panel.port,
            CONF_SSL: False,
            CONF_USERNAME: panel.username,
            CONF_PASSWORD: panel.password,
            CONF_INSTANCE: DEFAULT_INSTANCE,
        },
    )
