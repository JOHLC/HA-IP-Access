"""Home Assistant event entities for IP Access observations."""

from homeassistant.components.event import EventEntity
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import SERVICE_DEVICE, IPAccessConfigEntry
from .const import CONF_LEGACY_DIAGNOSTICS, EVENT_DIAGNOSTIC, EVENT_NEW_IP


async def async_setup_entry(
    hass: HomeAssistant,
    entry: IPAccessConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Register the native event entities."""
    entities = [
        IPAccessEvent("new_source_ip", "New source IP", ("new_source_ip",), EVENT_NEW_IP),
        IPAccessEvent("invalid_auth_detected", "Invalid auth detected", ("invalid_auth_detected",)),
        IPAccessEvent("ip_ban_changed", "IP ban changed", ("ip_ban_added", "ip_ban_removed")),
    ]
    if entry.options.get(CONF_LEGACY_DIAGNOSTICS, False):
        entities.extend(
            [
                IPAccessEvent("source_ip_changed", "Source IP changed", ("source_ip_changed",)),
                IPAccessEvent("session_changed", "Session changed", ("session_added", "session_removed")),
            ]
        )
        if entry.runtime_data.account_diagnostics:
            entities.append(
                IPAccessEvent(
                    "account_changed", "Account changed",
                    ("account_added", "account_updated", "account_removed"),
                )
            )
    async_add_entities(entities)


class IPAccessEvent(EventEntity):
    """Expose one group of access events to Home Assistant automations."""

    _attr_device_info = SERVICE_DEVICE
    _attr_icon = "mdi:ip-network-outline"

    def __init__(
        self, key: str, name: str, kinds: tuple[str, ...], bus_event: str = EVENT_DIAGNOSTIC
    ) -> None:
        self._attr_name = f"IP Access · {name}"
        self._attr_entity_registry_visible_default = key in {
            "new_source_ip", "invalid_auth_detected", "ip_ban_changed",
        }
        self._attr_unique_id = key
        self._attr_event_types = list(kinds)
        self._bus_event = bus_event

    async def async_added_to_hass(self) -> None:
        """Subscribe after Home Assistant restores the entity."""
        await super().async_added_to_hass()
        self.async_on_remove(self.hass.bus.async_listen(self._bus_event, self._handle_event))

    @callback
    def _handle_event(self, event: Event) -> None:
        """Publish the event types assigned to this entity."""
        data = dict(event.data)
        kind = "new_source_ip" if self._bus_event == EVENT_NEW_IP else data.pop("kind", None)
        if kind in self.event_types:
            self._trigger_event(kind, data)
            self.async_write_ha_state()
