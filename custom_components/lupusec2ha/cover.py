"""Shutters."""

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Final, override

from homeassistant.components.cover import CoverEntity, CoverEntityDescription
from homeassistant.components.cover.const import (
    ATTR_POSITION,
    CoverDeviceClass,
    CoverEntityFeature,
)
from homeassistant.const import Platform
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_call_later

from .api.commands import Command, Movement, Shutter, ShutterPosition
from .api.models import Device
from .const import Control
from .coordinator import LupusecConfigEntry
from .entity import LupusecDescription, LupusecEntity, async_add_lupusec_entities

PARALLEL_UPDATES = 0  # the commander takes care of the order

TRAVEL_HOLD: Final = 60.0
"""The panel may report the new position only once the shutter has arrived."""
STOP_HOLD: Final = 10.0

_OPEN: Final = 100
_CLOSED: Final = 0
_MOVES: Final = (
    CoverEntityFeature.OPEN | CoverEntityFeature.CLOSE | CoverEntityFeature.STOP
)


@dataclass(frozen=True, kw_only=True)
class LupusecCoverDescription(LupusecDescription, CoverEntityDescription):
    """Describes a shutter."""


_SHUTTER: Final = LupusecCoverDescription(
    key="cover",
    device_class=CoverDeviceClass.SHUTTER,
    control=Control.COVER,
    value_fn=lambda _device: True,  # exists even without a position
)


def descriptions(device: Device) -> tuple[LupusecCoverDescription, ...]:
    """All covers a device can have."""
    return (_SHUTTER,) if device.family == "type_shutter" else ()


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LupusecConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the shutters."""
    async_add_lupusec_entities(
        entry, async_add_entities, Platform.COVER, LupusecCover, descriptions
    )


@dataclass(frozen=True, eq=False, slots=True)
class _Travel:
    """A movement whose result the panel has not reported yet."""

    before: int
    """The position reported when the command was given."""
    target: int | None
    """Where it goes; ``None`` if it was stopped somewhere on the way."""


class LupusecCover(LupusecEntity, CoverEntity):
    """A shutter relay.

    Until the panel reports another position than before the command, the one asked
    for is shown. A relay that reports none at all shows the last command.
    """

    _attr_name = None
    _attr_is_closed = None
    entity_description: LupusecCoverDescription
    _travel: _Travel | None = None
    _cancel_hold: CALLBACK_TYPE | None = None

    @property
    def _reported(self) -> int | None:
        level = self.device.values.get("level") if self.device else None
        return round(level) if isinstance(level, int | float) else None

    @property
    @override
    def supported_features(self) -> CoverEntityFeature:
        if self._reported is None:
            return _MOVES
        return _MOVES | CoverEntityFeature.SET_POSITION

    @property
    @override
    def assumed_state(self) -> bool:
        return self._reported is None

    @property
    @override
    def current_cover_position(self) -> int | None:
        return self._travel.target if self._travel else self._reported

    @property
    @override
    def is_closed(self) -> bool | None:
        if self._reported is None:
            return self._attr_is_closed
        return self.current_cover_position == _CLOSED

    @property
    @override
    def is_opening(self) -> bool:
        travel = self._travel
        return bool(
            travel and travel.target is not None and travel.target > travel.before
        )

    @property
    @override
    def is_closing(self) -> bool:
        travel = self._travel
        return bool(
            travel and travel.target is not None and travel.target < travel.before
        )

    @override
    async def async_open_cover(self, **kwargs: Any) -> None:
        await self._move(Shutter(Movement.UP), _OPEN)
        self._attr_is_closed = False
        self.async_write_ha_state()

    @override
    async def async_close_cover(self, **kwargs: Any) -> None:
        await self._move(Shutter(Movement.DOWN), _CLOSED)
        self._attr_is_closed = True
        self.async_write_ha_state()

    @override
    async def async_set_cover_position(self, **kwargs: Any) -> None:
        position = kwargs[ATTR_POSITION]
        await self._move(ShutterPosition(position), position)

    @override
    async def async_stop_cover(self, **kwargs: Any) -> None:
        travel = self._travel and _Travel(self._travel.before, None)
        await self._send(Shutter(Movement.STOP), travel, STOP_HOLD)

    async def _move(self, command: Command, target: int) -> None:
        before = self._reported
        # Nothing to wait for if the panel reports no position or already this one.
        travel = None if before in (None, target) else _Travel(before, target)
        await self._send(command, travel, TRAVEL_HOLD)

    async def _send(
        self, command: Command, travel: _Travel | None, hold: float
    ) -> None:
        """Show the movement at once, and take it back if the command fails."""
        self._show(travel)
        try:
            await self.async_send(command)
        except BaseException:
            if self._travel is travel:
                self._show(None)
            raise
        # A newer command or the panel may have replaced it meanwhile.
        if travel and self._travel is travel:
            self._cancel_hold = async_call_later(self.hass, hold, self._give_up)

    @callback
    def _show(self, travel: _Travel | None) -> None:
        self._forget_hold()
        self._travel = travel
        self.async_write_ha_state()

    @callback
    def _give_up(self, _now: datetime) -> None:
        self._cancel_hold = None
        self._show(None)

    @callback
    def _forget_hold(self) -> None:
        if self._cancel_hold:
            self._cancel_hold()
            self._cancel_hold = None

    @callback
    @override
    def _handle_coordinator_update(self) -> None:
        if self._travel and self._reported != self._travel.before:
            self._forget_hold()
            self._travel = None
        super()._handle_coordinator_update()

    @override
    async def async_will_remove_from_hass(self) -> None:
        self._forget_hold()
        await super().async_will_remove_from_hass()
