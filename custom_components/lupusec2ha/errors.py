"""Errors of the move between the add-on and this integration."""

from homeassistant.exceptions import HomeAssistantError


class MigrationError(HomeAssistantError):
    """The move is not possible or was undone. ``reason`` is a translation key."""

    def __init__(self, reason: str) -> None:
        """Initialize."""
        super().__init__(reason)
        self.reason = reason
