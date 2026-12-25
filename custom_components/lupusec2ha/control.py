"""Sends commands and shows their result before the panel reports it."""

import asyncio
from dataclasses import dataclass, field
import logging
from typing import TYPE_CHECKING, Final

from homeassistant.exceptions import HomeAssistantError

from .api.client import COMMAND_MAX_WAIT
from .api.commands import (
    Command,
    MoveLock,
    Request,
    TemperatureOffset,
    expected_after,
    hold_time,
    includes,
    lock_result,
    requests_for,
    supersedes,
)
from .api.errors import LupusecAuthError, LupusecCommandError, LupusecError
from .api.models import Device
from .const import DOMAIN

if TYPE_CHECKING:
    from .coordinator import LupusecCoordinator

_LOGGER = logging.getLogger(__name__)

LOCK_TIMEOUT: Final = 30.0
"""The panel answers only when the lock has finished moving, after 10 to 14 s."""
LOCK_MAX_WAIT: Final = 20.0
"""Long enough to wait for the lock command before it."""
LOCK_TRIES: Final = 10
LOCK_RETRY_FOR: Final = 30.0
LOCK_PAUSE: Final = 1.0


@dataclass(eq=False, slots=True)
class _Job:
    """A command on its way. It also owns its expected values."""

    device: Device
    command: Command
    expires: float
    waiters: list[asyncio.Future[None]] = field(default_factory=list)
    finished: bool = False

    def finish(self, err: LupusecError | None = None) -> None:
        """Wake up whoever waits for the command."""
        self.finished = True
        for waiter in self.waiters:
            if waiter.done():
                continue
            if err is None:
                waiter.set_result(None)
            else:
                waiter.set_exception(err)


@dataclass(slots=True)
class _Queue:
    """The commands of one device of the panel."""

    running: _Job | None = None
    waiting: list[_Job] = field(default_factory=list)


class Commander:
    """Runs the commands of one device in order, those of several side by side.

    While a command is under way only the newest waiting one of its kind is kept: a
    slider sends many values, but only the last one matters.
    """

    def __init__(self, coordinator: LupusecCoordinator) -> None:
        """Initialize."""
        self._coordinator = coordinator
        self._queues: dict[str, _Queue] = {}

    async def async_send(self, device_id: str, *commands: Command) -> None:
        """Send commands; returns once the panel has carried them out.

        A command replaced by a newer one ends together with that one.
        """
        coordinator = self._coordinator
        device = coordinator.data.device(device_id)
        if device is None:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="device_missing"
            )
        waiters = [self._enqueue(device, command) for command in commands]
        coordinator.async_show_expectations()
        results = await asyncio.gather(*waiters, return_exceptions=True)
        for err in results:
            if isinstance(err, LupusecAuthError):
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="command_refused",
                    translation_placeholders={"name": device.name},
                ) from err
            if isinstance(err, LupusecError):
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="command_failed",
                    translation_placeholders={"name": device.name, "error": str(err)},
                ) from err
            if err is not None:
                raise err

    def _enqueue(self, device: Device, command: Command) -> asyncio.Future[None]:
        coordinator = self._coordinator
        loop = coordinator.hass.loop
        waiter: asyncio.Future[None] = loop.create_future()
        # The appliances of an IR remote share its panel id: it sends one after another.
        queue = self._queues.get(device.panel_id)
        if queue is None:
            queue = self._queues[device.panel_id] = _Queue()
            coordinator.config_entry.async_create_background_task(
                coordinator.hass,
                self._run(device.panel_id, queue),
                f"{DOMAIN} commands",
                eager_start=False,
            )
        waiting = queue.waiting
        latest = waiting[-1] if waiting else queue.running
        if latest and not latest.finished and includes(latest.command, command):
            latest.waiters.append(waiter)
            return waiter
        wait = LOCK_MAX_WAIT if isinstance(command, MoveLock) else COMMAND_MAX_WAIT
        job = _Job(device, command, loop.time() + wait, [waiter])
        coordinator.expectations.expect(job, device.id, expected_after(command))
        for old in [old for old in waiting if supersedes(command, old.command)]:
            waiting.remove(old)
            coordinator.expectations.cancel(old)
            job.waiters += old.waiters
        waiting.append(job)
        return waiter

    async def _run(self, panel_id: str, queue: _Queue) -> None:
        """Work off the commands of a device."""
        last_sent: Command | None = None
        try:
            while queue.waiting:
                job = queue.running = queue.waiting.pop(0)
                if last_sent and includes(last_sent, job.command):  # on, off, on
                    self._complete(job)
                else:
                    last_sent = await self._carry_out(job)
        finally:
            # Something is left only if the integration is unloaded meanwhile.
            del self._queues[panel_id]
            for left in (queue.running, *queue.waiting):
                if left and not left.finished:
                    self._coordinator.expectations.cancel(left)
                    left.finish(LupusecCommandError("Interrupted"))

    def _complete(self, job: _Job) -> None:
        expectations = self._coordinator.expectations
        if isinstance(job.command, MoveLock):
            if result := lock_result(job.command):
                expectations.advance(job, (result,))
            else:
                expectations.cancel(job)
        expectations.release(job, hold_time(job.command))
        if isinstance(job.command, MoveLock):
            self._coordinator.async_show_expectations()
        job.finish()

    async def _carry_out(self, job: _Job) -> Command | None:
        """Send one command. Returns it if that worked."""
        coordinator = self._coordinator
        loop = coordinator.hass.loop
        started = loop.time()
        # The offset is part of a form that is otherwise read once a minute.
        forms = isinstance(job.command, TemperatureOffset)
        max_wait = job.expires - started
        try:
            for request in requests_for(job.device, job.command):
                if isinstance(job.command, MoveLock):
                    await self._move_lock(request, max_wait)
                    continue
                await coordinator.client.async_command(request, max_wait)
                max_wait = COMMAND_MAX_WAIT  # once begun, it is carried through
        except LupusecError as err:
            _LOGGER.debug("%s for %s failed: %s", job.command, job.device.id, err)
            coordinator.expectations.cancel(job)
            coordinator.async_show_expectations()
            coordinator.async_read_back(forms=forms)
            job.finish(err)
            return None
        coordinator.async_read_back(forms=forms)
        _LOGGER.debug(
            "%s for %s took %.1f s", job.command, job.device.id, loop.time() - started
        )
        self._complete(job)
        return job.command

    async def _move_lock(self, request: Request, max_wait: float) -> None:
        """Try again while the bridge does not confirm it, but not for long."""
        client, loop = self._coordinator.client, self._coordinator.hass.loop
        until = loop.time() + LOCK_RETRY_FOR
        for _ in range(LOCK_TRIES):
            if await client.async_command(request, max_wait, LOCK_TIMEOUT) == 1:
                return
            if loop.time() + LOCK_PAUSE > until:
                break
            await asyncio.sleep(LOCK_PAUSE)
            max_wait = COMMAND_MAX_WAIT
        raise LupusecCommandError("The lock did not confirm it")
