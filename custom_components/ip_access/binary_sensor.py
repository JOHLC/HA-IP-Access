"""Read-only IP Access flags."""

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import SERVICE_DEVICE, IPAccessConfigEntry
from .const import CONF_LEGACY_DIAGNOSTICS
from .coordinator import IPAccessCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    entry: IPAccessConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Register flags for active enforcement and source classification."""
    if entry.options.get(CONF_LEGACY_DIAGNOSTICS, False):
        coordinator = entry.runtime_data
        async_add_entities([BanEnabled(coordinator), SourceMatchesProxy(coordinator)])


class BanEnabled(CoordinatorEntity[IPAccessCoordinator], BinarySensorEntity):
    """Report whether Core's ban middleware is active."""

    _attr_device_info = SERVICE_DEVICE
    _attr_name = "IP Access · IP banning enabled"
    _attr_entity_registry_visible_default = False
    _attr_unique_id = "ip_banning_enabled"
    _attr_icon = "mdi:shield-lock"

    @property
    def is_on(self) -> bool | None:
        value = self.coordinator.data.metrics.get(self._attr_unique_id)
        return value if isinstance(value, bool) else None


class SourceMatchesProxy(CoordinatorEntity[IPAccessCoordinator], BinarySensorEntity):
    """Show when the latest source falls in a loaded trusted proxy range."""

    _attr_device_info = SERVICE_DEVICE
    _attr_name = "IP Access · Source matches trusted proxy"
    _attr_entity_registry_visible_default = False
    _attr_unique_id = "source_matches_trusted_proxy"
    _attr_icon = "mdi:swap-horizontal"

    @property
    def is_on(self) -> bool | None:
        value = self.coordinator.data.metrics.get(self._attr_unique_id)
        return value if isinstance(value, bool) else None
