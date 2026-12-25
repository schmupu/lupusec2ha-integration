"""Tests of the API client against the fake panel."""

import asyncio
from collections.abc import AsyncIterator
import logging
import socket
import traceback

import aiohttp
from aiohttp import web
import pytest

from custom_components.lupusec2ha.api.client import LupusecClient
from custom_components.lupusec2ha.api.commands import Request
from custom_components.lupusec2ha.api.errors import (
    LupusecAuthError,
    LupusecCommandError,
    LupusecConnectionError,
    LupusecError,
    LupusecResponseError,
)

from .fake_panel import (
    CONTACT_ID,
    IR_ID,
    POWER_SWITCH_ID,
    THERMOSTAT_ID,
    Broken,
    FakePanel,
    Outage,
)

TOKEN = "/action/tokenGet"
PANEL = "/action/panelCondGet"
DEVICES = "/action/deviceListGet"
REMOTES = "/action/deviceListUPICGet"


class Clock:
    """A clock that only moves when told to."""

    now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(panel: FakePanel) -> Clock:
    clock = Clock()
    panel.clock = clock
    return clock


@pytest.fixture
async def session() -> AsyncIterator[aiohttp.ClientSession]:
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as session:
        yield session


@pytest.fixture
def client(
    panel: FakePanel, session: aiohttp.ClientSession, clock: Clock
) -> LupusecClient:
    return LupusecClient(
        session,
        "127.0.0.1",
        panel.port,
        panel.username,
        panel.password,
        timeout=0.5,
        clock=clock,
    )


async def test_reads_panel_with_one_token(
    client: LupusecClient, panel: FakePanel
) -> None:
    data = await client.async_get_panel()
    await client.async_get_panel()

    assert data["forms"]["pcondform1"] == {"mode": 0}
    assert panel.paths() == [TOKEN, PANEL, PANEL]


async def test_token_is_renewed_before_it_expires(
    client: LupusecClient, panel: FakePanel, clock: Clock
) -> None:
    await client.async_get_panel()
    clock.now += 60
    await client.async_get_panel()

    assert panel.paths() == [TOKEN, PANEL, TOKEN, PANEL]


async def test_token_lost_early_is_replaced_once(
    client: LupusecClient, panel: FakePanel
) -> None:
    await client.async_get_panel()
    panel.requests.clear()
    panel.unauthorized = 1

    await client.async_get_panel()

    assert panel.paths() == [PANEL, TOKEN, PANEL]


async def test_a_single_refused_token_request_is_repeated(
    client: LupusecClient, panel: FakePanel
) -> None:
    panel.token_unauthorized = 1

    await client.async_get_panel()

    assert panel.paths() == [TOKEN, TOKEN, PANEL]


async def test_wrong_password(client: LupusecClient, panel: FakePanel) -> None:
    panel.password = "something-else"

    with pytest.raises(LupusecAuthError):
        await client.async_get_panel()

    assert panel.paths() == [TOKEN, TOKEN]


async def test_refused_again_with_a_new_token(
    client: LupusecClient, panel: FakePanel
) -> None:
    panel.unauthorized = 2

    with pytest.raises(LupusecAuthError):
        await client.async_get_panel()


async def test_requests_never_overlap(client: LupusecClient, panel: FakePanel) -> None:
    panel.delays[PANEL] = 0.02

    await asyncio.gather(*(client.async_get_panel() for _ in range(4)))

    assert panel.paths().count(PANEL) == 4
    assert panel.peak == 1


async def test_merges_the_device_lists(client: LupusecClient, panel: FakePanel) -> None:
    rows = await client.async_get_rows()

    assert set(rows) == {row["id"] for row in panel.sensors} | {IR_ID}
    plug = rows[POWER_SWITCH_ID]
    assert plug["area"] == 1  # only in the sensor list
    assert "PSM_POWER" in plug["status"]  # only in the power switch list


async def test_control_characters(client: LupusecClient, panel: FakePanel) -> None:
    panel.control_chars = True

    assert (await client.async_get_rows())[CONTACT_ID]["name"] == "Test Contact"


