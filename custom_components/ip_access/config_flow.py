"""Configure IP Access using one form for setup and subsequent edits."""

from pathlib import Path

import probatio

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlowWithReload
from homeassistant.core import callback
from homeassistant.data_entry_flow import section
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
from homeassistant.helpers.storage import Store

from .const import (
    CONF_ACCOUNT_DIAGNOSTICS,
    CONF_DASHBOARD,
    CONF_EVENT_LOOKUPS,
    CONF_EXCLUDE,
    CONF_EXCLUDE_CLIENTS,
    CONF_IMPORT_HISTORY,
    CONF_NOTIFY,
    CONF_PROVIDER,
    CONF_RETENTION,
    CONF_TRACKED_CLIENTS,
    CONF_TRACKED_USERS,
    DOMAIN,
    LEGACY_OUTFILE,
    LEGACY_STORAGE_KEY,
)
from .providers import PROVIDERS
from .settings import EXCLUSIONS, GEO_OFF, INDIVIDUAL, PRIVACY, form_values, from_form


def _has_history(store_path: str, yaml_path: str) -> bool:
    """Only offer a one-time import if an Authenticated file exists."""
    return Path(store_path).is_file() or Path(yaml_path).is_file()


def _form(values: dict, users: list, errors: dict, offer_import: bool) -> probatio.Schema:
    """Keep optional settings collapsed unless a field needs attention."""
    excluded = values[EXCLUSIONS]
    individual = values[INDIVIDUAL]
    privacy = values[PRIVACY]
    active = [user for user in users if user.is_active and not user.system_generated]
    choices = [
        SelectOptionDict(value=user.id, label=user.name or "Unnamed user") for user in active
    ]
    eligible = {user.id for user in active}
    selected = individual.get(CONF_TRACKED_USERS, [])
    # A temporary outage must not clear a selection when another option changes.
    for uid in selected:
        if uid not in eligible:
            choices.append(SelectOptionDict(value=uid, label=f"Unavailable user ({uid[:8]})"))
    extra = {}
    if offer_import:
        option = probatio.Optional(
            CONF_IMPORT_HISTORY, default=privacy.get(CONF_IMPORT_HISTORY, False)
        )
        extra[option] = BooleanSelector()
    clients = set(individual.get(CONF_TRACKED_CLIENTS, [])) | {
        token.client_id for user in active
        for token in user.refresh_tokens.values() if token.client_id
    }
    providers = [
        SelectOptionDict(value=GEO_OFF, label="Off (keep IP addresses local)"),
        *(SelectOptionDict(value=key, label=url.split("/")[2]) for key, url in PROVIDERS.items()),
    ]
    return probatio.Schema(
        {
            probatio.Required(CONF_NOTIFY, default=values[CONF_NOTIFY]): BooleanSelector(),
            probatio.Required(EXCLUSIONS): section(
                probatio.Schema({
                    probatio.Optional(
                        key, description={"suggested_value": excluded.get(key, "")}
                    ): TextSelector(TextSelectorConfig(multiline=True))
                    for key in (CONF_EXCLUDE, CONF_EXCLUDE_CLIENTS)
                }),
                {"collapsed": not errors},
            ),
            probatio.Required(INDIVIDUAL): section(
                probatio.Schema({
                    probatio.Optional(
                        CONF_TRACKED_USERS, description={"suggested_value": selected}
                    ): SelectSelector(
                        SelectSelectorConfig(options=choices, multiple=True, sort=True)
                    ),
                    probatio.Optional(
                        CONF_TRACKED_CLIENTS,
                        description={"suggested_value": individual.get(CONF_TRACKED_CLIENTS, [])},
                    ): SelectSelector(
                        SelectSelectorConfig(options=sorted(clients), multiple=True)
                    ),
                }),
                {"collapsed": errors.get("base") != "excluded_client"},
            ),
            probatio.Required(PRIVACY): section(
                probatio.Schema({
                    **extra,
                    probatio.Optional(
                        CONF_DASHBOARD, default=privacy.get(CONF_DASHBOARD, False)
                    ): BooleanSelector(),
                    probatio.Required(
                        CONF_RETENTION, default=privacy[CONF_RETENTION]
                    ): NumberSelector(
                        NumberSelectorConfig(min=1, max=3650, step=1, mode=NumberSelectorMode.BOX)
                    ),
                    probatio.Required(
                        CONF_PROVIDER, default=privacy[CONF_PROVIDER]
                    ): SelectSelector(SelectSelectorConfig(options=providers)),
                    probatio.Required(
                        CONF_EVENT_LOOKUPS, default=privacy.get(CONF_EVENT_LOOKUPS, False)
                    ): BooleanSelector(),
                    probatio.Required(
                        CONF_ACCOUNT_DIAGNOSTICS, default=privacy[CONF_ACCOUNT_DIAGNOSTICS]
                    ): BooleanSelector(),
                }),
                {"collapsed": True},
            ),
        }
    )


async def _settings_step(
    flow: ConfigFlow | OptionsFlowWithReload,
    step: str,
    settings: dict,
    user_input: dict | None,
) -> ConfigFlowResult:
    """Validate both forms identically and keep entered values on a retry."""
    errors = {}
    if user_input is not None:
        try:
            data = from_form(user_input, settings)
        except ValueError:
            errors["base"] = "invalid_network"
        else:
            if set(data[CONF_TRACKED_CLIENTS]).intersection(data[CONF_EXCLUDE_CLIENTS]):
                errors["base"] = "excluded_client"
            elif isinstance(flow, ConfigFlow):
                entry_data = {}
                if user_input[PRIVACY].get(CONF_IMPORT_HISTORY):
                    entry_data[CONF_IMPORT_HISTORY] = True
                return flow.async_create_entry(title="IP Access", data=entry_data, options=data)
            else:
                return flow.async_create_entry(data=data)
    offer_import = False
    if isinstance(flow, ConfigFlow):
        legacy = Store(flow.hass, 1, LEGACY_STORAGE_KEY, private=True, read_only=True)
        offer_import = await flow.hass.async_add_executor_job(
            _has_history, legacy.path, flow.hass.config.path(LEGACY_OUTFILE)
        )
    users = await flow.hass.auth.async_get_users()
    return flow.async_show_form(
        step_id=step,
        data_schema=_form(user_input or form_values(settings), users, errors, offer_import),
        errors=errors,
    )


class IPAccessConfigFlow(ConfigFlow, domain=DOMAIN):
    """Configure one instance per Home Assistant installation."""

    VERSION = 1
    MINOR_VERSION = 3

    async def async_step_user(self, user_input: dict | None = None) -> ConfigFlowResult:
        """Create the integration from the UI."""
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        return await _settings_step(self, "user", {}, user_input)

    async def async_step_import(self, import_data: dict) -> ConfigFlowResult:
        """Associate an existing YAML platform with a config entry."""
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title="IP Access", data={}, options=import_data)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlowWithReload:
        """Open the settings for an existing entry."""
        return IPAccessOptionsFlow()


class IPAccessOptionsFlow(OptionsFlowWithReload):
    """Edit settings and reload the integration."""

    async def async_step_init(self, user_input: dict | None = None) -> ConfigFlowResult:
        """Save changed options."""
        settings = self.config_entry.data | self.config_entry.options
        return await _settings_step(self, "init", settings, user_input)
