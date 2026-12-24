"""Tests of the fake panel itself."""

import asyncio
from collections.abc import AsyncIterator
import json
from typing import Any

from aiohttp import ClientError, ClientSession, encode_basic_auth
import pytest

from .fake_panel import (
    HUE_ID,
    IR_ID,
    NUKI_ID,
    POWER_SWITCH_ID,
    SHUTTER_ID,
    THERMOSTAT_ID,
    Broken,
    FakePanel,
    Outage,
)


@pytest.fixture(autouse=True)
def _allow_sockets(socket_enabled: None) -> None:
    """The fake panel listens on the loopback interface."""


class Clock:
    """A clock the test moves by hand."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class Caller:
    """Just enough of a client to talk to the fake panel."""

    def __init__(self, panel: FakePanel, session: ClientSession) -> None:
        self.panel = panel
        self.session = session
        self.auth = encode_basic_auth(panel.username, panel.password)
        self.token = ""

    async def call(
        self,
        path: str,
        form: dict[str, Any] | None = None,
        *,
        method: str | None = None,
    ) -> tuple[int, str]:
        headers = {"Authorization": self.auth}
        if self.token:
            headers["X-Token"] = self.token
        async with self.session.request(
            method or ("GET" if form is None else "POST"),
            f"{self.panel.url}/action/{path}",
            data=form,
            headers=headers,
        ) as response:
            return response.status, await response.text()

    async def json(
        self, path: str, form: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        status, text = await self.call(path, form)
        assert status == 200, (path, status, text)
        data: dict[str, Any] = json.loads(text)
        return data

    async def login(self) -> None:
        self.token = ""
        self.token = (await self.json("tokenGet"))["message"]

    async def row(self, device_id: str) -> dict[str, Any]:
        rows: list[dict[str, Any]] = (await self.json("deviceListGet"))["senrows"]
        return next(r for r in rows if r["id"] == device_id)


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
async def panel(clock: Clock) -> AsyncIterator[FakePanel]:
    async with FakePanel(clock=clock) as fake:
        yield fake


@pytest.fixture
async def client(panel: FakePanel) -> AsyncIterator[Caller]:
    async with ClientSession() as session:
        caller = Caller(panel, session)
        await caller.login()
        yield caller


async def test_reads(client: Caller) -> None:
    assert (await client.json("panelCondGet"))["forms"]["pcondform1"] == {"mode": 0}
    assert len((await client.json("deviceListGet"))["senrows"]) == 7
    assert (await client.json("deviceListPSSGet"))["pssrows"][0][
        "id"
    ] == POWER_SWITCH_ID
    assert (await client.json("deviceListUPICGet"))["upicrows"][0]["id"] == IR_ID
    assert (await client.json("nukiGet"))["forms"]["nukiform"]["url1"].startswith(
        "192.0.2."
    )
    form = await client.json("deviceEditThermoGet", {"id": THERMOSTAT_ID})
    assert form["forms"]["thermoform"]["thermo_offset"] == "-10"


async def test_answer_uses_tabs_and_crlf(client: Caller) -> None:
    _, text = await client.call("panelCondGet")

    assert '\r\n\t"updates"' in text


async def test_wrong_password(client: Caller) -> None:
    client.auth = encode_basic_auth(client.panel.username, "wrong")

    assert (await client.call("tokenGet"))[0] == 401
    assert (await client.call("panelCondGet"))[0] == 401


async def test_token_is_required(client: Caller) -> None:
    client.token = ""

    assert (await client.call("panelCondGet"))[0] == 401
    assert (await client.call("panelCondPost", {"area": 1, "mode": 1}))[0] == 401
    assert client.panel.modes[1] == 0


async def test_token_expires_after_60_seconds(client: Caller, clock: Clock) -> None:
    clock.now += 60
    assert (await client.call("panelCondGet"))[0] == 200
    clock.now += 0.1
    assert (await client.call("panelCondGet"))[0] == 401

    await client.login()

    assert (await client.call("panelCondGet"))[0] == 200


async def test_injected_401(client: Caller) -> None:
    client.panel.unauthorized = 1
    client.panel.token_unauthorized = 1

    assert (await client.call("panelCondGet"))[0] == 401
    assert (await client.call("panelCondGet"))[0] == 200
    assert (await client.call("tokenGet"))[0] == 401
    assert (await client.call("tokenGet"))[0] == 200


async def test_wrong_method_path_and_encoding(client: Caller) -> None:
    assert (await client.call("panelCondPost"))[0] == 405
    assert (await client.call("nope"))[0] == 404
    async with client.session.post(
        f"{client.panel.url}/action/panelCondPost",
        json={"area": 1, "mode": 1},
        headers={"Authorization": client.auth, "X-Token": client.token},
    ) as response:
        assert response.status == 415


async def test_outage_with_error(client: Caller) -> None:
    client.panel.outage = Outage.ERROR

    assert (await client.call("panelCondGet"))[0] == 500


async def test_outage_with_dropped_connection(client: Caller) -> None:
    client.panel.outage = Outage.DROP

    with pytest.raises(ClientError):
        await client.call("panelCondGet")


async def test_delay(client: Caller) -> None:
    client.panel.delays["/action/panelCondGet"] = 0.2

    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.05):
            await client.call("panelCondGet")


@pytest.mark.parametrize("broken", [Broken.TRUNCATED, Broken.HTML])
async def test_answer_that_is_not_json(client: Caller, broken: Broken) -> None:
    client.panel.broken["/action/deviceListGet"] = broken

    status, text = await client.call("deviceListGet")

    assert status == 200
    with pytest.raises(json.JSONDecodeError):
        json.loads(text)


async def test_incomplete_answer(client: Caller) -> None:
    client.panel.broken["/action/deviceListGet"] = Broken.INCOMPLETE

    assert "senrows" not in await client.json("deviceListGet")


async def test_control_characters(client: Caller) -> None:
    client.panel.control_chars = True

    _, text = await client.call("deviceListGet")

    with pytest.raises(json.JSONDecodeError):
        json.loads(text)
    # Removing them the way the add-on does makes the answer readable.
    cleaned = text.translate({10: None, 13: None, 12: None, 9: " "})
    assert json.loads(cleaned)["senrows"][0]["name"] == "Test Contact"


async def test_switch(client: Caller) -> None:
    await client.json("haExecutePost", {"exec": "a=1&z=3&sw=on&pd="})

    assert (await client.row(POWER_SWITCH_ID))["status_ex"] == 1
    status = (await client.json("deviceListPSSGet"))["pssrows"][0]["status"]
    assert "{WEB_MSG_PSS_ON}" in status


async def test_dimmer_color_and_shutter(client: Caller) -> None:
    await client.json("deviceSwitchDimmerPost", {"id": HUE_ID, "level": 40})
    await client.json(
        "haExecutePost", {"exec": "a=1&z=4&dimmer=on&hue=127,254,-1,-1,-1&pd="}
    )
    await client.json("haExecutePost", {"exec": "a=1&z=5&shutter=off"})

    lamp = await client.row(HUE_ID)
    assert (lamp["level"], lamp["hue"], lamp["sat"]) == (40, 127, 254)
    assert "ctemp" not in lamp
    assert (await client.row(SHUTTER_ID))["level"] == 0


async def test_thermostat(client: Caller) -> None:
    for form in (
        {"act": "t_setpoint", "thermo_setpoint": 2150},
        {"act": "t_schd_setting", "thermo_schd_setting": 1},
        {"act": "t_offset", "thermo_offset": 15},
    ):
        answer = await client.json(
            "deviceEditThermoPost", {"id": THERMOSTAT_ID, **form}
        )
        assert answer == {"result": 1}

    status = (await client.row(THERMOSTAT_ID))["status"]
    assert "{WEB_MSG_TRV_SETPOINT} 21.5 {WEB_MSG_TRV_AUTO}" in status
    assert client.panel.thermo_offsets[THERMOSTAT_ID] == 15

    await client.json(
        "deviceEditThermoPost",
        {"id": THERMOSTAT_ID, "act": "t_mode", "thermo_mode": 0},
    )
    assert "{WEB_MSG_TRV_OFF}" in (await client.row(THERMOSTAT_ID))["status"]


async def test_nuki_needs_retries(client: Caller) -> None:
    client.panel.nuki_failures = 2
    form = {"id": NUKI_ID, "action": 1}

    results = [(await client.json("nukiCmd", form))["result"] for _ in range(3)]

    assert results == [0, 0, 1]
    assert (await client.row(NUKI_ID))["nuki"] == 3


async def test_state_changes_late(client: Caller, clock: Clock) -> None:
    client.panel.state_delay = 2

    await client.json("panelCondPost", {"area": 1, "mode": 1})

    assert (await client.json("panelCondGet"))["forms"]["pcondform1"]["mode"] == 0
    clock.now += 2
    assert (await client.json("panelCondGet"))["forms"]["pcondform1"]["mode"] == 1


async def test_ir_button(client: Caller) -> None:
    assert await client.json("deviceDoUPICPost", {"id": IR_ID, "mode": 17}) == {
        "result": 1
    }


async def test_request_log(client: Caller) -> None:
    await client.json("panelCondPost", {"area": 2, "mode": 0})

    last = client.panel.requests[-1]
    assert (last.method, last.path, last.status) == (
        "POST",
        "/action/panelCondPost",
        200,
    )
    assert last.form == {"area": "2", "mode": "0"}
    assert last.token == client.token
    assert client.panel.paths()[0] == "/action/tokenGet"
