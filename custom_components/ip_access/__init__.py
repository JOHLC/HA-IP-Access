"""Home Assistant token activity and new-IP alerts."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store

from .const import DOMAIN, JOURNAL_KEY, OBSERVATIONS_KEY
from .coordinator import IPAccessCoordinator
from .panel import async_setup_panel
from .settings import split_settings

type IPAccessConfigEntry = ConfigEntry[IPAccessCoordinator]

PLATFORMS = [Platform.SENSOR, Platform.EVENT]
SERVICE_DEVICE = dr.DeviceInfo(
    identifiers={(DOMAIN, DOMAIN)},
    name="IP Access",
    entry_type=dr.DeviceEntryType.SERVICE,
    configuration_url=f"homeassistant://config/integrations/integration/{DOMAIN}",
)


async def async_migrate_entry(hass: HomeAssistant, entry: IPAccessConfigEntry) -> None:
    """Preserve existing recording, alert and DNS choices."""
    if entry.version != 1 or entry.minor_version >= 4:
        return
    data = dict(entry.data)
    options = dict(entry.options)
    data.pop("legacy_diagnostics", None)
    options.pop("legacy_diagnostics", None)
    options.update(split_settings(data | options))
    hass.config_entries.async_update_entry(entry, data=data, options=options, minor_version=4)


async def async_setup_entry(hass: HomeAssistant, entry: IPAccessConfigEntry) -> bool:
    """Set up the activity reader and sensor."""
    coordinator = IPAccessCoordinator(hass, entry)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    entry.async_on_unload(coordinator.cancel_geo_lookup)
    # Keep emitting alerts even if the diagnostic sensor is disabled.
    entry.async_on_unload(coordinator.async_add_listener(lambda: None))
    device = dr.async_get(hass).async_get_or_create_from_info(
        config_entry_id=entry.entry_id, device_info=SERVICE_DEVICE
    )
    registry = er.async_get(hass)
    # Attach existing entries even if their entities are disabled or have no live state.
    for entity in er.async_entries_for_config_entry(registry, entry.entry_id):
        if entity.device_id is None:
            registry.async_update_entity(entity.entity_id, device_id=device.id)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    if coordinator.show_panel:
        await async_setup_panel(hass, entry)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: IPAccessConfigEntry) -> bool:
    """Unload the integration."""
    # Deliver pending alerts before their EventEntity listeners are removed.
    entry.runtime_data.begin_unload()
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        entry.runtime_data.cancel_unload()
        return False
    await entry.runtime_data.async_flush_observations()
    return True


async def async_remove_entry(hass: HomeAssistant, entry: IPAccessConfigEntry) -> None:
    """Delete the private stores only on removal, after unload has flushed writes."""
    for key in (DOMAIN, OBSERVATIONS_KEY, JOURNAL_KEY):
        await Store(hass, 1, key, private=True, atomic_writes=True).async_remove()
