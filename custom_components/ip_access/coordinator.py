"""Poll Core auth metadata and manage known addresses."""

from asyncio import Task
from dataclasses import replace
from datetime import datetime, timedelta
from ipaddress import ip_address, ip_network
import logging

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util
from homeassistant.util.yaml.loader import load_yaml
from homeassistant.exceptions import HomeAssistantError

from .activity import (
    Activity,
    ActivityHistory,
    Snapshot,
    async_read_activity,
    latest_access_by_user,
    load_history,
)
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
    EVENT_NEW_IP,
    LEGACY_OUTFILE,
    LEGACY_STORAGE_KEY,
)
from .providers import async_lookup

_LOGGER = logging.getLogger(__name__)


def _read_legacy_history(path: str) -> dict:
    """Read the old cache and allow it to be absent."""
    try:
        rows = load_yaml(path)
    except FileNotFoundError:
        return {}
    except (HomeAssistantError, OSError):
        _LOGGER.warning("Could not read the legacy IP Access history")
        return {}
    return rows if isinstance(rows, dict) else {}


class IPAccessCoordinator(DataUpdateCoordinator[Snapshot]):
    """Keep local activity collection independent of external lookups."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(minutes=1),
            always_update=False,
        )
        settings = entry.data | entry.options
        self._networks = tuple(ip_network(value, strict=False) for value in settings.get(CONF_EXCLUDE, []))
        self._clients = set(settings.get(CONF_EXCLUDE_CLIENTS, []))
        self._tracked_users = set(settings.get(CONF_TRACKED_USERS, []))
        self._notify = settings.get(CONF_NOTIFY, True)
        self._geolocation = settings.get(CONF_GEOLOCATION, False)
        self._provider = settings.get(CONF_PROVIDER, DEFAULT_PROVIDER)
        self._retention_days = settings.get(CONF_RETENTION, DEFAULT_RETENTION)
        self._store: Store[dict] = Store(hass, 1, DOMAIN, private=True, atomic_writes=True)
        self._history: ActivityHistory
        self._geo_task: Task[None] | None = None
        self._geo_ip: str | None = None
        self._geo_result: dict[str, str] = {}
        self._geo_expires: datetime | None = None

    async def _async_setup(self) -> None:
        """Load the integration's history or import the old cache once."""
        stored = await self._store.async_load()
        if stored is None:
            legacy_store: Store[dict] = Store(
                self.hass, 1, LEGACY_STORAGE_KEY, private=True, read_only=True
            )
            stored = await legacy_store.async_load()
        if stored is None:
            stored = await self.hass.async_add_executor_job(
                _read_legacy_history, self.hass.config.path(LEGACY_OUTFILE)
            )
        self._history = ActivityHistory(load_history(stored if isinstance(stored, dict) else {}), self._retention_days)

    async def _async_update_data(self) -> Snapshot:
        rows = await async_read_activity(self.hass)
        sessions = {
            session: activity
            for session, (activity, client) in rows.items()
            if client not in self._clients
            and not any(ip_address(activity.ip) in network for network in self._networks)
        }
        old_history = self._history.known
        first_refresh = self._history.sessions is None
        now = dt_util.utcnow()
        snapshot, new_ips = self._history.update(sessions, now)
        for activity in new_ips:
            self._publish_new_ip(activity)
        if self._geolocation and snapshot.latest:
            ip = snapshot.latest.ip
            if ip != self._geo_ip or self._geo_expires is None or self._geo_expires <= now:
                if self._geo_task is None or self._geo_task.done():
                    self._geo_task = self.hass.async_create_background_task(
                        self._async_lookup(ip), "IP Access geolocation"
                    )
        if first_refresh or old_history != self._history.known:
            await self._store.async_save(self._serialize_history())
        return replace(
            snapshot,
            user_access=latest_access_by_user(sessions.values(), self._tracked_users),
        )

    @callback
    def _serialize_history(self) -> dict:
        return {
            ip: {
                "last": row.last.isoformat(),
                "previous": row.previous.isoformat() if row.previous else None,
            }
            for ip, row in self._history.known.items()
        }

    @callback
    def _publish_new_ip(self, activity: Activity) -> None:
        used_at = activity.used_at.isoformat()
        self.hass.bus.async_fire(
            EVENT_NEW_IP,
            {"ip": activity.ip, "username": activity.username, "last_used_at": used_at},
        )
        if self._notify:
            persistent_notification.async_create(
                self.hass,
                f"IP address: {activity.ip}\n\nUser: {activity.username or 'Unknown'}"
                f"\n\nActivity time: {used_at}",
                title="Home Assistant activity from a new IP",
                notification_id=f"{DOMAIN}_{activity.ip}",
            )

    async def _async_lookup(self, ip: str) -> None:
        result = await async_lookup(async_get_clientsession(self.hass), ip, self._provider)
        self._geo_ip = ip
        self._geo_result = result
        self._geo_expires = dt_util.utcnow() + (timedelta(days=1) if result else timedelta(minutes=10))
        if self.data and self.data.latest and self.data.latest.ip == ip:
            self.async_update_listeners()

    @callback
    def geolocation(self, ip: str) -> dict[str, str]:
        """Return enrichment for the currently displayed IP if available."""
        return self._geo_result if self._geo_ip == ip else {}

    @callback
    def cancel_geo_lookup(self) -> None:
        """Cancel an in-flight request on unload."""
        if self._geo_task is not None:
            self._geo_task.cancel()
