"""Control commands: what is sent to the panel and what it should report afterwards."""

from dataclasses import dataclass
from enum import IntEnum, StrEnum
import math
from typing import Final

from .errors import LupusecCommandError
from .expectations import Expected
from .models import Device, NukiState

MIN_KELVIN: Final = 2200
MAX_KELVIN: Final = 6500
MIN_SETPOINT: Final = 4.5
MAX_SETPOINT: Final = 30.0
MAX_OFFSET: Final = 2.5
_CTEMP_WARM: Final = 500
_CTEMP_COLD: Final = 169
_FULL: Final = 254

SLOW_HOLD: Final = 15.0
"""The panel shows a new brightness about 5 s after the command, "on" through the
dimmer after about 7 s."""
LOCK_HOLD: Final = 45.0
"""A new lock state shows more than 6 s after the lock has finished moving."""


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


class Movement(StrEnum):
    """What a shutter can do; the values are the panel's words."""

    UP = "on"
    DOWN = "off"
    STOP = "stop"


@dataclass(frozen=True, slots=True)
class Shutter:
    """Move a shutter all the way, or stop it."""

    movement: Movement


@dataclass(frozen=True, slots=True)
class ShutterPosition:
    """Move a shutter to a position in percent: 0 is closed, 100 is open."""

    percent: int


@dataclass(frozen=True, slots=True)
class Setpoint:
    """Set the target temperature of a thermostat, in half degrees."""

    celsius: float


class ThermostatMode(StrEnum):
    """Operating mode of a thermostat."""

    OFF = "off"
    MANUAL = "manual"
    AUTO = "auto"


@dataclass(frozen=True, slots=True)
class SetThermostatMode:
    """Change the operating mode of a thermostat."""

    mode: ThermostatMode


@dataclass(frozen=True, slots=True)
class TemperatureOffset:
    """Correct what a thermostat measures, in half degrees."""

    celsius: float


@dataclass(frozen=True, slots=True)
class PressButton:
    """Press a button of an IR appliance."""

    number: int


class AlarmMode(IntEnum):
    """Arming mode of an area; the values are the panel's."""

    DISARMED = 0
    ARMED = 1
    HOME_1 = 2
    HOME_2 = 3
    HOME_3 = 4


@dataclass(frozen=True, slots=True)
class SetAlarmMode:
    """Arm or disarm an area of the panel."""

    area: int
    mode: AlarmMode


class LockAction(IntEnum):
    """What a lock can do; the values are the panel's."""

    UNLOCK = 1
    LOCK = 2
    OPEN = 3


@dataclass(frozen=True, slots=True)
class MoveLock:
    """Lock, unlock or pull the latch of a Nuki."""

    action: LockAction


type _OneRequest = (
    Power
    | Brightness
    | Color
    | ColorTemperature
    | Shutter
    | ShutterPosition
    | Setpoint
    | TemperatureOffset
    | PressButton
    | SetAlarmMode
    | MoveLock
)
type Command = _OneRequest | SetThermostatMode


_LIGHT_VALUES: Final = (Brightness, Color, ColorTemperature)
_EACH_COUNTS: Final = (PressButton, SetAlarmMode, MoveLock)
"""Never left out: "louder" twice is louder than once, and in between somebody may
have used the lock or the panel by hand."""


@dataclass(frozen=True, slots=True)
class Request:
    """A POST request that carries out a command."""

    path: str
    form: dict[str, str]


def requests_for(device: Device, command: Command) -> tuple[Request, ...]:
    """Translate a command for a device. The requests belong in this order."""
    match command:
        case SetThermostatMode(ThermostatMode.OFF):
            return (_thermostat(device, "t_mode", thermo_mode=0),)
        case SetThermostatMode(mode):
            schedule = _thermostat(
                device, "t_schd_setting", thermo_schd_setting=int(mode == "auto")
            )
            if device.values.get("off") is not True:
                return (schedule,)
            return (_thermostat(device, "t_mode", thermo_mode=4), schedule)
        case _:
            return (_request_for(device, command),)


