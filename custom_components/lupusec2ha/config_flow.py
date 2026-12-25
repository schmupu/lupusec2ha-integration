"""Config flow of the lupusec2ha integration."""

import asyncio
from collections.abc import Callable, Coroutine, Mapping
import logging
from typing import Any, Final, override

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigEntryState,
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
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
import probatio

from .alarm_code import hash_code
from .api.errors import LupusecAuthError, LupusecConnectionError, LupusecError
from .const import (
    CONF_ALARM_CODE,
    CONF_CONTROLS,
    CONF_DOOR_CONTACTS,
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
from .errors import MigrationError
from .migration import (
    Plan,
    Result,
    async_addon_entry,
    async_has_moved,
    async_plan,
    async_to_integration,
    async_to_mqtt,
)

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
_CODE: Final = TextSelector(
    TextSelectorConfig(type=TextSelectorType.PASSWORD, autocomplete="new-password")
)
_CONFIRM_SCHEMA = probatio.Schema(
    {probatio.Required("confirm", default=False): cv.boolean}
)
_SHOWN: Final = 20
"""Longest list in a dialog; the log has all of it."""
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
        except LupusecConnectionError as err:
            _LOGGER.warning("Cannot connect to the panel: %s", err)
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
    """Change the options, or move the entities of the add-on."""

    def __init__(self) -> None:
        """Initialize."""
        self._new: dict[str, Any] = {}
        """The new options."""
        self._data: dict[str, Any] | None = None
        """The new data of the entry, if the alarm code changes."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Offer the move only to those who have something to move."""
        if await async_has_moved(self.hass, self.config_entry):
            return self.async_show_menu(
                step_id="init", menu_options=["settings", "to_mqtt"]
            )
        if async_addon_entry(self.hass, self.config_entry):
            return self.async_show_menu(
                step_id="init", menu_options=["settings", "to_integration"]
            )
        return await self.async_step_settings()

    async def async_step_to_integration(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show what would happen, then take the entities over from the add-on."""
        errors: dict[str, str] = {}
        try:
            plan = await async_plan(self.hass, self.config_entry)
            if user_input is not None:
                if plan.obstacle:
                    errors["base"] = plan.obstacle
                elif not user_input["confirm"]:
                    errors["confirm"] = "not_confirmed"
                else:
                    return await self._async_move(async_to_integration, "moved")
        except MigrationError as err:
            return self.async_abort(reason=err.reason)
        return self.async_show_form(
            step_id="to_integration",
            data_schema=_CONFIRM_SCHEMA,
            description_placeholders=_report(plan),
            errors=errors,
        )

    async def async_step_to_mqtt(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Give the entities back to the add-on."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input["confirm"]:
                try:
                    return await self._async_move(async_to_mqtt, "moved_back")
                except MigrationError as err:
                    return self.async_abort(reason=err.reason)
            errors["confirm"] = "not_confirmed"
        return self.async_show_form(
            step_id="to_mqtt", data_schema=_CONFIRM_SCHEMA, errors=errors
        )

    async def _async_move(
        self,
        move: Callable[[HomeAssistant, ConfigEntry], Coroutine[Any, Any, Result]],
        reason: str,
    ) -> ConfigFlowResult:
        # Closing the browser must not stop it halfway.
        result = await asyncio.shield(
            self.hass.async_create_task(move(self.hass, self.config_entry))
        )
        return self.async_abort(
            reason=reason,
            description_placeholders={
                "entities": str(result.entities),
                "devices": str(result.devices),
                "homekit": str(result.homekit),
                "differences": _listed(result.differences),
            },
        )

    async def async_step_settings(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the poll interval and the controls."""
        if user_input is not None:
            self._new = {**self.config_entry.options, **user_input}
            if Control.ALARM in self._new[CONF_CONTROLS]:
                return await self.async_step_alarm_code()
            return await self.async_step_door_contacts()
        return self.async_show_form(
            step_id="settings",
            data_schema=self.add_suggested_values_to_schema(
                _OPTIONS_SCHEMA, self.config_entry.options
            ),
        )

    async def async_step_alarm_code(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the code to arm and disarm; only its hash is kept."""
        data = self.config_entry.data
        fields: dict[Any, Any] = {probatio.Optional("new_code"): _CODE}
        if CONF_ALARM_CODE in data:
            fields[probatio.Required("remove_code", default=False)] = cv.boolean
        errors: dict[str, str] = {}
        if user_input is not None:
            code = user_input.get("new_code")
            remove = user_input.get("remove_code", False)
            if code and remove:
                errors["base"] = "code_or_remove"
            else:
                if code:
                    hashed = await self.hass.async_add_executor_job(hash_code, code)
                    self._data = {**data, CONF_ALARM_CODE: hashed}
                elif remove:
                    self._data = {k: v for k, v in data.items() if k != CONF_ALARM_CODE}
                return await self.async_step_door_contacts()
        return self.async_show_form(
            step_id="alarm_code", data_schema=probatio.Schema(fields), errors=errors
        )

    async def async_step_door_contacts(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask which contact is at the door of a lock."""
        entry = self.config_entry
        if (
            Control.LOCK not in self._new[CONF_CONTROLS]
            or entry.state is not ConfigEntryState.LOADED
        ):
            return self._finish()
        devices = entry.runtime_data.data.devices.values()
        # A field without a translation is shown with its key.
        locks = {
            f"{device.name} ({device.id})": device.id
            for device in devices
            if device.family == "type_nuki"
        }
        contacts = [
            SelectOptionDict(value=device.id, label=f"{device.name} ({device.id})")
            for device in devices
            if device.family == "type_contact"
        ]
        if not locks or not contacts:
            return self._finish()
        if user_input is not None:
            self._new[CONF_DOOR_CONTACTS] = {
                locks[field]: contact for field, contact in user_input.items()
            }
            return self._finish()
        links = self._new.get(CONF_DOOR_CONTACTS, {})
        selector = SelectSelector(
            SelectSelectorConfig(options=contacts, mode=SelectSelectorMode.DROPDOWN)
        )
        schema = probatio.Schema(
            {probatio.Optional(field): selector for field in locks}
        )
        return self.async_show_form(
            step_id="door_contacts",
            data_schema=self.add_suggested_values_to_schema(
                schema,
                {field: links.get(device_id) for field, device_id in locks.items()},
            ),
        )

    @callback
    def _finish(self) -> ConfigFlowResult:
        entry = self.config_entry
        if self._data is not None:
            self.hass.config_entries.async_update_entry(entry, data=self._data)
            if self._new == entry.options:  # otherwise the flow manager reloads
                self.hass.config_entries.async_schedule_reload(entry.entry_id)
        return self.async_create_entry(data=self._new)


def _listed(items: list[str]) -> str:
    """Return a Markdown list; a dash if there is nothing."""
    lines = [f"- `{item}`" for item in items[:_SHOWN]]
    if len(items) > _SHOWN:
        lines.append(f"- … (+{len(items) - _SHOWN})")
    return "\n".join(lines) or "–"  # noqa: RUF001


def _report(plan: Plan) -> dict[str, str]:
    return {
        "entities": str(len(plan.entity_ids)),
        "devices": str(len(plan.device_ids)),
        "duplicates": str(plan.duplicates),
        "homekit": str(plan.homekit),
        "without_match": _listed(plan.without_match),
        "by_device_id": _listed(plan.by_device_id),
        "risky": _listed(plan.risky),
        "controls": ", ".join(sorted(plan.controls)) or "–",  # noqa: RUF001
    }


def _stripped(user_input: dict[str, Any]) -> dict[str, Any]:
    return user_input | {CONF_HOST: user_input[CONF_HOST].strip()}
