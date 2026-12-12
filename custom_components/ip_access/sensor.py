"""Home Assistant's latest observed token activity."""

from datetime import datetime

import probatio

from homeassistant.components.sensor import PLATFORM_SCHEMA as SENSOR_PLATFORM_SCHEMA, SensorDeviceClass, SensorEntity
from homeassistant.config_entries import SOURCE_IMPORT
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback, AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import IPAccessConfigEntry
from .config_flow import validate_networks
from .const import (
    CONF_EXCLUDE,
    CONF_EXCLUDE_CLIENTS,
    CONF_GEOLOCATION,
    CONF_NOTIFY,
    CONF_PROVIDER,
    CONF_RETENTION,
    CONF_TRACKED_USERS,
    DEFAULT_PROVIDER,
    DEFAULT_RETENTION,
    DOMAIN,
    SENSOR_OBJECT_ID,
)
from .coordinator import IPAccessCoordinator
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
    entities: list[SensorEntity] = [
        IPAccessSensor(coordinator),
        IPAccessTimestampSensor(coordinator),
    ]
    selected = entry.options.get(CONF_TRACKED_USERS, [])
    if selected:
        for user in await hass.auth.async_get_users():
            if user.id in selected and user.is_active and not user.system_generated:
                entities.append(
                    IPAccessTimestampSensor(coordinator, user.id, user.name)
                )
    async_add_entities(entities)


class IPAccessSensor(CoordinatorEntity[IPAccessCoordinator], SensorEntity):
    """Show the latest token activity and its source IP."""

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
        return {
            "hostname": None,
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

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:clock-outline"

    def __init__(
        self,
        coordinator: IPAccessCoordinator,
        user_id: str | None = None,
        name: str | None = None,
    ) -> None:
        super().__init__(coordinator)
        self._user_id = user_id
        self._attr_name = f"IP Access · Last access · {name or 'Unnamed user'}" if user_id else "IP Access · Last access"
        self._attr_unique_id = f"last_access_{user_id}" if user_id else "last_access"

    @property
    def native_value(self) -> datetime | None:
        """Return an aware datetime for the Home Assistant frontend."""
        data = self.coordinator.data
        if self._user_id is not None:
            return data.user_access.get(self._user_id)
        return data.latest.used_at if data.latest else None
