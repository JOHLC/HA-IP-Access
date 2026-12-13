"""Home Assistant token activity and new-IP alerts."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .coordinator import IPAccessCoordinator

type IPAccessConfigEntry = ConfigEntry[IPAccessCoordinator]

PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR, Platform.EVENT]


async def async_setup_entry(hass: HomeAssistant, entry: IPAccessConfigEntry) -> bool:
    """Set up the activity reader and sensor."""
    coordinator = IPAccessCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    entry.async_on_unload(coordinator.cancel_geo_lookup)
    # Keep emitting alerts even if the diagnostic sensor is disabled.
    entry.async_on_unload(coordinator.async_add_listener(lambda: None))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: IPAccessConfigEntry) -> bool:
    """Unload the integration."""
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        return False
    await entry.runtime_data.async_flush_observations()
    return True
