"""Control commands: what is sent to the panel and what it should report afterwards."""

from dataclasses import dataclass
import math
from typing import Final

from .errors import LupusecCommandError
from .expectations import Expected
from .models import Device

MIN_KELVIN: Final = 2200
MAX_KELVIN: Final = 6500
_CTEMP_WARM: Final = 500
_CTEMP_COLD: Final = 169
_FULL: Final = 254

SLOW_HOLD: Final = 15.0
"""The panel shows a new brightness about 5 s after the command, "on" through the
dimmer after about 7 s."""


@dataclass(frozen=True, slots=True)
class Power:
    """Switch on or off."""

    on: bool


@dataclass(frozen=True, slots=True)
class Brightness:
    """Set the brightness in percent; this switches the light on."""

    percent: int


@dataclass(frozen=True, slots=True)
class Color:
    """Set hue (0 to 360) and saturation (0 to 100); this switches the light on."""

    hue: float
    saturation: float


@dataclass(frozen=True, slots=True)
class ColorTemperature:
    """Set the colour temperature; this switches the light on."""

    kelvin: int


type Command = Power | Brightness | Color | ColorTemperature


@dataclass(frozen=True, slots=True)
class Request:
    """A POST request that carries out a command."""

    path: str
    form: dict[str, str]


def request_for(device: Device, command: Command) -> Request:
    """Translate a command for a device."""
    match command:
        case Power(on):
            return _execute(device, f"sw={'on' if on else 'off'}&pd=")
        case Brightness(percent):
            return Request(
                "/action/deviceSwitchDimmerPost",
                {"id": device.panel_id, "level": str(percent)},
            )
        case Color(hue, saturation):
            raw_hue = math.floor(_FULL * hue / 360)
            raw_saturation = math.floor(_FULL * saturation / 100)
            return _execute(
                device, f"dimmer=on&hue={raw_hue},{raw_saturation},-1,-1,-1&pd="
            )
        case ColorTemperature(kelvin):
            return _execute(
                device, f"dimmer=on&hue=-1,-1,{_kelvin_to_ctemp(kelvin)},-1,-1&pd="
            )


def expected_after(command: Command) -> tuple[Expected, ...]:
    """Values the panel reports once the command has taken effect."""
    match command:
        case Power(on):
            return (Expected("status_ex", on),)
        case Brightness(percent):
            return (Expected("level", percent), Expected("status_ex", percent > 0))
        # Colour and temperature are converted with a loss.
        case Color(hue, saturation):
            return (
                Expected("status_ex", True),
                Expected("hue", hue, tolerance=3),
                Expected("sat", saturation, tolerance=3),
                Expected("hue_cmode", 0),
            )
        case ColorTemperature(kelvin):
            return (
                Expected("status_ex", True),
                Expected("ctempk", kelvin, tolerance=60),
                Expected("hue_cmode", 2),
            )


def hold_time(command: Command) -> float | None:
    """How long to show the expected values; ``None`` for the usual time."""
    return None if isinstance(command, Power) else SLOW_HOLD


def includes(done: Command, new: Command) -> bool:
    """Whether ``new``, right after ``done``, has nothing left to do."""
    # Brightness and colour switch a light on by themselves.
    return done == new or (
        new == Power(True) and Expected("status_ex", True) in expected_after(done)
    )


def supersedes(new: Command, old: Command) -> bool:
    """Whether a waiting command is obsolete once a newer one has arrived."""
    if isinstance(new, Power):
        # A brightness sent after "off" would switch the light on again.
        return isinstance(old, Power) or not new.on
    if isinstance(old, Power):
        return True
    return isinstance(new, Brightness) == isinstance(old, Brightness)


def _execute(device: Device, arguments: str) -> Request:
    if device.area is None or device.zone is None:
        raise LupusecCommandError(f"Device {device.id} has no area or zone")
    return Request(
        "/action/haExecutePost",
        {"exec": f"a={device.area}&z={device.zone}&{arguments}"},
    )


def _kelvin_to_ctemp(kelvin: float) -> int:
    slope = (_CTEMP_WARM - _CTEMP_COLD) / (MIN_KELVIN - MAX_KELVIN)
    offset = _CTEMP_WARM - slope * MIN_KELVIN
    return min(_CTEMP_WARM, max(_CTEMP_COLD, math.floor(slope * kelvin + offset)))