@pytest.mark.parametrize("broken", list(Broken))
@pytest.mark.parametrize("path", [PANEL, DEVICES])
async def test_unusable_answers_are_errors(
    client: LupusecClient, panel: FakePanel, path: str, broken: Broken
) -> None:
    panel.broken[path] = broken

    read = client.async_get_panel if path == PANEL else client.async_get_rows
    with pytest.raises(LupusecResponseError):
        await read()


async def test_a_garbled_optional_list_repeats_the_last_one(
    client: LupusecClient, panel: FakePanel
) -> None:
    panel.broken[REMOTES] = Broken.HTML
    assert IR_ID not in await client.async_get_rows()

    panel.broken.clear()
    assert IR_ID in await client.async_get_rows()

    panel.broken[REMOTES] = Broken.TRUNCATED
    assert IR_ID in await client.async_get_rows()

    # Readable without the list: the panel has no such devices.
    panel.broken[REMOTES] = Broken.INCOMPLETE
    assert IR_ID not in await client.async_get_rows()


@pytest.mark.parametrize(
    ("outage", "error"),
    [
        (Outage.DROP, LupusecConnectionError),
        (Outage.ERROR, LupusecResponseError),
    ],
)
async def test_outage(
    client: LupusecClient, panel: FakePanel, outage: Outage, error: type[LupusecError]
) -> None:
    panel.outage = outage
    with pytest.raises(error):
        await client.async_get_panel()

    panel.outage = None
    await client.async_get_panel()


async def test_timeout(client: LupusecClient, panel: FakePanel) -> None:
    panel.delays[PANEL] = 5
    with pytest.raises(LupusecConnectionError, match="Timeout"):
        await client.async_get_panel()

    # The next caller is not blocked by it.
    panel.delays.clear()
    await client.async_get_panel()


async def test_nothing_listens(
    session: aiohttp.ClientSession, socket_enabled: None
) -> None:
    with socket.socket() as unused:
        unused.bind(("127.0.0.1", 0))
        client = LupusecClient(
            session, "127.0.0.1", unused.getsockname()[1], "test-user", "test-password"
        )
        with pytest.raises(LupusecConnectionError):
            await client.async_get_panel()


async def test_redirects_are_not_followed(
    session: aiohttp.ClientSession, panel: FakePanel
) -> None:
    async def redirect(request: web.Request) -> web.StreamResponse:
        return web.Response(status=302, headers={"Location": f"{panel.url}{TOKEN}"})

    app = web.Application()
    app.router.add_route("*", "/{tail:.*}", redirect)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "127.0.0.1", 0).start()
    client = LupusecClient(
        session, "127.0.0.1", runner.addresses[0][1], "test-user", "test-password"
    )
    try:
        with pytest.raises(LupusecResponseError, match="302"):
            await client.async_get_panel()
    finally:
        await runner.cleanup()

    assert panel.requests == []


async def test_thermostat_form(client: LupusecClient) -> None:
    form = await client.async_get_thermostat_form(THERMOSTAT_ID)
    assert form is not None
    assert form["thermo_offset"] == "-10"

    assert await client.async_get_thermostat_form("ZS:00ffffff") is None


async def test_nuki_bridge(client: LupusecClient, panel: FakePanel) -> None:
    assert await client.async_nuki_bridge_reachable() is True

    with socket.socket() as unused:
        unused.bind(("127.0.0.1", 0))
        panel.nuki_url = f"http://127.0.0.1:{unused.getsockname()[1]}"
        assert await client.async_nuki_bridge_reachable() is False

    for unusable in ("", "  ", "http://", "127.0.0.1:port"):
        panel.nuki_url = unusable
        assert await client.async_nuki_bridge_reachable() is None


@pytest.mark.parametrize(
    ("https", "port", "url"),
    [
        (False, 80, "http://192.0.2.20"),
        (True, 443, "https://192.0.2.20"),
        (True, 8443, "https://192.0.2.20:8443"),
    ],
)
async def test_url(
    session: aiohttp.ClientSession, https: bool, port: int, url: str
) -> None:
    client = LupusecClient(session, "192.0.2.20", port, "u", "p", https=https)

    assert client.url == url


@pytest.mark.parametrize("host", ["http://192.0.2.20", "192.0.2.20/action", "a b", ""])
async def test_bad_host(session: aiohttp.ClientSession, host: str) -> None:
    with pytest.raises(ValueError):  # noqa: PT011
        LupusecClient(session, host, 80, "u", "p")


