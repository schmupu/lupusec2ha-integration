"""Polls the panel."""

import asyncio
from collections.abc import Mapping
from datetime import timedelta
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
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api.client import LupusecClient
from .api.errors import LupusecAuthError, LupusecError
from .api.models import RawRow, Snapshot
from .api.snapshot import TYPE_NUKI, TYPE_THERMOSTAT, build_snapshot, ids_of_type
from .const import DEFAULT_SCAN_INTERVAL, DOMAIN

_LOGGER = logging.getLogger(__name__)

OFFLINE_AFTER: Final = 3
"""Failed cycles in a row until the entities become unavailable. The same goes for a
device that is missing in the panel's answers."""
MAX_PAUSE: Final = 30.0
"""Longest pause between two tries while the panel does not answer."""
SLOW_INTERVAL: Final = 60.0
AUTH_RETRY_PAUSE: Final = 1.0

type LupusecConfigEntry = ConfigEntry[LupusecCoordinator]


def create_client(hass: HomeAssistant, data: Mapping[str, Any]) -> LupusecClient:
    """Client for the connection data of a config entry."""
    return LupusecClient(
        # The panel's certificate is self-signed.
        async_create_clientsession(hass, verify_ssl=False, cookie_jar=DummyCookieJar()),
        data[CONF_HOST],
        data[CONF_PORT],
        data[CONF_USERNAME],
        data[CONF_PASSWORD],
        https=data[CONF_SSL],
    )


class LupusecCoordinator(DataUpdateCoordinator[Snapshot]):
    """Reads panel and device lists; every minute also what changes rarely.

    To read right after a command, await ``async_refresh``: unlike
    ``async_request_refresh`` it has no cooldown, and it starts a new read after one
    that is under way.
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
        self._loaded = False
        self._failures = 0
        self._forms: dict[str, RawRow] = {}
        self._nuki_reachable: bool | None = None
        self._slow_task: asyncio.Task[None] | None = None
        self._slow_due = 0.0
        self._missing: dict[str, int] = {}
        self.known_entities: set[str] = set()
        """Unique ids of the entities created so far."""
        self.panel_device_id: str | None = None

    @override
    async def _async_update_data(self) -> Snapshot:
        try:
            snapshot = await self._read()
        except LupusecError as err:
            return await self._handle_failure(err)
        if self._loaded:
            self._bridge_gaps(snapshot)
        self._loaded = True
        if self._failures:
            self._failures = 0
            self._dismiss_reauth()
        return snapshot

    async def _read(self) -> Snapshot:
        panel = await self.client.async_get_panel()
        rows = await self.client.async_get_rows()
        self._start_slow_read(rows)
        return build_snapshot(panel, rows, self._forms, self._nuki_reachable)

    def _bridge_gaps(self, snapshot: Snapshot) -> None:
        """Keep a device that is suddenly missing for a moment."""
        missing = {}
        for device_id, device in self.data.devices.items():
            if device_id in snapshot.devices:
                continue
            count = self._missing.get(device_id, 0) + 1
            if count < OFFLINE_AFTER:
                missing[device_id] = count
                snapshot.devices[device_id] = device
        self._missing = missing

    async def _handle_failure(self, err: LupusecError) -> Snapshot:
        """Keep the last data at first: single requests do fail now and then."""
        if not self._loaded:
            return await self._handle_first_failure(err)
        self._failures += 1
        if self._failures < OFFLINE_AFTER:
            _LOGGER.debug("Failure %s: %s", self._failures, err)
            return self.data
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
