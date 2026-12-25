"""Polls the panel."""

import asyncio
from collections.abc import Mapping
from datetime import datetime, timedelta
from functools import partial
import logging
from typing import Any, Final, override

from aiohttp import DummyCookieJar
from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntry
from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_SCAN_INTERVAL,
    CONF_SSL,
    CONF_USERNAME,
)
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util.ssl import SSLCipherList

from .alarm_code import CodeGuard
from .api.client import LupusecClient
from .api.errors import LupusecAuthError, LupusecError
from .api.expectations import Expectations
from .api.models import RawRow, Scalar, Snapshot
from .api.parse import apply_nuki_door_links
from .api.snapshot import TYPE_NUKI, TYPE_THERMOSTAT, build_snapshot, ids_of_type
from .const import (
    CONF_ALARM_CODE,
    CONF_CONTROLS,
    CONF_DOOR_CONTACTS,
    DEFAULT_CONTROLS,
    DEFAULT_SCAN_INTERVAL,
    DOMAIN,
    Control,
)
from .control import Commander

_LOGGER = logging.getLogger(__name__)

OFFLINE_AFTER: Final = 3
"""Failed cycles in a row until the entities become unavailable. The same goes for a
device that is missing in the panel's answers."""
MAX_PAUSE: Final = 30.0
"""Longest pause between two tries while the panel does not answer."""
SLOW_INTERVAL: Final = 60.0
AUTH_RETRY_PAUSE: Final = 1.0
READ_BACK_AFTER: Final = (1.0, 4.0)
"""The panel needs a moment to apply a command."""
CONFIRM_WITHIN: Final = 10.0
CONFIRM_EVERY: Final = 0.5

type LupusecConfigEntry = ConfigEntry[LupusecCoordinator]


def create_client(hass: HomeAssistant, data: Mapping[str, Any]) -> LupusecClient:
    """Client for the connection data of a config entry."""
    return LupusecClient(
        # The panel's certificate is self-signed, and with Python's defaults its TLS
        # may be too old: they leave out ciphers the add-on still accepts.
        async_create_clientsession(
            hass,
            verify_ssl=False,
            ssl_cipher=SSLCipherList.INSECURE,
            cookie_jar=DummyCookieJar(),
        ),
        data[CONF_HOST],
        data[CONF_PORT],
        data[CONF_USERNAME],
        data[CONF_PASSWORD],
        https=data[CONF_SSL],
    )


