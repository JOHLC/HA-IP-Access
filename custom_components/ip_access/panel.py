"""First-party sidebar panel and read-only admin API for IP Access."""

import logging
from pathlib import Path

import probatio
from homeassistant.components import frontend, panel_custom, websocket_api
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback

from .const import DOMAIN
from .journal import MAX_EVENTS

_LOGGER = logging.getLogger(__name__)
PANEL = "ip-access"
ASSETS = "/ip_access_static"
_REGISTERED = "ip_access.panel_registered"


async def async_setup_panel(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Register static assets once per Core process and a panel per active entry."""
    if frontend.DOMAIN not in hass.config.components:
        _LOGGER.warning("IP Access is logging locally, but the frontend is disabled")
        return
    if frontend.async_panel_exists(hass, PANEL):
        _LOGGER.warning("IP Access could not use /%s because another panel owns it", PANEL)
        return
    if not hass.data.get(_REGISTERED):
        await hass.http.async_register_static_paths(
            [StaticPathConfig(ASSETS, str(Path(__file__).parent / "frontend"), cache_headers=False)]
        )
        websocket_api.async_register_command(hass, websocket_activity)
        hass.data[_REGISTERED] = True

    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=PANEL,
        webcomponent_name="ip-access-panel",
        sidebar_title="IP Access",
        sidebar_icon="mdi:shield-account-outline",
        module_url=f"{ASSETS}/panel.js",
        require_admin=True,
    )
    entry.async_on_unload(lambda: frontend.async_remove_panel(hass, PANEL))


@websocket_api.websocket_command(
    {probatio.Required("type"): "ip_access/activity", probatio.Optional("version"): str}
)
@websocket_api.require_admin
@callback
def websocket_activity(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict
) -> None:
    """Only serve the current enabled entry, never a stale coordinator."""
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    if not entries or not entries[0].runtime_data.show_panel:
        connection.send_error(msg["id"], "not_found", "IP Access dashboard is disabled")
        return
    coordinator = entries[0].runtime_data
    journal = coordinator.journal
    metrics = coordinator.data.metrics if coordinator.last_update_success else {}
    response = {
        "version": journal.version,
        "days": journal.days,
        "recording": coordinator.recording,
        "limit": MAX_EVENTS,
        "truncated": journal.truncated,
        "healthy": coordinator.last_update_success,
        "map_enabled": coordinator.map_enabled,
        "warnings_enabled": metrics.get("system_log_events_enabled"),
        "blocked": metrics.get("blocked_ip_count"),
        "sources_24h": metrics.get("unique_source_ips_24h"),
        "invalid_24h": metrics.get("invalid_auth_requests_24h"),
        "sessions": metrics.get("issued_sessions"),
    }
    if msg.get("version") != journal.version:
        response["rows"] = list(reversed(journal.rows))
    connection.send_result(msg["id"], response)