async def test_errors_hold_no_secrets(
    client: LupusecClient, panel: FakePanel, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    texts = []
    for fault in ("html", "drop", "auth"):
        panel.broken = {"/action/nukiGet": Broken.TRUNCATED} if fault == "html" else {}
        panel.outage = Outage.DROP if fault == "drop" else None
        panel.unauthorized = 2 if fault == "auth" else 0
        with pytest.raises(LupusecError) as error:
            await client.async_nuki_bridge_reachable()
        texts.append("".join(traceback.format_exception(error.value)))
    log = caplog.text + "".join(texts)
    assert "no usable JSON" in log

    # The second is the start of the Basic Auth header.
    for secret in (panel.password, "dGVzdC11c2Vy", "fake-token", "invented"):
        assert secret not in log


EXECUTE = "/action/haExecutePost"
SWITCH_ON = Request(EXECUTE, {"exec": "a=1&z=3&sw=on&pd="})


async def test_command_runs_next_to_a_read(
    client: LupusecClient, panel: FakePanel
) -> None:
    await client.async_get_panel()
    panel.delays[EXECUTE] = 0.2
    command = asyncio.create_task(client.async_command(SWITCH_ON, 10))
    await asyncio.sleep(0.05)
    await client.async_get_rows()
    assert not command.done()
    await command

    assert panel.paths().count(TOKEN) == 1


async def test_command_connections_are_limited(
    client: LupusecClient, panel: FakePanel
) -> None:
    panel.delays[EXECUTE] = 0.1
    await asyncio.gather(*(client.async_command(SWITCH_ON, 10) for _ in range(6)))

    assert panel.peak == 4


async def test_command_that_waited_too_long(
    client: LupusecClient, panel: FakePanel
) -> None:
    panel.delays[EXECUTE] = 0.2
    running = [asyncio.create_task(client.async_command(SWITCH_ON, 1)) for _ in "1234"]
    await asyncio.sleep(0.05)
    for wait in (0.05, 0):
        with pytest.raises(LupusecCommandError):
            await client.async_command(SWITCH_ON, wait)
    await asyncio.gather(*running)

    assert panel.paths().count(EXECUTE) == 4


async def test_command_is_repeated_once_after_a_lost_connection(
    client: LupusecClient, panel: FakePanel
) -> None:
    panel.drops[EXECUTE] = 1
    await client.async_command(SWITCH_ON, 1)
    assert panel.paths().count(EXECUTE) == 2

    panel.drops[EXECUTE] = 2
    with pytest.raises(LupusecConnectionError):
        await client.async_command(SWITCH_ON, 1)


async def test_command_refused_and_failed(
    client: LupusecClient, panel: FakePanel
) -> None:
    panel.unauthorized = 1
    await client.async_command(SWITCH_ON, 1)
    assert panel.paths() == [TOKEN, EXECUTE, TOKEN, EXECUTE]

    panel.read_only = True
    with pytest.raises(LupusecAuthError):
        await client.async_command(SWITCH_ON, 1)
    panel.outage = Outage.ERROR
    with pytest.raises(LupusecResponseError):
        await client.async_command(SWITCH_ON, 1)


async def test_answer_to_a_command_is_logged(
    client: LupusecClient, panel: FakePanel, caplog: pytest.LogCaptureFixture
) -> None:
    """The panel may refuse a command with HTTP 200; the log has to show it."""
    caplog.set_level(logging.DEBUG, "custom_components.lupusec2ha")
    path = "/action/deviceDoUPICPost"
    await client.async_command(Request(path, {"id": IR_ID, "mode": "17"}), 10)
    await client.async_command(Request(path, {"id": IR_ID, "mode": "99"}), 10)
    panel.broken = {path: Broken.HTML}
    await client.async_command(Request(path, {"id": IR_ID, "mode": "17"}), 10)

    ours = [r.message for r in caplog.records if r.name.startswith("custom_comp")]
    assert ours == [
        f"{path}: HTTP 200, result=1, message='None'",
        f"{path}: HTTP 200, result=0, message='None'",
        f"{path}: HTTP 200, no JSON object, 39 characters",
    ]
