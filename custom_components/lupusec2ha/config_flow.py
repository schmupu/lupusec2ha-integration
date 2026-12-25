"""Config flow of the lupusec2ha integration."""

from collections.abc import Mapping
import logging
from typing import Any, override

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
    OptionsFlowWithReload,
)
from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_SCAN_INTERVAL,
    CONF_SSL,
    CONF_USERNAME,
)
from homeassistant.core import callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
import probatio

from .api.errors import LupusecAuthError, LupusecConnectionError, LupusecError
from .const import (
    CONF_CONTROLS,
    CONF_INSTANCE,
    DEFAULT_CONTROLS,
    DEFAULT_INSTANCE,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_USERNAME,
    DOMAIN,
    MAX_SCAN_INTERVAL,
    Control,
)
from .coordinator import create_client

_LOGGER = logging.getLogger(__name__)

_PASSWORD = TextSelector(
    TextSelectorConfig(type=TextSelectorType.PASSWORD, autocomplete="current-password")
)
_CONNECTION = {
    probatio.Required(CONF_HOST): cv.string,
    probatio.Required(CONF_PORT, default=80): cv.port,
    probatio.Required(CONF_SSL, default=False): cv.boolean,
    probatio.Required(CONF_USERNAME, default=DEFAULT_USERNAME): cv.string,
}
_USER_SCHEMA = probatio.Schema(
    {**_CONNECTION, probatio.Required(CONF_PASSWORD): _PASSWORD}
)
# Left empty, the saved password stays.
_RECONFIGURE_SCHEMA = probatio.Schema(
    {**_CONNECTION, probatio.Optional(CONF_PASSWORD): _PASSWORD}
)
_REAUTH_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_USERNAME): cv.string,
        probatio.Required(CONF_PASSWORD): _PASSWORD,
    }
)
_OPTIONS_SCHEMA = probatio.Schema(
    {
        probatio.Required(
            CONF_SCAN_INTERVAL, default=DEFAULT_SCAN_INTERVAL
        ): probatio.All(
            NumberSelector(
                NumberSelectorConfig(
                    min=1,
                    max=MAX_SCAN_INTERVAL,
                    step=1,
                    unit_of_measurement="s",
                    mode=NumberSelectorMode.BOX,
                )
            ),
            probatio.Coerce(int),
        ),
        probatio.Required(
            CONF_CONTROLS, default=[str(control) for control in DEFAULT_CONTROLS]
        ): SelectSelector(
            SelectSelectorConfig(
                options=[str(control) for control in Control],
                multiple=True,
                mode=SelectSelectorMode.LIST,
                translation_key="controls",
            )
        ),
    }
)


def _without_password(data: Mapping[str, Any]) -> dict[str, Any]:
    """Never send a password back to the browser."""
    return {key: value for key, value in data.items() if key != CONF_PASSWORD}


class LupusecConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up a panel."""

    VERSION = 1

    @staticmethod
    @callback
    @override
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow."""
        return LupusecOptionsFlow()

    @override
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for address and login."""
        errors: dict[str, str] = {}
        if user_input is not None:
            data = _stripped(user_input)
            self._async_abort_entries_match({CONF_HOST: data[CONF_HOST]})
            if not (errors := await self._async_check(data)):
                return self.async_create_entry(
                    title="Lupusec", data=data | {CONF_INSTANCE: self._free_instance()}
                )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                _USER_SCHEMA, _without_password(user_input or {})
            ),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change address or login."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            changes = _stripped(user_input)
            if not changes.get(CONF_PASSWORD):
                changes.pop(CONF_PASSWORD, None)
            if changes[CONF_HOST] != entry.data[CONF_HOST]:
                self._async_abort_entries_match({CONF_HOST: changes[CONF_HOST]})
            if not (errors := await self._async_check({**entry.data, **changes})):
                return self.async_update_reload_and_abort(entry, data_updates=changes)
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                _RECONFIGURE_SCHEMA, _without_password(user_input or entry.data)
            ),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """The panel refused the login."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the login again."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None and not (
            errors := await self._async_check({**entry.data, **user_input})
        ):
            return self.async_update_reload_and_abort(entry, data_updates=user_input)
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=self.add_suggested_values_to_schema(
                _REAUTH_SCHEMA, _without_password(user_input or entry.data)
            ),
            errors=errors,
        )

    async def _async_check(self, data: Mapping[str, Any]) -> dict[str, str]:
        """Read the panel state once."""
        try:
            client = create_client(self.hass, data)
        except ValueError:
            return {CONF_HOST: "invalid_host"}
        try:
            await client.async_get_panel()
        except LupusecAuthError:
            return {"base": "invalid_auth"}
        except LupusecConnectionError:
            return {"base": "cannot_connect"}
        except LupusecError as err:
            _LOGGER.debug("Not a usable panel: %s", err)
            return {"base": "invalid_response"}
        return {}

    def _free_instance(self) -> str:
        """The add-on's default for the first panel, so that its entities can move."""
        used = {
            entry.data.get(CONF_INSTANCE)
            for entry in self._async_current_entries(include_ignore=False)
        }
        instance, number = DEFAULT_INSTANCE, 2
        while instance in used:
            instance = f"{DEFAULT_INSTANCE}_{number}"
            number += 1
        return instance


class LupusecOptionsFlow(OptionsFlowWithReload):
    """Change the options."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the poll interval and the controls."""
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                _OPTIONS_SCHEMA, self.config_entry.options
            ),
        )


def _stripped(user_input: dict[str, Any]) -> dict[str, Any]:
    return user_input | {CONF_HOST: user_input[CONF_HOST].strip()}
