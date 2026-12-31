"""A stand-in for the web interface of a Lupusec panel, with invented data.

Paths, field names and response shapes follow the client of the add-on
(schmupu/lupusec2ha). All devices, names and ids are made up.
"""

import asyncio
from collections.abc import Callable
import copy
from dataclasses import dataclass
from enum import StrEnum
import json
import re
from ssl import SSLContext
import time
from types import TracebackType
from typing import Any, Self
from urllib.parse import parse_qsl

from aiohttp import encode_basic_auth, web

type Row = dict[str, Any]

READ_PATHS = (
    "/action/tokenGet",
    "/action/panelCondGet",
    "/action/deviceListGet",
    "/action/deviceListPSSGet",
    "/action/deviceListUPICGet",
    "/action/nukiGet",
)
COMMAND_PATHS = (
    "/action/haExecutePost",
    "/action/deviceSwitchDimmerPost",
    "/action/deviceEditThermoPost",
    "/action/nukiCmd",
    "/action/deviceDoUPICPost",
    "/action/panelCondPost",
)
# Reading an edit form is a POST as well.
POST_PATHS = ("/action/deviceEditThermoGet", *COMMAND_PATHS)

CONTACT_ID = "RF:00aa0001"
ROOM_SENSOR_ID = "ZS:00aa0002"
POWER_SWITCH_ID = "ZS:00aa0003"
HUE_ID = "ZS:00aa0004"
SHUTTER_ID = "ZS:00aa0005"
THERMOSTAT_ID = "ZS:00aa0006"
NUKI_ID = "NK:00aa0007"
IR_ID = "ZS:00aa0008"

_OK_FLAGS: Row = {"battery_ok": "1", "tamper_ok": "1", "cond_ok": "1"}


def _row(device_id: str, kind: int, name: str, zone: int, **extra: Any) -> Row:
    return {
        "id": device_id,
        "type": kind,
        "name": name,
        "area": 1,
        "zone": zone,
        "rssi": "{WEB_MSG_RSSI}\t7",
        **_OK_FLAGS,
        **extra,
    }


def default_sensors() -> list[Row]:
    """Rows of deviceListGet."""
    return [
        _row(
            CONTACT_ID,
            4,
            "Test Contact",
            1,
            status="{WEB_MSG_DC_CLOSE}",
            status_ex="0",
            alarm_status="",
        ),
        _row(
            ROOM_SENSOR_ID,
            54,
            "Test Room Sensor",
            2,
            status="{WEB_MSG_TS_DEGREE}\t19.50 {WEB_MSG_RH_HUMIDITY}\t40",
        ),
        _row(POWER_SWITCH_ID, 48, "Test Plug", 3, status_ex=0, status=""),
        _row(HUE_ID, 74, "Test Lamp", 4, status="{WEB_MSG_DIMMER_OFF}", level=0),
        _row(SHUTTER_ID, 76, "Test Shutter", 5, level=-1),
        _row(
            THERMOSTAT_ID,
            79,
            "Test Thermostat",
            6,
            status=(
                "{WEB_MSG_TS_DEGREE} 19.00 {WEB_MSG_TRV_VALVE} 0 "
                "{WEB_MSG_TRV_SETPOINT} 18 {WEB_MSG_TRV_MANUAL}"
            ),
        ),
        _row(NUKI_ID, 57, "Test Lock", 7, nuki=1, status="LOCKED"),
    ]


def default_power_switches() -> list[Row]:
    """Rows of deviceListPSSGet."""
    return [
        {
            "id": POWER_SWITCH_ID,
            "type": 48,
            "name": "Test Plug",
            "status": (
                "{WEB_MSG_PSS_OFF} {WEB_MSG_PSM_POWER} 0.0 "
                "{WEB_MSG_POWER_METER_ENERGY} 1.00"
            ),
            "level": -1,
        }
    ]


def default_ir_devices() -> list[Row]:
    """Rows of deviceListUPICGet."""
    return [
        _row(
            IR_ID,
            52,
            "Test Remote",
            8,
            appliance_1="Test Appliance",
            mode_name_17="Power",
            mode_name_18="",
        )
    ]


class Broken(StrEnum):
    """Ways an answer can be unusable."""

    TRUNCATED = "truncated"
    HTML = "html"
    # Valid JSON without the expected content.
    INCOMPLETE = "incomplete"


