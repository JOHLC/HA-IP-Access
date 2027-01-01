"""IP Access defaults and compatibility with pre-2027 installations."""

from ipaddress import ip_network

from .const import (
    CONF_ACCOUNT_DIAGNOSTICS,
    CONF_DASHBOARD,
    CONF_DNS,
    CONF_EVENT_LOOKUPS,
    CONF_EXCLUDE,
    CONF_EXCLUDE_CLIENTS,
    CONF_GEOLOCATION,
    CONF_LOG_DAYS,
    CONF_NOTIFY,
    CONF_PROVIDER,
    CONF_RECORD,
    CONF_RETENTION,
    CONF_TRACKED_CLIENTS,
    CONF_TRACKED_USERS,
    DEFAULT_PROVIDER,
    DEFAULT_RETENTION,
)
from .journal import MAX_DAYS


def networks(values: list[str]) -> list[str]:
    """Normalize IPs and CIDRs. The UI previews changed networks before saving."""
    return list(
        dict.fromkeys(
            str(ip_network(line.strip(), strict=False)) for line in values if line.strip()
        )
    )


def split_settings(settings: dict) -> dict:
    """Preserve the previous recording window and DNS behavior on upgrade."""
    return {
        CONF_RECORD: settings.get(CONF_RECORD, settings.get(CONF_DASHBOARD, False)),
        CONF_LOG_DAYS: settings.get(
            CONF_LOG_DAYS, min(MAX_DAYS, settings.get(CONF_RETENTION, DEFAULT_RETENTION))
        ),
        CONF_DNS: settings.get(CONF_DNS, settings.get(CONF_EVENT_LOOKUPS, False)),
    }


def defaults(settings: dict) -> dict:
    """Resolve defaults without replacing existing choices or creating shared lists."""
    return {
        CONF_DASHBOARD: False,
        CONF_NOTIFY: True,
        CONF_RETENTION: DEFAULT_RETENTION,
        CONF_EXCLUDE: [],
        CONF_EXCLUDE_CLIENTS: [],
        CONF_TRACKED_CLIENTS: [],
        CONF_TRACKED_USERS: [],
        CONF_ACCOUNT_DIAGNOSTICS: False,
        CONF_EVENT_LOOKUPS: False,
        CONF_GEOLOCATION: False,
        CONF_PROVIDER: DEFAULT_PROVIDER,
        **split_settings(settings),
        **settings,
    }
