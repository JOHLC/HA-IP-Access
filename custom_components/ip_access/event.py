"""Home Assistant event entity for newly observed source addresses."""

from homeassistant.components.event import EventEntity
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import IPAccessConfigEntry
from .const import EVENT_NEW_IP


async def async_setup_entry(
    hass: HomeAssistant,
    entry: IPAccessConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Register the native event entity."""
    async_add_entities([NewSourceIPEvent()])


class NewSourceIPEvent(EventEntity):
    """Expose new source addresses to dashboards and automations."""

    _attr_name = "IP Access · New source IP"
    _attr_unique_id = "new_source_ip"
    _attr_icon = "mdi:ip-network-outline"
    _attr_event_types = ["new_source_ip"]

    async def async_added_to_hass(self) -> None:
        """Subscribe after Home Assistant restores the entity."""
        await super().async_added_to_hass()
        self.async_on_remove(
            self.hass.bus.async_listen(EVENT_NEW_IP, self._handle_new_ip)
        )

    @callback
    def _handle_new_ip(self, event: Event) -> None:
        """Publish the new source observation."""
        self._trigger_event("new_source_ip", dict(event.data))
        self.async_write_ha_state()
