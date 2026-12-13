"""Set up IP Access from the UI or import an existing YAML sensor."""

from ipaddress import ip_network

import probatio

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlowWithReload
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
    TextSelectorConfig,
)

from .const import (
    CONF_ACCOUNT_DIAGNOSTICS,
    CONF_EXCLUDE,
    CONF_EXCLUDE_CLIENTS,
    CONF_GEOLOCATION,
    CONF_LEGACY_DIAGNOSTICS,
    CONF_NOTIFY,
    CONF_PROVIDER,
    CONF_RETENTION,
    CONF_TRACKED_CLIENTS,
    CONF_TRACKED_USERS,
    DEFAULT_PROVIDER,
    DEFAULT_RETENTION,
    DOMAIN,
)
from .providers import PROVIDERS


def validate_networks(values: list[str]) -> list[str]:
    """Validate IP exclusions during setup."""
    try:
        return [str(ip_network(value.strip(), strict=False)) for value in values if value.strip()]
    except ValueError as err:
        raise probatio.Invalid("Invalid IP address or CIDR range") from err


def _form(settings: dict) -> probatio.Schema:
    return probatio.Schema(
        {
            probatio.Required(CONF_NOTIFY, default=settings.get(CONF_NOTIFY, True)): BooleanSelector(),
            probatio.Optional(CONF_EXCLUDE, default="\n".join(settings.get(CONF_EXCLUDE, []))): TextSelector(
                TextSelectorConfig(multiline=True)
            ),
            probatio.Optional(CONF_EXCLUDE_CLIENTS, default="\n".join(settings.get(CONF_EXCLUDE_CLIENTS, []))): TextSelector(
                TextSelectorConfig(multiline=True)
            ),
            probatio.Required(CONF_GEOLOCATION, default=settings.get(CONF_GEOLOCATION, False)): BooleanSelector(),
            probatio.Required(CONF_PROVIDER, default=settings.get(CONF_PROVIDER, DEFAULT_PROVIDER)): SelectSelector(
                SelectSelectorConfig(options=list(PROVIDERS))
            ),
            probatio.Required(CONF_RETENTION, default=settings.get(CONF_RETENTION, DEFAULT_RETENTION)): NumberSelector(
                NumberSelectorConfig(min=1, max=3650, step=1, mode=NumberSelectorMode.BOX)
            ),
        }
    )


def _from_form(settings: dict) -> dict:
    return {
        **settings,
        CONF_EXCLUDE: validate_networks(settings.get(CONF_EXCLUDE, "").splitlines()),
        CONF_EXCLUDE_CLIENTS: [
            line.strip()
            for line in settings.get(CONF_EXCLUDE_CLIENTS, "").splitlines()
            if line.strip()
        ],
        CONF_RETENTION: int(settings[CONF_RETENTION]),
    }


class IPAccessConfigFlow(ConfigFlow, domain=DOMAIN):
    """Configure one instance of IP Access per Home Assistant installation."""

    VERSION = 1
    MINOR_VERSION = 2

    async def async_step_user(self, user_input: dict | None = None) -> ConfigFlowResult:
        """Create the integration from the UI."""
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        errors = {}
        if user_input is not None:
            try:
                settings = _from_form(user_input)
            except probatio.Invalid:
                errors[CONF_EXCLUDE] = "invalid_network"
            else:
                return self.async_create_entry(title="IP Access", data=settings)
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(_form({}), user_input),
            errors=errors,
        )

    async def async_step_import(self, import_data: dict) -> ConfigFlowResult:
        """Associate an existing YAML platform with a config entry."""
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title="IP Access", data=import_data)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlowWithReload:
        """Open the options form for an existing entry."""
        return IPAccessOptionsFlow()


class IPAccessOptionsFlow(OptionsFlowWithReload):
    """Edit settings and reload the integration."""

    async def async_step_init(self, user_input: dict | None = None) -> ConfigFlowResult:
        """Save changed options."""
        errors = {}
        if user_input is not None:
            try:
                settings = _from_form(user_input)
            except probatio.Invalid:
                errors[CONF_EXCLUDE] = "invalid_network"
            else:
                return self.async_create_entry(data=settings)
        settings = self.config_entry.data | self.config_entry.options
        users = await self.hass.auth.async_get_users()
        choices = [
            SelectOptionDict(value=user.id, label=user.name or "Unnamed user")
            for user in users
            if user.is_active and not user.system_generated
        ]
        eligible_ids = {choice["value"] for choice in choices}
        selected = [
            user_id for user_id in settings.get(CONF_TRACKED_USERS, [])
            if user_id in eligible_ids
        ]
        client_choices = set(settings.get(CONF_TRACKED_CLIENTS, [])) | {
            token.client_id for user in users if user.is_active and not user.system_generated
            for token in user.refresh_tokens.values() if token.client_id
        }
        schema = _form(settings).extend(
            {
                probatio.Optional(CONF_TRACKED_USERS, default=selected): SelectSelector(
                    SelectSelectorConfig(options=choices, multiple=True, sort=True)
                ),
                probatio.Optional(
                    CONF_TRACKED_CLIENTS, default=settings.get(CONF_TRACKED_CLIENTS, [])
                ): SelectSelector(
                    SelectSelectorConfig(options=sorted(client_choices), multiple=True)
                ),
                probatio.Optional(
                    CONF_ACCOUNT_DIAGNOSTICS, default=settings.get(CONF_ACCOUNT_DIAGNOSTICS, False)
                ): BooleanSelector(),
            }
        )
        if CONF_LEGACY_DIAGNOSTICS in settings:
            schema = schema.extend(
                {
                    probatio.Optional(
                        CONF_LEGACY_DIAGNOSTICS, default=settings[CONF_LEGACY_DIAGNOSTICS]
                    ): BooleanSelector(),
                }
            )
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
        )
