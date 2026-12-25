"""Dimmers and Hue lights."""

from dataclasses import dataclass
from typing import Any, Final, override

from homeassistant.components.light import LightEntity, LightEntityDescription
from homeassistant.components.light.const import (
    ATTR_BRIGHTNESS,
    ATTR_COLOR_TEMP_KELVIN,
    ATTR_HS_COLOR,
    ColorMode,
)
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api.commands import (
    MAX_KELVIN,
    MIN_KELVIN,
    Brightness,
    Color,
    ColorTemperature,
    Command,
    Power,
)
from .api.models import Device
from .const import Control
from .coordinator import LupusecConfigEntry, LupusecCoordinator
from .entity import LupusecDescription, LupusecEntity, async_add_lupusec_entities, value

PARALLEL_UPDATES = 0  # the commander takes care of the order

_FULL: Final = 255
_CMODE_TEMPERATURE: Final = 2


@dataclass(frozen=True, kw_only=True)
class LupusecLightDescription(LupusecDescription, LightEntityDescription):
    """Describes a light."""

    color_modes: frozenset[ColorMode]


def _light(*color_modes: ColorMode) -> LupusecLightDescription:
    return LupusecLightDescription(
        key="light",
        control=Control.LIGHT,
        value_fn=value("status_ex"),
        color_modes=frozenset(color_modes),
    )


_FAMILIES: Final = {
    "type_dimmer": (_light(ColorMode.BRIGHTNESS),),
    "type_hue": (_light(ColorMode.HS, ColorMode.COLOR_TEMP),),
}


def descriptions(device: Device) -> tuple[LupusecLightDescription, ...]:
    """All lights a device can have."""
    return _FAMILIES.get(device.family, ())


async def async_setup_entry(
    hass: HomeAssistant,
    entry: LupusecConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Create the lights."""
    async_add_lupusec_entities(
        entry, async_add_entities, Platform.LIGHT, LupusecLight, descriptions
    )


class LupusecLight(LupusecEntity, LightEntity):
    """A dimmer, or a Hue light with colours."""

    _attr_name = None
    _attr_min_color_temp_kelvin = MIN_KELVIN
    _attr_max_color_temp_kelvin = MAX_KELVIN
    entity_description: LupusecLightDescription

    def __init__(
        self,
        coordinator: LupusecCoordinator,
        device: Device,
        description: LupusecLightDescription,
    ) -> None:
        """Initialize."""
        super().__init__(coordinator, device, description)
        self._attr_supported_color_modes = set(description.color_modes)

    def _number(self, key: str) -> float | None:
        current = self.device.values.get(key) if self.device else None
        return current if isinstance(current, int | float) else None

    @property
    @override
    def is_on(self) -> bool | None:
        current = self.panel_value
        return None if current is None else bool(current)

    @property
    @override
    def brightness(self) -> int | None:
        level = self._number("level")
        return None if level is None else min(round(level * _FULL / 100), _FULL)

    @property
    @override
    def color_mode(self) -> ColorMode:
        if ColorMode.HS not in self.entity_description.color_modes:
            return ColorMode.BRIGHTNESS
        if self._number("hue_cmode") == _CMODE_TEMPERATURE:
            return ColorMode.COLOR_TEMP
        return ColorMode.HS

    @property
    @override
    def hs_color(self) -> tuple[float, float] | None:
        hue, saturation = self._number("hue"), self._number("sat")
        return None if hue is None or saturation is None else (hue, saturation)

    @property
    @override
    def color_temp_kelvin(self) -> int | None:
        kelvin = self._number("ctempk")
        return None if kelvin is None else round(kelvin)

    @override
    async def async_turn_on(self, **kwargs: Any) -> None:
        commands: list[Command] = []
        if color := kwargs.get(ATTR_HS_COLOR):
            commands.append(Color(*color))
        elif kelvin := kwargs.get(ATTR_COLOR_TEMP_KELVIN):
            commands.append(
                ColorTemperature(min(MAX_KELVIN, max(MIN_KELVIN, round(kelvin))))
            )
        if brightness := kwargs.get(ATTR_BRIGHTNESS):
            commands.append(Brightness(max(1, round(brightness * 100 / _FULL))))
        # Brightness and colour switch the light on by themselves.
        await self.async_send(*commands or [Power(True)])

    @override
    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.async_send(Power(False))