class Outage(StrEnum):
    """Ways the panel can be down."""

    ERROR = "error"  # every request is answered with HTTP 500
    DROP = "drop"  # the connection is closed without an answer


@dataclass
class LoggedRequest:
    """One request as the panel received it."""

    method: str
    path: str
    form: dict[str, str]
    token: str | None
    at: float
    status: int | None = None


class FakePanel:
    """The panel's state, its faults and its HTTP server."""

    def __init__(
        self,
        username: str = "test-user",
        password: str = "test-password",
        *,
        clock: Callable[[], float] = time.monotonic,
        token_ttl: float = 60.0,
        tls: SSLContext | None = None,
    ) -> None:
        """Initialize a healthy panel with the default devices."""
        self.username = username
        self.password = password
        self.clock = clock
        self.token_ttl = token_ttl
        self._tls = tls

        self.sensors = default_sensors()
        self.power_switches = default_power_switches()
        self.ir_devices = default_ir_devices()
        self.thermo_offsets: dict[str, int] = {THERMOSTAT_ID: -10}
        self.modes: dict[int, int] = {1: 0, 2: 0}
        self.alarm_ex = 0  # area with an alarm
        self.nuki_url = "192.0.2.10:8080"

        # Faults
        self.delays: dict[str, float] = {}
        self.unauthorized = 0  # next N requests other than tokenGet get 401
        self.token_unauthorized = 0  # next N token requests get 401
        self.outage: Outage | None = None
        self.broken: dict[str, Broken] = {}
        self.read_only = False  # commands get 403, like for a user without rights
        self.drops: dict[str, int] = {}  # next N requests lose their connection
        self.control_chars = False
        self.nuki_failures = 0  # next N Nuki commands are answered with result 0
        self.arming_ignored = False  # accepted, but the mode stays
        self.state_delay = 0.0  # seconds until a command changes the state

        self.requests: list[LoggedRequest] = []
        self.peak = 0  # most requests ever handled at the same time
        self._active = 0
        self._tokens: dict[str, float] = {}
        self._token_count = 0
        self._pending: list[tuple[float, Callable[[], None]]] = []
        self._runner: web.AppRunner | None = None
        self.port = 0

    # ---- server -----------------------------------------------------------------

    @property
    def url(self) -> str:
        """Base URL of the running server."""
        return f"http://127.0.0.1:{self.port}"

    async def __aenter__(self) -> Self:
        """Listen on a free port of the loopback interface."""
        app = web.Application()
        app.router.add_route("*", "/{tail:.*}", self._handle)
        self._runner = web.AppRunner(
            app, shutdown_timeout=0.1, handler_cancellation=True
        )
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", 0, ssl_context=self._tls)
        await site.start()
        self.port = self._runner.addresses[0][1]
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Stop the server."""
        assert self._runner is not None
        await self._runner.cleanup()

    def paths(self) -> list[str]:
        """Paths of all requests, in the order they arrived."""
        return [request.path for request in self.requests]

    async def _handle(self, request: web.Request) -> web.StreamResponse:
        self._active += 1
        self.peak = max(self.peak, self._active)
        try:
            return await self._handle_one(request)
        finally:
            self._active -= 1

    async def _handle_one(self, request: web.Request) -> web.StreamResponse:
        body = await request.text()
        entry = LoggedRequest(
            method=request.method,
            path=request.path,
            form=dict(parse_qsl(body, keep_blank_values=True)),
            token=request.headers.get("X-Token"),
            at=self.clock(),
        )
        self.requests.append(entry)
        if delay := self.delays.get(request.path):
            await asyncio.sleep(delay)
        drops = self.drops.get(request.path, 0)
        self.drops[request.path] = max(0, drops - 1)
        if drops or self.outage is Outage.DROP:
            assert request.transport is not None
            request.transport.close()
            return web.Response()
        response = self._respond(request, entry)
        entry.status = response.status
        return response

    def _respond(  # noqa: PLR0912
        self, request: web.Request, entry: LoggedRequest
    ) -> web.Response:
        if self.outage is Outage.ERROR:
            return web.Response(status=500, text="boom")
        if not self._basic_auth_ok(request):
            return web.Response(status=401, text="wrong login")
        path = entry.path
        if path not in READ_PATHS and path not in POST_PATHS:
            return web.Response(status=404, text="not found")
        method = "POST" if path in POST_PATHS else "GET"
        if entry.method != method:
            return web.Response(status=405, text="wrong method")
        if method == "POST" and (
            request.content_type != "application/x-www-form-urlencoded"
        ):
            return web.Response(status=415, text="expected a form")

        if path == "/action/tokenGet":
            if self.token_unauthorized > 0:
                self.token_unauthorized -= 1
                return web.Response(status=401, text="no token")
        elif self.unauthorized > 0:
            self.unauthorized -= 1
            return web.Response(status=401, text="unauthorized")
        elif not self._token_ok(entry.token):
            return web.Response(status=401, text="invalid token")
        elif self.read_only and path in COMMAND_PATHS:
            return web.Response(status=403, text="no rights")

        self._apply_pending()
        broken = self.broken.get(path)
        if broken is Broken.HTML:
            return web.Response(text="<html><body>Please log in</body></html>")
        if broken is Broken.INCOMPLETE:
            return self._json({"result": 1})
        response = self._json(self._answer(path, entry.form))
        if broken is Broken.TRUNCATED:
            assert response.text is not None
            return web.Response(text=response.text[:-10])
        return response

    def _basic_auth_ok(self, request: web.Request) -> bool:
        expected = encode_basic_auth(self.username, self.password)
        return request.headers.get("Authorization") == expected

    def _token_ok(self, token: str | None) -> bool:
        issued = self._tokens.get(token or "")
        return issued is not None and self.clock() - issued <= self.token_ttl

    def _json(self, data: Row) -> web.Response:
        # Like the panel: indented with tabs, CRLF line ends.
        text = json.dumps(data, indent="\t").replace("\n", "\r\n")
        if self.control_chars:
            # Raw control characters inside strings, which strict JSON forbids.
            text = text.replace("\\t", "\t")
            text = re.sub(r'("name": "[^"]*)(")', "\\1\f\r\n\\2", text)
        return web.Response(text=text, content_type="text/html")

    # ---- endpoints --------------------------------------------------------------

    def _answer(self, path: str, form: dict[str, str]) -> Row:
        match path:
            case "/action/tokenGet":
                return {"result": 1, "message": self._new_token()}
            case "/action/panelCondGet":
                return self._panel_cond()
            case "/action/deviceListGet":
                return {"senrows": copy.deepcopy(self.sensors)}
            case "/action/deviceListPSSGet":
                return {"pssrows": copy.deepcopy(self.power_switches)}
            case "/action/deviceListUPICGet":
                return {"upicrows": copy.deepcopy(self.ir_devices)}
            case "/action/nukiGet":
                return {
                    # The secret first, so that a truncated answer still holds it.
                    "forms": {"nukiform": {"token1": "invented", "url1": self.nuki_url}}
                }
            case "/action/deviceEditThermoGet":
                offset = self.thermo_offsets.get(form.get("id", ""))
                if offset is None:
                    return {"result": 0}
                return {
                    "forms": {
                        "thermoform": {
                            "id": form["id"],
                            "thermo_offset": str(offset),
                        }
                    }
                }
            case _:
                return {"result": int(self._command(path, form))}

    def _new_token(self) -> str:
        self._token_count += 1
        token = f"fake-token-{self._token_count}"
        self._tokens[token] = self.clock()
        return token

    def _panel_cond(self) -> Row:
        return {
            "updates": {
                "alarm_ex": self.alarm_ex,
                "dc_ex": 1,
                "battery_ok": 1,
                "tamper_ok": 1,
                "interference_ok": 1,
                "ac_activation_ok": 1,
                "rssi": 1,
                "sig_gsm_ok": 1,
            },
            "forms": {
                "pcondform1": {"mode": self.modes[1]},
                "pcondform2": {"mode": self.modes[2]},
            },
        }

    # ---- commands ---------------------------------------------------------------

    def device(self, device_id: str) -> Row | None:
        """The sensor list row of a device."""
        return next((row for row in self.sensors if row["id"] == device_id), None)

    def _later(self, change: Callable[[], None]) -> None:
        self._pending.append((self.clock() + self.state_delay, change))
        self._apply_pending()

    def _apply_pending(self) -> None:
        now = self.clock()
        due = [change for at, change in self._pending if at <= now]
        self._pending = [item for item in self._pending if item[0] > now]
        for change in due:
            change()

    def _command(self, path: str, form: dict[str, str]) -> bool:
        match path:
            case "/action/panelCondPost":
                area, mode = int(form.get("area", 0)), int(form.get("mode", -1))
                if area not in self.modes or mode not in range(5):
                    return False
                if not self.arming_ignored:
                    self._later(lambda: self.modes.update({area: mode}))
                return True
            case "/action/haExecutePost":
                return self._execute(form.get("exec", ""))
        row = self.device(form.get("id", ""))
        if path == "/action/deviceDoUPICPost":
            button = f"mode_name_{form.get('mode')}"
            return any(
                r["id"] == form.get("id") and r.get(button) for r in self.ir_devices
            )
        if row is None:
            return False
        match path:
            case "/action/deviceSwitchDimmerPost":
                level = int(form["level"])
                if row["type"] == 76:
                    self._later(lambda: row.update(level=level))
                    return True
                state = "ON" if level else "OFF"
                self._later(
                    lambda: row.update(
                        level=level, status=f"{{WEB_MSG_DIMMER_{state}}}"
                    )
                )
            case "/action/deviceEditThermoPost":
                return self._thermostat(row, form)
            case "/action/nukiCmd":
                if self.nuki_failures > 0:
                    self.nuki_failures -= 1
                    return False
                # 1 unlock, 2 lock, 3 open; lock states: 1 locked, 3 unlocked
                locked = 1 if form.get("action") == "2" else 3
                self._later(lambda: row.update(nuki=locked))
        return True

    def _execute(self, command: str) -> bool:
        args = dict(parse_qsl(command, keep_blank_values=True))
        row = next(
            (
                r
                for r in self.sensors
                if (str(r["area"]), str(r["zone"])) == (args.get("a"), args.get("z"))
            ),
            None,
        )
        if row is None:
            return False
        if sw := args.get("sw"):
            on = sw == "on"
            power = next((r for r in self.power_switches if r["id"] == row["id"]), None)

            def switch() -> None:
                row["status_ex"] = int(on)
                if power is not None:
                    power["status"] = re.sub(
                        r"\{WEB_MSG_PSS_(ON|OFF)\}",
                        f"{{WEB_MSG_PSS_{'ON' if on else 'OFF'}}}",
                        power["status"],
                    )

            self._later(switch)
        elif args.get("dimmer") == "on":
            hue, sat, ctemp, *_ = (int(v) for v in args["hue"].split(","))
            values = {"hue": hue, "sat": sat, "ctemp": ctemp}
            self._later(
                lambda: row.update(
                    {k: v for k, v in values.items() if v >= 0},
                    status="{WEB_MSG_DIMMER_ON}",
                )
            )
        elif (shutter := args.get("shutter")) in ("on", "off", "stop"):
            if shutter != "stop":
                position = 100 if shutter == "on" else 0
                self._later(lambda: row.update(level=position))
        else:
            return False
        return True

    def _thermostat(self, row: Row, form: dict[str, str]) -> bool:
        def replace(pattern: str, text: str) -> None:
            self._later(lambda: row.update(status=re.sub(pattern, text, row["status"])))

        match form.get("act"):
            case "t_setpoint":
                celsius = int(form["thermo_setpoint"]) / 100
                replace(r"(TRV_SETPOINT\}) [\d.]+", rf"\g<1> {celsius:g}")
            case "t_schd_setting":
                mode = "AUTO" if form["thermo_schd_setting"] == "1" else "MANUAL"
                # A thermostat that is off stays off.
                replace(r"TRV_(AUTO|MANUAL)\}", f"TRV_{mode}}}")
            case "t_mode":
                mode = "OFF" if form["thermo_mode"] == "0" else "MANUAL"
                replace(r"TRV_(AUTO|MANUAL|OFF)\}", f"TRV_{mode}}}")
            case "t_offset":
                offset = int(form["thermo_offset"])
                self._later(lambda: self.thermo_offsets.update({row["id"]: offset}))
            case _:
                return False
        return True
