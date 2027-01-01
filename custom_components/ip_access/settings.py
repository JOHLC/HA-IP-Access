"""Map both Home Assistant forms to the same flat integration settings."""

from ipaddress import ip_network

from .const import (
    CONF_ACCOUNT_DIAGNOSTICS,
    CONF_DASHBOARD,
    CONF_EVENT_LOOKUPS,
    CONF_EXCLUDE,
    CONF_EXCLUDE_CLIENTS,
    CONF_GEOLOCATION,
    CONF_NOTIFY,
    CONF_PROVIDER,
    CONF_RETENTION,
    CONF_TRACKED_CLIENTS,
    CONF_TRACKED_USERS,
    DEFAULT_PROVIDER,
    DEFAULT_RETENTION,
)

EXCLUSIONS = "exclusions"
INDIVIDUAL = "individual"
PRIVACY = "privacy"
GEO_OFF = "off"


def networks(values: list[str]) -> list[str]:
    """Normalize exclusions from the UI and YAML imports."""
    return [str(ip_network(line.strip(), strict=False)) for line in values if line.strip()]


def form_values(settings: dict) -> dict:
    """Pre-fill the same sections during initial setup and subsequent edits."""
    return {
        CONF_NOTIFY: settings.get(CONF_NOTIFY, True),
        EXCLUSIONS: {
            CONF_EXCLUDE: "\n".join(settings.get(CONF_EXCLUDE, [])),
            CONF_EXCLUDE_CLIENTS: "\n".join(settings.get(CONF_EXCLUDE_CLIENTS, [])),
        },
        INDIVIDUAL: {
            CONF_TRACKED_USERS: settings.get(CONF_TRACKED_USERS, []),
            CONF_TRACKED_CLIENTS: settings.get(CONF_TRACKED_CLIENTS, []),
        },
        PRIVACY: {
            CONF_DASHBOARD: settings.get(CONF_DASHBOARD, False),
            CONF_EVENT_LOOKUPS: settings.get(CONF_EVENT_LOOKUPS, False),
            CONF_RETENTION: settings.get(CONF_RETENTION, DEFAULT_RETENTION),
            CONF_PROVIDER: (
                settings.get(CONF_PROVIDER, DEFAULT_PROVIDER)
                if settings.get(CONF_GEOLOCATION) else GEO_OFF
            ),
            CONF_ACCOUNT_DIAGNOSTICS: settings.get(CONF_ACCOUNT_DIAGNOSTICS, False),
        },
    }


def from_form(values: dict, settings: dict) -> dict:
    """Persist explicit empty lists so clearing a field overrides older entry data."""
    excluded = values[EXCLUSIONS]
    individual = values[INDIVIDUAL]
    privacy = values[PRIVACY]
    provider = privacy[CONF_PROVIDER]
    return {
        CONF_NOTIFY: values[CONF_NOTIFY],
        CONF_EXCLUDE: networks(excluded.get(CONF_EXCLUDE, "").splitlines()),
        CONF_EXCLUDE_CLIENTS: [
            line.strip()
            for line in excluded.get(CONF_EXCLUDE_CLIENTS, "").splitlines()
            if line.strip()
        ],
        CONF_TRACKED_USERS: individual.get(CONF_TRACKED_USERS, []),
        CONF_TRACKED_CLIENTS: individual.get(CONF_TRACKED_CLIENTS, []),
        CONF_DASHBOARD: privacy.get(CONF_DASHBOARD, False),
        CONF_RETENTION: int(privacy[CONF_RETENTION]),
        CONF_GEOLOCATION: provider != GEO_OFF,
        CONF_EVENT_LOOKUPS: privacy.get(CONF_EVENT_LOOKUPS, False),
        CONF_PROVIDER: (
            provider if provider != GEO_OFF else settings.get(CONF_PROVIDER, DEFAULT_PROVIDER)
        ),
        CONF_ACCOUNT_DIAGNOSTICS: privacy[CONF_ACCOUNT_DIAGNOSTICS],
    }
