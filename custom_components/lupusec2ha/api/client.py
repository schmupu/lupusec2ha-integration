"""Access to the web interface of a Lupusec panel."""

import asyncio
import base64
from collections.abc import Callable
from http import HTTPStatus
import logging
import time
from typing import Any, Final

import aiohttp
from yarl import URL

from .commands import Request
from .errors import (
    LupusecAuthError,
    LupusecCommandError,
    LupusecConnectionError,
    LupusecResponseError,
)
from .models import RawRow
from .parse import parse_json

TIMEOUT: Final = 5.0
"""The panel answers within a fraction of a second; this finds a dead one soon."""
COMMAND_TIMEOUT: Final = 15.0
"""The panel answers a command only when it has carried it out."""
COMMAND_MAX_WAIT: Final = 10.0
"""A command that could not start by then is dropped: better none than a late one."""
COMMAND_CONNECTIONS: Final = 4
TOKEN_TTL: Final = 60.0
BRIDGE_TIMEOUT: Final = 2.0

_LOGGER = logging.getLogger(__name__)

_REFUSED: Final = (HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN)


class LupusecClient:
    """Reads from the panel, strictly one request at a time, and sends commands.

    Commands run next to the reads, so that a slow one holds up nothing else. The
    caller sends the commands of one device one after the other.

    The session must accept the panel's self-signed certificate and should not keep
    cookies. The caller owns and closes it.
    """

    def __init__(  # noqa: PLR0913
        self,
        session: aiohttp.ClientSession,
        host: str,
        port: int,
        username: str,
        password: str,
        *,
        https: bool = False,
        timeout: float = TIMEOUT,
        command_timeout: float = COMMAND_TIMEOUT,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Initialize without any request. Raises ``ValueError`` for a bad host."""
        self._session = session
        self._base = URL.build(
            scheme="https" if https else "http", host=host, port=port
        )
        login = base64.b64encode(f"{username}:{password}".encode()).decode()
        self._auth = f"Basic {login}"
        self._timeout = aiohttp.ClientTimeout(total=timeout)
        self._command_timeout = aiohttp.ClientTimeout(total=command_timeout)
        self._clock = clock
        self._lock = asyncio.Lock()
        self._token_lock = asyncio.Lock()
        self._command_slots = asyncio.Semaphore(COMMAND_CONNECTIONS)
        self._token: str | None = None
        self._token_time = 0.0
        self._last_rows: dict[str, list[RawRow]] = {}

    @property
    def url(self) -> str:
        """Address of the web interface, without a standard port."""
        return str(self._base.origin())

    # ---- read endpoints ---------------------------------------------------------

    async def async_get_panel(self) -> dict[str, Any]:
        """State of the panel."""
        path = "/action/panelCondGet"
        data = await self._get(path)
        if not isinstance(data.get("updates"), dict) and not isinstance(
            data.get("forms"), dict
        ):
            raise LupusecResponseError(f"{path} returned no panel state")
        return data

    async def async_get_rows(self) -> dict[str, RawRow]:
        """Sensors, power switches and IR remotes by panel id.

        An answer without the sensor list is an error, not an empty system: otherwise
        all devices would look removed. A device in several lists is merged.
        """
        path = "/action/deviceListGet"
        sensors = _rows(await self._get(path), "senrows")
        if sensors is None:
            raise LupusecResponseError(f"{path} returned no device list")
        rows: dict[str, RawRow] = {}
        for row in (
            *sensors,
            *await self._get_optional_rows("/action/deviceListPSSGet", "pssrows"),
            *await self._get_optional_rows("/action/deviceListUPICGet", "upicrows"),
        ):
            if panel_id := _panel_id(row):
                rows[panel_id] = rows.get(panel_id, {}) | row
        return rows

    async def async_get_thermostat_form(self, panel_id: str) -> RawRow | None:
        """Edit form of a thermostat; it holds the temperature offset."""
        data = await self._post("/action/deviceEditThermoGet", {"id": panel_id})
        forms = data.get("forms")
        form = forms.get("thermoform") if isinstance(forms, dict) else None
        return form if isinstance(form, dict) else None

    async def async_nuki_bridge_reachable(self) -> bool | None:
        """Whether the Nuki bridge of the panel answers; ``None`` if there is none.

        The panel reports no signal for a Nuki, so the bridge address is read from
        the panel and tried with a TCP connect.
        """
        data = await self._get("/action/nukiGet")
        forms = data.get("forms")
        form = forms.get("nukiform") if isinstance(forms, dict) else None
        address = form.get("url1") if isinstance(form, dict) else None
        if not isinstance(address, str) or not (address := address.strip()):
            return None
        if not address.startswith(("http://", "https://")):
            address = f"http://{address}"
        try:
            url = URL(address)
            host, port = url.host, url.port
        except ValueError:
            return None
        if not host or not port:
            return None
        return await _probe(host, port)

    # ---- commands ---------------------------------------------------------------

    async def async_command(
        self, request: Request, max_wait: float, answer_within: float | None = None
    ) -> object:
        """Carry out a command. It must do no harm when it arrives twice.

        Returns the panel's result code, usually 1 if it worked.
        """
        path = request.path
        if max_wait <= 0:
            raise LupusecCommandError(f"{path} waited too long")
        try:
            async with asyncio.timeout(max_wait):
                await self._command_slots.acquire()
        except TimeoutError as err:
            raise LupusecCommandError(f"{path} waited too long") from err
        try:
            status, text = await self._send_with_token(
                "POST",
                path,
                request.form,
                command=aiohttp.ClientTimeout(total=answer_within)
                if answer_within
                else self._command_timeout,
            )
        finally:
            self._command_slots.release()
        if status in _REFUSED:
            raise LupusecAuthError(f"HTTP {status} for {path}")
        if status >= HTTPStatus.BAD_REQUEST:
            raise LupusecResponseError(f"HTTP {status} for {path}")
        # What a refusal looks like is not known for every command, so it is up to the
        # caller to judge the answer.
        result, summary = _summary(text)
        _LOGGER.debug("%s: HTTP %s, %s", path, status, summary)
        return result

    # ---- requests ---------------------------------------------------------------

    async def _get_optional_rows(self, path: str, key: str) -> list[RawRow]:
        """A list some panels may not have. A garbled answer repeats the last one."""
        try:
            rows = _rows(await self._get(path), key) or []
        except LupusecResponseError:
            return self._last_rows.get(path, [])
        self._last_rows[path] = rows
        return rows

    async def _get(self, path: str) -> dict[str, Any]:
        return await self._request("GET", path)

    async def _post(self, path: str, form: dict[str, str]) -> dict[str, Any]:
        return await self._request("POST", path, form)

    async def _request(
        self, method: str, path: str, form: dict[str, str] | None = None
    ) -> dict[str, Any]:
        async with self._lock:
            status, text = await self._send_with_token(method, path, form)
        return _decode(path, status, text)

    async def _send_with_token(
        self,
        method: str,
        path: str,
        form: dict[str, str] | None,
        *,
        command: aiohttp.ClientTimeout | None = None,
    ) -> tuple[int, str]:
        token = await self._get_token()
        answer = await self._send(method, path, token, form, command=command)
        if answer[0] in _REFUSED:
            # A token can become invalid early, e.g. by another login.
            if self._token == token:
                self._token = None
            token = await self._get_token()
            answer = await self._send(method, path, token, form, command=command)
        return answer

    async def _get_token(self) -> str:
        """Reads and commands share the token; only one asks for a new one."""
        async with self._token_lock:
            return await self._get_token_locked()

    async def _get_token_locked(self) -> str:
        if self._token and self._clock() - self._token_time < TOKEN_TTL:
            return self._token
        path = "/action/tokenGet"
        status, text = await self._send("GET", path)
        if status in _REFUSED:
            # The panel now and then refuses this by mistake; the next try works.
            status, text = await self._send("GET", path)
        token = _decode(path, status, text).get("message")
        if not isinstance(token, str) or not token:
            raise LupusecResponseError(f"{path} returned no token")
        self._token = token
        self._token_time = self._clock()
        return token

    async def _send(
        self,
        method: str,
        path: str,
        token: str | None = None,
        form: dict[str, str] | None = None,
        *,
        command: aiohttp.ClientTimeout | None = None,
    ) -> tuple[int, str]:
        try:
            return await self._send_once(method, path, token, form, command=command)
        except aiohttp.ClientConnectorError as err:
            raise _connection_error(path, err) from err
        except (aiohttp.ClientError, OSError) as err:
            if not command or isinstance(err, TimeoutError):
                raise _connection_error(path, err) from err
        # Typically an idle connection the panel closed just as it was used again.
        # aiohttp repeats only GET requests by itself.
        try:
            return await self._send_once(method, path, token, form, command=command)
        except (aiohttp.ClientError, OSError) as err:
            raise _connection_error(path, err) from err

    async def _send_once(
        self,
        method: str,
        path: str,
        token: str | None,
        form: dict[str, str] | None,
        *,
        command: aiohttp.ClientTimeout | None,
    ) -> tuple[int, str]:
        headers = {"Authorization": self._auth}
        if token:
            headers["X-Token"] = token
        async with self._session.request(
            method,
            self._base.with_path(path),
            headers=headers,
            data=form,
            timeout=command or self._timeout,
            # Never hand the login on to another address.
            allow_redirects=False,
        ) as response:
            body = await response.read()
        return response.status, body.decode(errors="replace")


def _connection_error(path: str, err: Exception) -> LupusecConnectionError:
    if isinstance(err, TimeoutError):
        return LupusecConnectionError(f"Timeout for {path}")
    message = f"{path} failed: {type(err).__name__}"
    # The address stays out: it is part of aiohttp's own text.
    if isinstance(err, aiohttp.ClientConnectorError):
        cause = err.os_error
        reason = getattr(cause, "reason", None) or type(cause).__name__
        message += f" ({reason})"
    return LupusecConnectionError(message)


def _decode(path: str, status: int, text: str) -> dict[str, Any]:
    if status in _REFUSED:
        raise LupusecAuthError(f"HTTP {status} for {path}")
    if status != HTTPStatus.OK:
        raise LupusecResponseError(f"HTTP {status} for {path}")
    try:
        data = parse_json(text)
    except ValueError:
        # Not chained: the parser's error holds the whole answer.
        data = None
    if not isinstance(data, dict):
        raise LupusecResponseError(f"{path} returned no usable JSON")
    return data


def _summary(text: str) -> tuple[object, str]:
    """Result code of the answer to a command, and the answer for the log."""
    try:
        data = parse_json(text)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        return None, f"no JSON object, {len(text)} characters"
    result = data.get("result")
    return result, f"result={result!r}, message={str(data.get('message'))[:100]!r}"


def _rows(data: dict[str, Any], key: str) -> list[RawRow] | None:
    rows = data.get(key)
    if not isinstance(rows, list):
        return None
    return [row for row in rows if isinstance(row, dict)]


def _panel_id(row: RawRow) -> str:
    panel_id = row.get("id")
    if panel_id is None:
        panel_id = row.get("sid")
    return "" if panel_id is None else str(panel_id)


async def _probe(host: str, port: int) -> bool:
    try:
        async with asyncio.timeout(BRIDGE_TIMEOUT):
            _, writer = await asyncio.open_connection(host, port)
    except OSError:  # includes TimeoutError
        return False
    writer.close()
    return True
