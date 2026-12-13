"""Home Assistant's latest observed token activity."""

from datetime import datetime
from hashlib import sha256

import probatio

from homeassistant.components.sensor import PLATFORM_SCHEMA as SENSOR_PLATFORM_SCHEMA, SensorDeviceClass, SensorEntity, SensorEntityDescription
from homeassistant.config_entries import SOURCE_IMPORT
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback, AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import SERVICE_DEVICE, IPAccessConfigEntry
from .activity import Activity
from .config_flow import validate_networks
from .const import (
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
    SENSOR_OBJECT_ID,
)
from .coordinator import IPAccessCoordinator
from .metrics import source_type
from .providers import PROVIDERS

PLATFORM_SCHEMA = SENSOR_PLATFORM_SCHEMA.extend(
    {
        probatio.Optional(CONF_NOTIFY, default=True): cv.boolean,
        probatio.Optional(CONF_EXCLUDE, default=list): probatio.All(cv.ensure_list, [cv.string], validate_networks),
        probatio.Optional(CONF_EXCLUDE_CLIENTS, default=list): probatio.All(cv.ensure_list, [cv.string]),
        probatio.Optional(CONF_PROVIDER, default=DEFAULT_PROVIDER): probatio.In(PROVIDERS),
        probatio.Optional(CONF_GEOLOCATION, default=False): cv.boolean,
        probatio.Optional(CONF_RETENTION, default=DEFAULT_RETENTION): probatio.All(probatio.Coerce(int), probatio.Range(min=1, max=3650)),
        probatio.Optional("log_location"): cv.string,
    }
)


async def async_setup_platform(
    hass: HomeAssistant, config: dict, async_add_entities: AddEntitiesCallback, discovery_info=None
) -> None:
    """Import settings from the existing YAML platform once."""
    if hass.config_entries.async_entries(DOMAIN):
        return
    settings = {
        key: config[key] for key in (
            CONF_NOTIFY, CONF_EXCLUDE, CONF_EXCLUDE_CLIENTS,
            CONF_PROVIDER, CONF_GEOLOCATION, CONF_RETENTION,
        )
    }
    hass.async_create_task(
        hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_IMPORT}, data=settings
        ),
        "Import IP Access YAML",
    )