def _request_for(device: Device, command: _OneRequest) -> Request:  # noqa: PLR0911
    match command:
        case Power(on):
            return _execute(device, f"sw={'on' if on else 'off'}&pd=")
        case Brightness(percent) | ShutterPosition(percent):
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
        case Shutter(movement):
            return _execute(device, f"shutter={movement}")
        case Setpoint(celsius):
            hundredths = int(100 * _setpoint(celsius))
            return _thermostat(device, "t_setpoint", thermo_setpoint=hundredths)
        case TemperatureOffset(celsius):
            tenths = int(10 * _offset(celsius))
            return _thermostat(device, "t_offset", thermo_offset=tenths)
        case PressButton(number):
            if f"mode_{number}" not in device.values:
                raise LupusecCommandError(f"Device {device.id} has no button {number}")
            return Request(
                "/action/deviceDoUPICPost",
                {"id": device.panel_id, "mode": str(number)},
            )
        case SetAlarmMode(area, mode):
            return Request(
                "/action/panelCondPost", {"area": str(area), "mode": str(int(mode))}
            )
        case MoveLock(action):
            return Request(
                "/action/nukiCmd",
                {"id": device.panel_id, "action": str(int(action))},
            )


def expected_after(command: Command) -> tuple[Expected, ...]:  # noqa: PLR0911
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
        case Setpoint(celsius):
            return (Expected("set_temperature", _setpoint(celsius)),)
        case SetThermostatMode(ThermostatMode.OFF):
            return (Expected("off", True),)
        case SetThermostatMode(mode):
            return (Expected("off", False), Expected("mode", int(mode == "auto")))
        case TemperatureOffset(celsius):
            return (Expected("thermo_offset", _offset(celsius)),)
        case MoveLock(action):
            locking = action is LockAction.LOCK
            moving = NukiState.LOCKING if locking else NukiState.UNLOCKING
            return (Expected("nuki_state", moving),)
        # A shutter takes its time and may be stopped on the way, see cover.py.
        case Shutter() | ShutterPosition() | PressButton():
            return ()
        case SetAlarmMode():  # must never have any, see expectations.py
            return ()


def lock_result(command: MoveLock) -> Expected | None:
    """What the panel reports some time after a lock has finished moving.

    ``None`` after opening: the state then depends on the lock's settings.
    """
    match command.action:
        case LockAction.LOCK:
            return Expected("nuki_state", NukiState.LOCKED)
        case LockAction.UNLOCK:
            return Expected("nuki_state", NukiState.UNLOCKED, also=NukiState.DOOR_OPEN)
        case LockAction.OPEN:
            return None


def hold_time(command: Command) -> float | None:
    """How long to show the expected values; ``None`` for the usual time."""
    if isinstance(command, MoveLock):
        return LOCK_HOLD
    return SLOW_HOLD if isinstance(command, _LIGHT_VALUES) else None


def includes(done: Command, new: Command) -> bool:
    """Whether ``new``, right after ``done``, has nothing left to do."""
    if isinstance(new, _EACH_COUNTS):
        return False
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
    if isinstance(new, Color | ColorTemperature):
        return isinstance(old, Color | ColorTemperature)
    if isinstance(new, Shutter | ShutterPosition):
        return isinstance(old, Shutter | ShutterPosition)
    # Each mode of a thermostat builds on the one before it.
    return type(new) is type(old) and not isinstance(
        new, (SetThermostatMode, *_EACH_COUNTS)
    )


def _setpoint(celsius: float) -> float:
    return _half_degrees(min(MAX_SETPOINT, max(MIN_SETPOINT, celsius)))


def _offset(celsius: float) -> float:
    return min(MAX_OFFSET, max(-MAX_OFFSET, _half_degrees(celsius)))


def _half_degrees(celsius: float) -> float:
    return math.floor(2 * celsius + 0.5) / 2


def _thermostat(device: Device, act: str, **value: int) -> Request:
    return Request(
        "/action/deviceEditThermoPost",
        {"id": device.panel_id, "act": act, **{k: str(v) for k, v in value.items()}},
    )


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
