"""Home Assistant's latest observed token activity."""

from datetime import datetime
from hashlib import sha256

import probatio
from homeassistant.components.sensor import PLATFORM_SCHEMA as SENSOR_PLATFORM_SCHEMA
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.config_entries import SOURCE_IMPORT
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import (
    AddConfigEntryEntitiesCallback,
    AddEntitiesCallback,
)
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import SERVICE_DEVICE, IPAccessConfigEntry
from .activity import Activity, client_label
from .const import (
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
    DOMAIN,
    SENSOR_OBJECT_ID,
)
from .coordinator import IPAccessCoordinator
from .metrics import source_type
from .providers import PROVIDERS
from .settings import networks

PLATFORM_SCHEMA = SENSOR_PLATFORM_SCHEMA.extend(
    {
        probatio.Optional(CONF_NOTIFY, default=True): cv.boolean,
        probatio.Optional(CONF_EXCLUDE, default=list): probatio.All(cv.ensure_list, [cv.string], probatio.Coerce(networks)),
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


def _client_unique_id(client_id: str) -> str:
    """Keep the original hash so selected clients retain their registry IDs."""
    return f"last_access_client_{sha256(client_id.encode()).hexdigest()}"


def _remove_deselected(hass: HomeAssistant, entry_id: str, settings: dict) -> None:
    """Only remove our individual sensors absent from the saved selections."""
    selected = {
        *(f"last_access_{uid}" for uid in settings.get(CONF_TRACKED_USERS, [])),
        *(_client_unique_id(client) for client in settings.get(CONF_TRACKED_CLIENTS, [])),
    }
    registry = er.async_get(hass)
    for item in er.async_entries_for_config_entry(registry, entry_id):
        if (
            item.platform == DOMAIN
            and item.domain == "sensor"
            and item.unique_id.startswith("last_access_")
            and item.unique_id not in selected
        ):
            registry.async_remove(item.entity_id)


async def async_setup_entry(
    hass: HomeAssistant, entry: IPAccessConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Set up the activity sensor."""
    coordinator = entry.runtime_data
    settings = entry.data | entry.options
    _remove_deselected(hass, entry.entry_id, settings)
    entities: list[SensorEntity] = [
        IPAccessSensor(coordinator),
        IPAccessTimestampSensor(coordinator),
        *(DiagnosticSensor(coordinator, description) for description in METRICS),
    ]
    for client in settings.get(CONF_TRACKED_CLIENTS, []):
        entities.append(IPAccessTimestampSensor(coordinator, name=client_label(client), client_id=client))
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
    _attr_has_entity_name = True
    _attr_name = "Last source IP"
    _attr_unique_id = SENSOR_OBJECT_ID
    _attr_icon = "mdi:ip-network"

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
            "hostname": geo.get("hostname"),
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
    _attr_has_entity_name = True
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
        self._attr_name = "Last access"
        self._attr_unique_id = "last_access"
        if client_id is not None:
            self._attr_name = f"Last access for {name}"
            self._attr_unique_id = _client_unique_id(client_id)
        elif user_id is not None:
            self._attr_name = f"Last access for {name or 'Unnamed user'}"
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
    "invalid_auth_requests_24h": (
        "invalid_auth_requests_1h", "last_invalid_auth_request", "system_log_events_enabled",
    ),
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
    SensorEntityDescription(
        key="unique_source_ips_24h", name="Unique source IPs (24h)", icon="mdi:ip-network-outline",
    ),
    SensorEntityDescription(
        key="invalid_auth_requests_24h", name="Invalid auth requests (24h)", icon="mdi:shield-alert",
    ),
    SensorEntityDescription(key="blocked_ip_count", name="Blocked IP count", icon="mdi:shield-lock"),
)


class DiagnosticSensor(CoordinatorEntity[IPAccessCoordinator], SensorEntity):
    """Expose a count and its related details."""

    _attr_device_info = SERVICE_DEVICE
    _attr_has_entity_name = True

    def __init__(self, coordinator: IPAccessCoordinator, description: SensorEntityDescription) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = description.key

    @property
    def native_value(self) -> int | None:
        """Read the diagnostic's value from the current snapshot."""
        return self.coordinator.data.metrics.get(self.entity_description.key)

    @property
    def extra_state_attributes(self) -> dict | None:
        keys = CORE_METRIC_ATTRIBUTES[self.entity_description.key]
        return _metric_attributes(self.coordinator, keys)