async def async_setup_entry(
    hass: HomeAssistant, entry: IPAccessConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Set up the activity sensor."""
    coordinator = entry.runtime_data
    settings = entry.data | entry.options
    legacy_diagnostics = settings.get(CONF_LEGACY_DIAGNOSTICS, False)
    entities: list[SensorEntity] = [
        IPAccessSensor(coordinator),
        IPAccessTimestampSensor(coordinator),
    ]
    entities.extend(
        DiagnosticSensor(coordinator, description)
        for description in METRICS
        if legacy_diagnostics or description.key in CORE_METRIC_ATTRIBUTES
    )
    if legacy_diagnostics:
        entities.append(SourceTypeSensor(coordinator))
        if coordinator.account_diagnostics:
            entities.extend(
                DiagnosticSensor(coordinator, description) for description in ACCOUNT_METRICS
            )
    for client in settings.get(CONF_TRACKED_CLIENTS, []):
        entities.append(IPAccessTimestampSensor(coordinator, name=client, client_id=client))
    selected = settings.get(CONF_TRACKED_USERS, [])
    if selected:
        for user in await hass.auth.async_get_users():
            if user.id in selected and user.is_active and not user.system_generated:
                entities.append(
                    IPAccessTimestampSensor(coordinator, user.id, user.name)
                )
    async_add_entities(entities)


class IPAccessSensor(CoordinatorEntity[IPAccessCoordinator], SensorEntity):
    """Show the latest token activity and its source IP."""

    _attr_device_info = SERVICE_DEVICE
    _attr_name = "Last observed Home Assistant access"
    _attr_unique_id = SENSOR_OBJECT_ID
    _attr_icon = "mdi:lock-alert"

    @property
    def suggested_object_id(self) -> str:
        """Keep the original entity ID on migration."""
        return SENSOR_OBJECT_ID

    @property
    def native_value(self) -> str | None:
        """Return the latest observed IP."""
        latest = self.coordinator.data.latest
        return latest.ip if latest else None

    @property
    def extra_state_attributes(self) -> dict | None:
        """Keep existing attribute names for templates and dashboards."""
        data = self.coordinator.data
        if data.latest is None:
            return None
        geo = self.coordinator.geolocation(data.latest.ip)
        family, scope = source_type(data.latest.ip)
        return {
            "hostname": None,
            "ip_family": family,
            "source_type": scope,
            "matches_trusted_proxy": data.metrics.get("source_matches_trusted_proxy"),
            "network_organization": geo.get("network_organization"),
            "asn": geo.get("asn"),
            "timezone": geo.get("timezone"),
            "country": geo.get("country"),
            "region": geo.get("region"),
            "city": geo.get("city"),
            "username": data.latest.username,
            "new_ip": data.new_ip,
            "last_authenticated_time": data.latest.used_at.isoformat(),
            "previous_authenticated_time": data.previous.isoformat() if data.previous else None,
        }


class IPAccessTimestampSensor(CoordinatorEntity[IPAccessCoordinator], SensorEntity):
    """Show the latest timestamp overall or for a selected account."""

    _attr_device_info = SERVICE_DEVICE
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:clock-outline"

    def __init__(
        self,
        coordinator: IPAccessCoordinator,
        user_id: str | None = None,
        name: str | None = None,
        *,
        client_id: str | None = None,
    ) -> None:
        super().__init__(coordinator)
        self._user_id = user_id
        self._client_id = client_id
        self._attr_name = "IP Access · Last access"
        self._attr_unique_id = "last_access"
        if client_id is not None:
            suffix = sha256(client_id.encode()).hexdigest()
            self._attr_name = f"IP Access · Last access · {name}"
            self._attr_unique_id = f"last_access_client_{suffix}"
        elif user_id is not None:
            self._attr_name = f"IP Access · Last access · {name or 'Unnamed user'}"
            self._attr_unique_id = f"last_access_{user_id}"

    @property
    def native_value(self) -> datetime | None:
        """Return an aware datetime for the Home Assistant frontend."""
        activity = self._activity
        return activity.used_at if activity else None

    @property
    def extra_state_attributes(self) -> dict | None:
        """Expose source IP and inventory only on explicitly selected subjects."""
        if self._user_id is None and self._client_id is None:
            return _metric_attributes(self.coordinator, ACCESS_ATTRIBUTES)
        activity = self._activity
        values = {"source_ip": activity.ip if activity else None}
        if self._user_id is not None:
            inventory = self.coordinator.data.user_inventory.get(self._user_id, {})
            values.update(
                {key: inventory.get(key) for key in (
                    "issued_sessions", "long_lived_api_tokens", "stale_api_tokens"
                )}
            )
        return values

    @property
    def _activity(self) -> Activity | None:
        data = self.coordinator.data
        if self._user_id is not None:
            return data.user_access.get(self._user_id)
        if self._client_id is not None:
            return data.client_access.get(self._client_id)
        return data.latest


ACCESS_ATTRIBUTES = (
    "issued_sessions",
    "long_lived_api_tokens",
    "stale_api_tokens",
    "newest_session_created",
    "next_session_expiry",
    "administrator_accounts",
    "accounts_without_mfa",
)

CORE_METRIC_ATTRIBUTES = {
    "unique_source_ips_24h": (
        "known_source_ips",
        "unique_source_ips_7d",
        "new_source_ips_24h",
        "new_source_ips_7d",
    ),
    "invalid_auth_requests_24h": ("invalid_auth_requests_1h", "last_invalid_auth_request"),
    "blocked_ip_count": (
        "ip_banning_enabled", "ban_threshold", "ips_nearing_ban_threshold", "last_ban_added",
    ),
}


def _metric_attributes(coordinator: IPAccessCoordinator, keys: tuple[str, ...]) -> dict:
    """Expose related diagnostics as attributes without publishing extra entities."""
    metrics = coordinator.data.metrics
    result = {}
    for key in keys:
        if key in metrics:
            value = metrics[key]
            result[key] = value.isoformat() if isinstance(value, datetime) else value
    return result


METRICS = (
    SensorEntityDescription(key="known_source_ips", name="Known source IPs", icon="mdi:ip-network"),
    SensorEntityDescription(key="unique_source_ips_24h", name="Unique source IPs · 24h"),
    SensorEntityDescription(key="unique_source_ips_7d", name="Unique source IPs · 7d"),
    SensorEntityDescription(key="new_source_ips_24h", name="New source IPs · 24h"),
    SensorEntityDescription(key="new_source_ips_7d", name="New source IPs · 7d"),
    SensorEntityDescription(key="invalid_auth_requests_1h", name="Invalid-auth requests · 1h"),
    SensorEntityDescription(key="invalid_auth_requests_24h", name="Invalid-auth requests · 24h"),
    SensorEntityDescription(
        key="last_invalid_auth_request", name="Last invalid-auth request",
        device_class=SensorDeviceClass.TIMESTAMP,
    ),
    SensorEntityDescription(key="blocked_ip_count", name="Blocked IP count", icon="mdi:shield-lock"),
    SensorEntityDescription(
        key="last_ban_added", name="Last ban added", device_class=SensorDeviceClass.TIMESTAMP,
    ),
    SensorEntityDescription(key="ban_threshold", name="Ban threshold"),
    SensorEntityDescription(key="ips_nearing_ban_threshold", name="IPs nearing ban threshold"),
    SensorEntityDescription(key="issued_sessions", name="Issued sessions"),
    SensorEntityDescription(key="long_lived_api_tokens", name="Long-lived API tokens"),
    SensorEntityDescription(key="stale_api_tokens", name="Stale API tokens"),
    SensorEntityDescription(
        key="newest_session_created", name="Newest session created",
        device_class=SensorDeviceClass.TIMESTAMP,
    ),
    SensorEntityDescription(
        key="next_session_expiry", name="Next session expiry",
        device_class=SensorDeviceClass.TIMESTAMP,
    ),
)
ACCOUNT_METRICS = (
    SensorEntityDescription(key="administrator_accounts", name="Administrator accounts"),
    SensorEntityDescription(key="accounts_without_mfa", name="Accounts without MFA"),
)


class DiagnosticSensor(CoordinatorEntity[IPAccessCoordinator], SensorEntity):
    """Expose a read-only count, setting, or timestamp."""

    _attr_device_info = SERVICE_DEVICE

    def __init__(self, coordinator: IPAccessCoordinator, description: SensorEntityDescription) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_entity_registry_visible_default = description.key in CORE_METRIC_ATTRIBUTES
        self._attr_unique_id = description.key
        self._attr_name = f"IP Access · {description.name}"

    @property
    def native_value(self) -> int | datetime | None:
        """Read the diagnostic's value from the current snapshot."""
        return self.coordinator.data.metrics.get(self.entity_description.key)

    @property
    def extra_state_attributes(self) -> dict | None:
        keys = CORE_METRIC_ATTRIBUTES.get(self.entity_description.key)
        return _metric_attributes(self.coordinator, keys) if keys else None


class SourceTypeSensor(CoordinatorEntity[IPAccessCoordinator], SensorEntity):
    """Classify the latest observed address."""

    _attr_device_info = SERVICE_DEVICE
    _attr_name = "IP Access · Last source type"
    _attr_entity_registry_visible_default = False
    _attr_unique_id = "last_source_type"
    _attr_icon = "mdi:ip"

    @property
    def native_value(self) -> str | None:
        latest = self.coordinator.data.latest
        return source_type(latest.ip)[1] if latest else None

    @property
    def extra_state_attributes(self) -> dict | None:
        latest = self.coordinator.data.latest
        return {"ip_family": source_type(latest.ip)[0]} if latest else None
