"""Values a command should produce, shown until the panel confirms them.

The panel reports a change only some time after the command, and a poll that was under
way when the command was sent returns the old value. An entity would jump back and
forward again. There must never be an expectation for the alarm mode: an automation
could open a door although disarming failed.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
import math
import time
from typing import Final

from .models import Scalar, Snapshot

HOLD: Final = 10.0


@dataclass(frozen=True, slots=True)
class Expected:
    """One value of a device."""

    key: str
    value: Scalar
    tolerance: float = 0
    """Values this close to the expected one count as confirmed."""
    also: Scalar | None = None
    """Another value that confirms this one."""

    def is_met_by(self, value: Scalar | None) -> bool:
        """Whether the panel's value confirms this one."""
        if value is not None and value == self.also:
            return True
        if isinstance(value, bool | str) or isinstance(self.value, bool | str):
            return value == self.value
        return value is not None and abs(value - self.value) <= self.tolerance


@dataclass(slots=True)
class _Item:
    expected: Expected
    owner: object
    until: float = math.inf
    """Infinite while the command is under way."""
    unsure: bool = False
    """An earlier command asked for another value and may still show up, even after
    the panel has reported the expected one. So only the time ends this."""


class Expectations:
    """Expected values by device. The owner is whoever registered them; a newer
    owner takes a value over, and the older one can no longer touch it."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        """Initialize."""
        self._clock = clock
        self._items: dict[tuple[str, str], _Item] = {}

    def expect(
        self, owner: object, device_id: str, expected: Iterable[Expected]
    ) -> None:
        """Show these values without a time limit until released or cancelled."""
        for item in expected:
            before = self._items.get((device_id, item.key))
            unsure = before is not None and (
                before.unsure or before.expected.value != item.value
            )
            self._items[device_id, item.key] = _Item(item, owner, unsure=unsure)

    def advance(self, owner: object, expected: Iterable[Expected]) -> None:
        """Replace values of this owner, unless a newer one has taken them over."""
        by_key = {item.key: item for item in expected}
        for (_, key), item in self._items.items():
            if item.owner is owner and key in by_key:
                item.expected = by_key[key]

    def release(self, owner: object, hold: float | None = None) -> None:
        """The command is done: let the panel decide after the hold time."""
        until = self._clock() + (HOLD if hold is None else hold)
        for item in self._items.values():
            if item.owner is owner:
                item.until = until

    def cancel(self, owner: object) -> None:
        """The command failed or is obsolete."""
        self._items = {k: i for k, i in self._items.items() if i.owner is not owner}

    def settle(self, snapshot: Snapshot) -> None:
        """Forget what a new reading confirms and what has timed out."""
        now = self._clock()
        keep = {}
        for (device_id, key), item in self._items.items():
            device = snapshot.devices.get(device_id)
            # While the command is under way the panel still reports the state from
            # before it, which can equal the expected one by chance.
            if item.until < math.inf and (
                now > item.until
                or (
                    device
                    and not item.unsure
                    and item.expected.is_met_by(device.values.get(key))
                )
            ):
                continue
            keep[device_id, key] = item
        self._items = keep

    def apply(self, snapshot: Snapshot) -> Snapshot:
        """The snapshot with the expected values. The input is not changed."""
        if not self._items:
            return snapshot
        devices = dict(snapshot.devices)
        for (device_id, key), item in self._items.items():
            if device := devices.get(device_id):
                values = device.values | {key: item.expected.value}
                devices[device_id] = replace(device, values=values)
        return Snapshot(panel=snapshot.panel, devices=devices)
