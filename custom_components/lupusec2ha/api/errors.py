"""Errors of the panel API. Their texts never contain credentials or answers."""


class LupusecError(Exception):
    """Base of all errors of the panel API."""


class LupusecConnectionError(LupusecError):
    """The panel cannot be reached or did not answer in time."""


class LupusecAuthError(LupusecError):
    """The panel refuses the login."""


class LupusecResponseError(LupusecError):
    """The panel answered with something unusable."""


class LupusecCommandError(LupusecError):
    """A command was not sent."""
