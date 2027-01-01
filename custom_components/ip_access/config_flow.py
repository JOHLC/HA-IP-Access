"""Short onboarding and independent, task-based IP Access options."""

from collections import Counter
from pathlib import Path

import probatio
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    BooleanSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
)
from homeassistant.helpers.storage import Store

from .activity import client_context, client_label
from .const import (
    CONF_ACCOUNT_DIAGNOSTICS,
    CONF_DASHBOARD,
    CONF_DNS,
    CONF_EVENT_LOOKUPS,
    CONF_EXCLUDE,
    CONF_EXCLUDE_CLIENTS,
    CONF_GEOLOCATION,
    CONF_IMPORT_HISTORY,
    CONF_LOG_DAYS,
    CONF_NOTIFY,
    CONF_PROVIDER,
    CONF_RECORD,
    CONF_RETENTION,
    CONF_TRACKED_CLIENTS,
    CONF_TRACKED_USERS,
    DOMAIN,
    LEGACY_OUTFILE,
    LEGACY_STORAGE_KEY,
)
from .journal import MAX_DAYS
from .providers import PROVIDERS
from .settings import defaults, networks

MENU = ["dashboard", "notifications", "location", "users", "exclusions"]


def _has_history(store_path: str, yaml_path: str) -> bool:
    return Path(store_path).is_file() or Path(yaml_path).is_file()


def _days(maximum: int) -> NumberSelector:
    return NumberSelector(
        NumberSelectorConfig(
            min=1,
            max=maximum,
            step=1,
            mode=NumberSelectorMode.BOX,
        )
    )


def _status(hass) -> dict[str, str]:
    enabled = getattr(hass.data.get("system_log"), "fire_event", False)
    return {
        "monitoring": (
            "Rejected request monitoring is active."
            if enabled
            else "Rejected requests are not monitored. Enable `system_log.fire_event` in "
            "Home Assistant and restart Core to include them."
        )
    }


def _multi(options: list[SelectOptionDict], *, custom: bool = False) -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(
            options=options,
            multiple=True,
            sort=True,
            mode=SelectSelectorMode.DROPDOWN,
            custom_value=custom,
        )
    )


def _apps(users: list, settings: dict) -> list[SelectOptionDict]:
    clients = {
        token.client_id
        for user in users
        for token in user.refresh_tokens.values()
        if token.client_id
    }
    clients.update(settings[CONF_TRACKED_CLIENTS])
    clients.update(settings[CONF_EXCLUDE_CLIENTS])
    labels = {client: client_label(client) for client in clients if client}
    counts = Counter(labels.values())
    return [
        SelectOptionDict(
            value=key,
            label=label
            if counts[label] == 1
            else f"{label} ({client_context(key)['client_id_hash'][:8]})",
        )
        for key, label in sorted(labels.items())
    ]


class IPAccessConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up local monitoring without asking about optional cloud services."""

    VERSION = 1
    MINOR_VERSION = 4

    async def async_step_user(self, user_input: dict | None = None) -> ConfigFlowResult:
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        if user_input is not None:
            data = {CONF_IMPORT_HISTORY: True} if user_input.get(CONF_IMPORT_HISTORY) else {}
            options = defaults(
                {CONF_NOTIFY: user_input[CONF_NOTIFY], CONF_DASHBOARD: user_input[CONF_DASHBOARD]}
            )
            return self.async_create_entry(title="IP Access", data=data, options=options)
        fields = {
            probatio.Required(CONF_DASHBOARD, default=False): BooleanSelector(),
            probatio.Required(CONF_NOTIFY, default=True): BooleanSelector(),
        }
        legacy = Store(self.hass, 1, LEGACY_STORAGE_KEY, private=True, read_only=True)
        if await self.hass.async_add_executor_job(
            _has_history, legacy.path, self.hass.config.path(LEGACY_OUTFILE)
        ):
            fields[probatio.Optional(CONF_IMPORT_HISTORY, default=False)] = BooleanSelector()
        return self.async_show_form(
            step_id="user",
            data_schema=probatio.Schema(fields),
            description_placeholders=_status(self.hass),
        )

    async def async_step_import(self, import_data: dict) -> ConfigFlowResult:
        """Associate an existing YAML platform with a config entry."""
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title="IP Access", data={}, options=import_data)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlowWithReload:
        return IPAccessOptionsFlow()


class IPAccessOptionsFlow(OptionsFlowWithReload):
    """Persist only the task being edited. Never reset another page on submit."""

    @property
    def settings(self) -> dict:
        return defaults(self.config_entry.data | self.config_entry.options)

    def _save(self, changes: dict) -> ConfigFlowResult:
        return self.async_create_entry(data=dict(self.config_entry.options) | changes)

    async def async_step_init(self, user_input=None) -> ConfigFlowResult:
        return self.async_show_menu(step_id="init", menu_options=MENU)

    async def async_step_dashboard(self, user_input=None) -> ConfigFlowResult:
        current = self.settings
        if user_input is not None:
            self._dashboard = dict(user_input)
            self._clear = self._dashboard.pop("clear_log", False)
            self._dashboard[CONF_LOG_DAYS] = int(self._dashboard[CONF_LOG_DAYS])
            if self._clear or self._dashboard[CONF_LOG_DAYS] < current[CONF_LOG_DAYS]:
                return await self.async_step_confirm_log()
            return self._save(self._dashboard)
        return self.async_show_form(
            step_id="dashboard",
            data_schema=probatio.Schema(
                {
                    probatio.Required(
                        CONF_DASHBOARD, default=current[CONF_DASHBOARD]
                    ): BooleanSelector(),
                    probatio.Required(CONF_RECORD, default=current[CONF_RECORD]): BooleanSelector(),
                    probatio.Required(CONF_LOG_DAYS, default=current[CONF_LOG_DAYS]): _days(
                        MAX_DAYS
                    ),
                    probatio.Optional("clear_log", default=False): BooleanSelector(),
                }
            ),
        )

    async def async_step_confirm_log(self, user_input=None) -> ConfigFlowResult:
        if user_input is not None:
            if not user_input.get("confirm"):
                return await self.async_step_dashboard()
            if self._clear:
                coordinator = getattr(self.config_entry, "runtime_data", None)
                if coordinator is None:
                    return self.async_abort(reason="not_loaded")
                await coordinator.async_clear_log()
            return self._save(self._dashboard)
        operation = (
            "Delete all saved IP Access events and map points"
            if self._clear
            else f"Delete events older than {self._dashboard[CONF_LOG_DAYS]} days"
        )
        return self.async_show_form(
            step_id="confirm_log",
            description_placeholders={"operation": operation},
            data_schema=probatio.Schema(
                {probatio.Required("confirm", default=False): BooleanSelector()}
            ),
        )

    async def async_step_notifications(self, user_input=None) -> ConfigFlowResult:
        current = self.settings
        if user_input is not None:
            return self._save(
                {
                    CONF_NOTIFY: user_input[CONF_NOTIFY],
                    CONF_RETENTION: int(user_input[CONF_RETENTION]),
                }
            )
        return self.async_show_form(
            step_id="notifications",
            description_placeholders={
                **_status(self.hass),
                "blueprint_url": "https://github.com/JOHLC/HA-IP-Access#phone-alerts",
            },
            data_schema=probatio.Schema(
                {
                    probatio.Required(CONF_NOTIFY, default=current[CONF_NOTIFY]): BooleanSelector(),
                    probatio.Required(CONF_RETENTION, default=current[CONF_RETENTION]): _days(3650),
                }
            ),
        )

    async def async_step_location(self, user_input=None) -> ConfigFlowResult:
        current = self.settings
        if user_input is not None:
            self._location = {
                CONF_DNS: user_input[CONF_DNS],
                CONF_GEOLOCATION: user_input["scope"] != "off",
                CONF_EVENT_LOOKUPS: user_input["scope"] == "events",
            }
            if self._location[CONF_GEOLOCATION]:
                return await self.async_step_provider()
            return self._save(self._location)
        scope = "off"
        if current[CONF_GEOLOCATION]:
            scope = "events" if current[CONF_EVENT_LOOKUPS] else "latest"
        return self.async_show_form(
            step_id="location",
            data_schema=probatio.Schema(
                {
                    probatio.Required("scope", default=scope): SelectSelector(
                        SelectSelectorConfig(
                            options=["off", "latest", "events"],
                            translation_key="scope",
                            mode=SelectSelectorMode.LIST,
                        )
                    ),
                    probatio.Required(CONF_DNS, default=current[CONF_DNS]): BooleanSelector(),
                }
            ),
        )

    async def async_step_provider(self, user_input=None) -> ConfigFlowResult:
        if user_input is not None:
            return self._save(self._location | {CONF_PROVIDER: user_input[CONF_PROVIDER]})
        return self.async_show_form(
            step_id="provider",
            data_schema=probatio.Schema(
                {
                    probatio.Required(
                        CONF_PROVIDER, default=self.settings[CONF_PROVIDER]
                    ): SelectSelector(
                        SelectSelectorConfig(
                            options=[
                                SelectOptionDict(value=key, label=url.split("/")[2])
                                for key, url in PROVIDERS.items()
                            ],
                            mode=SelectSelectorMode.LIST,
                        )
                    ),
                }
            ),
        )

    async def _users(self) -> list:
        return [
            u
            for u in await self.hass.auth.async_get_users()
            if u.is_active and not u.system_generated
        ]

    async def async_step_users(self, user_input=None) -> ConfigFlowResult:
        current = self.settings
        errors = {}
        if user_input is not None:
            selected = user_input.get(CONF_TRACKED_CLIENTS, [])
            if not set(selected).intersection(current[CONF_EXCLUDE_CLIENTS]):
                return self._save(
                    {
                        CONF_TRACKED_CLIENTS: selected,
                        CONF_TRACKED_USERS: user_input.get(CONF_TRACKED_USERS, []),
                        CONF_ACCOUNT_DIAGNOSTICS: user_input[CONF_ACCOUNT_DIAGNOSTICS],
                    }
                )
            errors[CONF_TRACKED_CLIENTS] = "excluded_client"
        values = current if user_input is None else user_input
        users = await self._users()
        names = {u.id: u.name or "Unnamed user" for u in users}
        for uid in current[CONF_TRACKED_USERS]:
            names.setdefault(uid, f"Unavailable user ({uid[:8]})")
        return self.async_show_form(
            step_id="users",
            errors=errors,
            data_schema=probatio.Schema(
                {
                    probatio.Optional(
                        CONF_TRACKED_USERS,
                        description={"suggested_value": values.get(CONF_TRACKED_USERS, [])},
                    ): _multi([SelectOptionDict(value=k, label=v) for k, v in names.items()]),
                    probatio.Optional(
                        CONF_TRACKED_CLIENTS,
                        description={"suggested_value": values.get(CONF_TRACKED_CLIENTS, [])},
                    ): _multi(_apps(users, current)),
                    probatio.Required(
                        CONF_ACCOUNT_DIAGNOSTICS, default=values[CONF_ACCOUNT_DIAGNOSTICS]
                    ): BooleanSelector(),
                }
            ),
        )

    async def async_step_exclusions(self, user_input=None) -> ConfigFlowResult:
        current = self.settings
        addresses = "\n".join(current[CONF_EXCLUDE])
        clients = current[CONF_EXCLUDE_CLIENTS]
        errors = {}
        if user_input is not None:
            addresses = user_input.get(CONF_EXCLUDE, "")
            clients = list(
                dict.fromkeys(
                    c.strip() for c in user_input.get(CONF_EXCLUDE_CLIENTS, []) if c.strip()
                )
            )
            if set(clients).intersection(current[CONF_TRACKED_CLIENTS]):
                errors[CONF_EXCLUDE_CLIENTS] = "tracked_client"
            try:
                normalized = networks(addresses.splitlines())
            except ValueError:
                errors[CONF_EXCLUDE] = "invalid_network"
            if not errors:
                changes = {CONF_EXCLUDE: normalized, CONF_EXCLUDE_CLIENTS: clients}
                added = [net for net in normalized if net not in current[CONF_EXCLUDE]]
                if added:
                    self._exclusions = changes
                    self._added = added
                    return await self.async_step_review_networks()
                return self._save(changes)
        return self.async_show_form(
            step_id="exclusions",
            errors=errors,
            data_schema=probatio.Schema(
                {
                    probatio.Optional(
                        CONF_EXCLUDE, description={"suggested_value": addresses}
                    ): TextSelector(TextSelectorConfig(multiline=True)),
                    probatio.Optional(
                        CONF_EXCLUDE_CLIENTS, description={"suggested_value": clients}
                    ): _multi(_apps(await self._users(), current), custom=True),
                }
            ),
        )

    async def async_step_review_networks(self, user_input=None) -> ConfigFlowResult:
        if user_input is not None:
            if user_input.get("confirm"):
                return self._save(self._exclusions)
            return await self.async_step_exclusions()
        return self.async_show_form(
            step_id="review_networks",
            description_placeholders={"networks": "\n".join(f"- {n}" for n in self._added)},
            data_schema=probatio.Schema(
                {probatio.Required("confirm", default=False): BooleanSelector()}
            ),
        )
