"""The code Home Assistant asks for before it changes the alarm mode.

The panel cannot check a code itself. Only a salted hash is stored. A short code can
still be guessed from it, so the hash is kept as secret as the panel's password.
"""

import asyncio
from collections.abc import Callable, Mapping
import hashlib
import hmac
import logging
import secrets
from typing import Any, Final

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

MAX_WRONG: Final = 5
BLOCKED_FOR: Final = 5 * 60.0


def hash_code(code: str) -> dict[str, Any]:
    """What to store for a code. Slow on purpose, so not for the event loop."""
    salt = secrets.token_bytes(16)
    return {
        "salt": salt.hex(),
        "hash": _hash(code, salt).hex(),
        "numeric": code.isascii() and code.isdecimal(),
    }


def _matches(stored: Mapping[str, Any], code: str) -> bool:
    found = _hash(code, bytes.fromhex(stored["salt"]))
    return hmac.compare_digest(found, bytes.fromhex(stored["hash"]))


def _hash(code: str, salt: bytes) -> bytes:
    return hashlib.scrypt(code.encode(), salt=salt, n=2**14, r=8, p=1)


class CodeGuard:
    """Checks the code; five wrong ones block the alarm of both areas for a while."""

    def __init__(
        self,
        hass: HomeAssistant,
        stored: Mapping[str, Any] | None,
        clock: Callable[[], float],
    ) -> None:
        """Initialize."""
        self._hass = hass
        self._stored = stored
        self._clock = clock
        self._lock = asyncio.Lock()
        self._wrong = 0
        self._blocked_until = 0.0

    @property
    def needed(self) -> bool:
        """Whether a code is set."""
        return self._stored is not None

    @property
    def numeric(self) -> bool:
        """Whether the code can be entered on a number pad."""
        return self._stored is not None and bool(self._stored["numeric"])

    async def async_check(self, code: str | None) -> None:
        """Raise unless the code is right. One at a time, or guesses could overtake."""
        if self._stored is None:
            return
        async with self._lock:
            if (left := self._blocked_until - self._clock()) > 0:
                raise ServiceValidationError(
                    translation_domain=DOMAIN,
                    translation_key="alarm_blocked",
                    translation_placeholders={"seconds": str(int(left) + 1)},
                )
            if not code:  # a mistake of an automation, not a guess
                raise ServiceValidationError(
                    translation_domain=DOMAIN, translation_key="alarm_code_needed"
                )
            if await self._hass.async_add_executor_job(_matches, self._stored, code):
                self._wrong = 0
                return
            self._wrong += 1
            if self._wrong >= MAX_WRONG:
                self._wrong = 0
                self._blocked_until = self._clock() + BLOCKED_FOR
                _LOGGER.warning("Too many wrong alarm codes, blocked for five minutes")
            raise ServiceValidationError(
                translation_domain=DOMAIN, translation_key="alarm_code_wrong"
            )
