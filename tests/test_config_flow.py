"""Tests of the config flow with the fake panel."""

import json
from pathlib import Path
from typing import Any

from homeassistant.config_entries import (
    SOURCE_USER,
    ConfigEntryState,
    ConfigFlowResult,
)
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType, InvalidData
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.lupusec2ha.const import DOMAIN

from .fake_panel import Broken, FakePanel, Outage

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


@pytest.fixture
def user_input(panel: FakePanel) -> dict[str, Any]:
    return {
        "host": "127.0.0.1",
        "port": panel.port,
        "ssl": False,
        "username": panel.username,
        "password": panel.password,
    }


async def _start(hass: HomeAssistant) -> ConfigFlowResult:
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert not result["errors"]
    return result


def _suggested(result: ConfigFlowResult) -> dict[str, Any]:
    schema = result["data_schema"]
    assert schema is not None
    return {
        str(key): key.description["suggested_value"]
        for key in schema.schema
        if key.description and "suggested_value" in key.description
    }


async def test_user(
    hass: HomeAssistant, panel: FakePanel, user_input: dict[str, Any]
) -> None:
    flow = await _start(hass)

    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], user_input | {"host": " 127.0.0.1 "}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Lupusec"
    assert result["data"] == user_input | {"instance": "lupusec"}
    assert result["result"].state is ConfigEntryState.LOADED


@pytest.mark.parametrize(
    ("fault", "errors"),
    [
        ({"outage": Outage.DROP}, {"base": "cannot_connect"}),
        ({"outage": Outage.ERROR}, {"base": "invalid_response"}),
        (
            {"broken": {"/action/tokenGet": Broken.HTML}},
            {"base": "invalid_response"},
        ),
        ({"password": "another"}, {"base": "invalid_auth"}),
    ],
)
async def test_user_error_and_second_try(
    hass: HomeAssistant,
    panel: FakePanel,
    user_input: dict[str, Any],
    fault: dict[str, Any],
    errors: dict[str, str],
) -> None:
    healthy = {name: getattr(panel, name) for name in fault}
    for name, value in fault.items():
        setattr(panel, name, value)
    flow = await _start(hass)

    result = await hass.config_entries.flow.async_configure(flow["flow_id"], user_input)

    assert result["errors"] == errors
    # The form keeps the input, except for the password.
    assert _suggested(result) == {
        key: value for key, value in user_input.items() if key != "password"
    }

    for name, value in healthy.items():
        setattr(panel, name, value)
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], user_input)
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_user_bad_host(
    hass: HomeAssistant, panel: FakePanel, user_input: dict[str, Any]
) -> None:
    flow = await _start(hass)

    result = await hass.config_entries.flow.async_configure(
        flow["flow_id"], user_input | {"host": "http://192.0.2.20"}
    )

    assert result["errors"] == {"host": "invalid_host"}
    assert panel.requests == []


async def test_same_panel_twice(
    hass: HomeAssistant, config_entry: MockConfigEntry, user_input: dict[str, Any]
) -> None:
    config_entry.add_to_hass(hass)
    flow = await _start(hass)

    result = await hass.config_entries.flow.async_configure(flow["flow_id"], user_input)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_second_panel_gets_its_own_instance(
    hass: HomeAssistant, config_entry: MockConfigEntry, user_input: dict[str, Any]
) -> None:
    """Otherwise the entities of both would have the same unique ids."""
    config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        config_entry, data={**config_entry.data, "host": "192.0.2.99"}
    )
    flow = await _start(hass)

    result = await hass.config_entries.flow.async_configure(flow["flow_id"], user_input)

    assert result["data"]["instance"] == "lupusec_2"


async def test_reauth(
    hass: HomeAssistant, config_entry: MockConfigEntry, panel: FakePanel
) -> None:
    config_entry.add_to_hass(hass)
    panel.password = "changed-password"
    flow = await config_entry.start_reauth_flow(hass)
    assert flow["step_id"] == "reauth_confirm"
    assert _suggested(flow) == {"username": panel.username}

    login = {"username": panel.username, "password": "still-wrong"}
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], login)
    assert result["errors"] == {"base": "invalid_auth"}

    login["password"] = "changed-password"
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], login)
    await hass.async_block_till_done()

    assert result["reason"] == "reauth_successful"
    assert config_entry.data["password"] == "changed-password"
    assert config_entry.data["instance"] == "lupusec"
    assert config_entry.state is ConfigEntryState.LOADED


async def test_reconfigure_keeps_an_omitted_password(
    hass: HomeAssistant,
    config_entry: MockConfigEntry,
    panel: FakePanel,
    user_input: dict[str, Any],
) -> None:
    config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        config_entry, data={**config_entry.data, "host": "192.0.2.99"}
    )
    flow = await config_entry.start_reconfigure_flow(hass)
    assert "password" not in _suggested(flow)
    del user_input["password"]

    panel.outage = Outage.DROP
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], user_input)
    assert result["errors"] == {"base": "cannot_connect"}

    panel.outage = None
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], user_input)
    await hass.async_block_till_done()

    assert result["reason"] == "reconfigure_successful"
    assert config_entry.data["host"] == "127.0.0.1"
    assert config_entry.data["password"] == panel.password
    assert config_entry.data["instance"] == "lupusec"


async def test_options(
    hass: HomeAssistant, config_entry: MockConfigEntry, panel: FakePanel
) -> None:
    config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(config_entry.entry_id)
    before = config_entry.runtime_data
    flow = await hass.config_entries.options.async_init(config_entry.entry_id)

    with pytest.raises(InvalidData):
        await hass.config_entries.options.async_configure(
            flow["flow_id"], {"scan_interval": 0}
        )
    await hass.config_entries.options.async_configure(
        flow["flow_id"], {"scan_interval": 10.0, "controls": ["light"]}
    )
    await hass.async_block_till_done()

    assert config_entry.options == {"scan_interval": 10, "controls": ["light"]}
    assert config_entry.runtime_data is not before
    assert config_entry.runtime_data.update_interval.total_seconds() == 10


def test_translations_have_the_same_keys() -> None:
    folder = Path(__file__).parent.parent / "custom_components/lupusec2ha/translations"

    def keys(node: Any, path: str = "") -> set[str]:
        if not isinstance(node, dict):
            assert node, path
            return {path}
        return {k for name, sub in node.items() for k in keys(sub, f"{path}/{name}")}

    english, german = (
        keys(json.loads((folder / f"{language}.json").read_text()))
        for language in ("en", "de")
    )
    assert english == german