class LupusecCoordinator(DataUpdateCoordinator[Snapshot]):
    """Reads panel and device lists; every minute also what changes rarely.

    ``data`` holds the panel's values and, on top of them, those that commands are
    expected to produce.
    """

    config_entry: LupusecConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: LupusecConfigEntry, client: LupusecClient
    ) -> None:
        """Initialize."""
        self._interval: float = entry.options.get(
            CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL
        )
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=self._interval),
            always_update=False,
        )
        self.client = client
        self.expectations = Expectations(hass.loop.time)
        self.controls = frozenset(
            Control(control)
            for control in entry.options.get(CONF_CONTROLS, DEFAULT_CONTROLS)
        )
        self.commander = Commander(self)
        self.code_guard = CodeGuard(
            hass, entry.data.get(CONF_ALARM_CODE), hass.loop.time
        )
        self._reported: Snapshot | None = None
        """What the panel itself reported last."""
        self._shown_meanwhile = False
        self._read_back: list[CALLBACK_TYPE] = []
        entry.async_on_unload(self._cancel_read_back)
        self._failures = 0
        self._forms: dict[str, RawRow] = {}
        self._nuki_reachable: bool | None = None
        self._slow_task: asyncio.Task[None] | None = None
        self._slow_due = 0.0
        self._reread_forms = False
        self._missing: dict[str, int] = {}
        self.known_entities: set[str] = set()
        """Unique ids of the entities created so far."""
        self.panel_device_id: str | None = None

    @override
    async def _async_update_data(self) -> Snapshot:
        self._shown_meanwhile = False
        try:
            self._reported = await self._read_all()
        finally:
            if self._shown_meanwhile:
                # The base class compares with the data from before this read.
                self.hass.loop.call_soon(self.async_update_listeners)
        return self.expectations.apply(self._reported)

    @callback
    def async_show_expectations(self) -> None:
        """Show changed expectations at once instead of after the next poll."""
        if self._reported is None:
            return
        self._shown_meanwhile = True
        self.data = self.expectations.apply(self._reported)
        self.async_update_listeners()

    @callback
    def async_read_back(self, *, forms: bool = False) -> None:
        """Read the result of a command; counted from the last command.

        ``forms`` also reads what is otherwise read once a minute.
        """
        self._cancel_read_back()
        # Stays set if another command follows and postpones the reading.
        self._reread_forms |= forms

        async def refresh(_now: datetime, *, last: bool) -> None:
            if self._reread_forms:
                self._slow_due = 0.0
                self._reread_forms = not last
            await self.async_refresh()

        self._read_back = [
            async_call_later(
                self.hass, delay, partial(refresh, last=delay == READ_BACK_AFTER[-1])
            )
            for delay in READ_BACK_AFTER
        ]

    async def async_confirm(self, device_id: str, key: str, value: Scalar) -> bool:
        """Read until the panel itself reports a value; ``False`` if it does not."""
        until = self.hass.loop.time() + CONFIRM_WITHIN
        while True:
            await self.async_refresh()
            device = self._reported and self._reported.device(device_id)
            # After a failed read these are still the values from before.
            if not self._failures and device and device.values.get(key) == value:
                return True
            if self.hass.loop.time() >= until:
                return False
            await asyncio.sleep(CONFIRM_EVERY)

    @callback
    def _cancel_read_back(self) -> None:
        for cancel in self._read_back:
            cancel()
        self._read_back = []

    async def _read_all(self) -> Snapshot:
        try:
            snapshot = await self._read()
        except LupusecError as err:
            return await self._handle_failure(err)
        if self._reported is not None:
            self._bridge_gaps(self._reported, snapshot)
        self.expectations.settle(snapshot)
        if self._failures:
            self._failures = 0
            self._dismiss_reauth()
        return snapshot

    async def _read(self) -> Snapshot:
        panel = await self.client.async_get_panel()
        rows = await self.client.async_get_rows()
        self._start_slow_read(rows)
        snapshot = build_snapshot(panel, rows, self._forms, self._nuki_reachable)
        links = self.config_entry.options.get(CONF_DOOR_CONTACTS, {})
        apply_nuki_door_links(snapshot.devices, links)
        return snapshot

    def _bridge_gaps(self, before: Snapshot, snapshot: Snapshot) -> None:
        """Keep a device that is suddenly missing for a moment."""
        missing = {}
        for device_id, device in before.devices.items():
            if device_id in snapshot.devices:
                continue
            count = self._missing.get(device_id, 0) + 1
            if count < OFFLINE_AFTER:
                missing[device_id] = count
                snapshot.devices[device_id] = device
        self._missing = missing

    async def _handle_failure(self, err: LupusecError) -> Snapshot:
        """Keep the last data at first: single requests do fail now and then."""
        if self._reported is None:
            return await self._handle_first_failure(err)
        self._failures += 1
        if self._failures < OFFLINE_AFTER:
            _LOGGER.debug("Failure %s: %s", self._failures, err)
            return self._reported
        if isinstance(err, LupusecAuthError):
            # Not ConfigEntryAuthFailed, which would end polling for good: the panel
            # also refuses valid logins at times.
            self.config_entry.async_start_reauth(self.hass)
        pause = min(self._interval * 2 ** min(self._failures, 10), MAX_PAUSE)
        raise _update_failed(err, retry_after=max(self._interval, pause)) from err

    async def _handle_first_failure(self, err: LupusecError) -> Snapshot:
        for _ in range(OFFLINE_AFTER - 1):
            if not isinstance(err, LupusecAuthError):
                break
            await asyncio.sleep(AUTH_RETRY_PAUSE)
            try:
                return await self._read()
            except LupusecError as next_err:
                err = next_err
        if isinstance(err, LupusecAuthError):
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN, translation_key="invalid_auth"
            ) from err
        raise _update_failed(err) from err

    @callback
    def _dismiss_reauth(self) -> None:
        """The login works again, so nobody needs to enter it."""
        for flow in list(
            self.config_entry.async_get_active_flows(self.hass, {SOURCE_REAUTH})
        ):
            self.hass.config_entries.flow.async_abort(flow["flow_id"])

    # ---- slow data --------------------------------------------------------------

    @callback
    def _start_slow_read(self, rows: Mapping[str, RawRow]) -> None:
        """Read it next to the fast cycle; the next snapshot contains it."""
        now = self.hass.loop.time()
        if now < self._slow_due or (self._slow_task and not self._slow_task.done()):
            return
        self._slow_due = now + SLOW_INTERVAL
        self._slow_task = self.config_entry.async_create_background_task(
            self.hass, self._read_slow(rows), f"{DOMAIN} slow read"
        )

    async def _read_slow(self, rows: Mapping[str, RawRow]) -> None:
        forms = {}
        for panel_id in ids_of_type(rows, TYPE_THERMOSTAT):
            try:
                form = await self.client.async_get_thermostat_form(panel_id)
            except LupusecError as err:
                _LOGGER.debug("Reading a thermostat form failed: %s", err)
                form = None
            if form is None:
                form = self._forms.get(panel_id)
            if form is not None:
                forms[panel_id] = form
        self._forms = forms
        if ids_of_type(rows, TYPE_NUKI):
            try:
                self._nuki_reachable = await self.client.async_nuki_bridge_reachable()
            except LupusecError as err:
                _LOGGER.debug("Reading the Nuki bridge address failed: %s", err)


def _update_failed(err: LupusecError, retry_after: float | None = None) -> UpdateFailed:
    return UpdateFailed(
        translation_domain=DOMAIN,
        translation_key="update_failed",
        translation_placeholders={"error": str(err)},
        retry_after=retry_after,
    )
