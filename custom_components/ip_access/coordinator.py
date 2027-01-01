"""Poll Core auth metadata and keep read-only IP Access diagnostics."""

import logging
from dataclasses import replace
from datetime import datetime, timedelta
from ipaddress import ip_address, ip_network

from homeassistant.auth import EVENT_USER_ADDED, EVENT_USER_REMOVED, EVENT_USER_UPDATED
from homeassistant.auth.models import TOKEN_TYPE_NORMAL
from homeassistant.components import persistent_notification
from homeassistant.components.system_log.const import EVENT_SYSTEM_LOG
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, Event, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util
from homeassistant.util.yaml.loader import load_yaml

from .activity import (
    Activity,
    ActivityHistory,
    Snapshot,
    async_read_activity,
    client_context,
    latest_activity_by_key,
    load_history,
    normalize_ip,
    source_client_context,
)
from .const import (
    CONF_ACCOUNT_DIAGNOSTICS,
    CONF_DASHBOARD,
    CONF_DNS,
    CONF_EVENT_LOOKUPS,
    CONF_EXCLUDE,
    CONF_EXCLUDE_CLIENTS,
    CONF_GEOLOCATION,
    CONF_IMPORT_HISTORY,
    CONF_LOG_DAYS,
    CONF_NOTIFY,
    CONF_PROVIDER,
    CONF_RECORD,
    CONF_RETENTION,
    CONF_TRACKED_CLIENTS,
    CONF_TRACKED_USERS,
    DEFAULT_PROVIDER,
    DEFAULT_RETENTION,
    DOMAIN,
    EVENT_DIAGNOSTIC,
    EVENT_NEW_IP,
    JOURNAL_KEY,
    LEGACY_OUTFILE,
    LEGACY_STORAGE_KEY,
    OBSERVATIONS_KEY,
)
from .diagnostics import read_http, record_inventory
from .enrichment import AddressEnricher
from .journal import Journal
from .metrics import (
    ObservationHistory,
    Session,
    inventory_changes,
    inventory_counts,
    observed_counts,
    parse_invalid_auth,
    source_changes,
)
from .providers import network_scope
from .settings import defaults

_LOGGER = logging.getLogger(__name__)
ACCOUNT_EVENTS = {
    EVENT_USER_ADDED: "account_added",
    EVENT_USER_REMOVED: "account_removed",
    EVENT_USER_UPDATED: "account_updated",
}
INVALID_AUTH_METRICS = (
    "invalid_auth_requests_1h",
    "invalid_auth_requests_24h",
    "last_invalid_auth_request",
)


def _read_legacy_history(path: str) -> dict:
    """Read the old cache and allow it to be absent."""
    try:
        rows = load_yaml(path)
    except FileNotFoundError:
        return {}
    except HomeAssistantError, OSError:
        _LOGGER.warning("Could not read the legacy IP Access history")
        return {}
    return rows if isinstance(rows, dict) else {}


class IPAccessCoordinator(DataUpdateCoordinator[Snapshot]):
    """Keep activity, read-only diagnostics, and optional enrichment current."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(minutes=1),
            always_update=False,
        )
        self._entry = entry
        settings = defaults(entry.data | entry.options)
        self._networks = tuple(
            ip_network(value, strict=False) for value in settings.get(CONF_EXCLUDE, [])
        )
        self._clients = set(settings.get(CONF_EXCLUDE_CLIENTS, []))
        self._tracked_users = set(settings.get(CONF_TRACKED_USERS, []))
        self._tracked_clients = set(settings.get(CONF_TRACKED_CLIENTS, []))
        self.account_diagnostics = settings.get(CONF_ACCOUNT_DIAGNOSTICS, False)
        self._notify = settings.get(CONF_NOTIFY, True)
        self._geolocation = settings.get(CONF_GEOLOCATION, False)
        self._provider = settings.get(CONF_PROVIDER, DEFAULT_PROVIDER)
        self._retention_days = settings.get(CONF_RETENTION, DEFAULT_RETENTION)
        self._store: Store[dict] = Store(hass, 1, DOMAIN, private=True, atomic_writes=True)
        self._diagnostic_store: Store[dict] = Store(
            hass, 1, OBSERVATIONS_KEY, private=True, atomic_writes=True
        )
        self.show_panel = settings[CONF_DASHBOARD]
        self.recording = settings[CONF_RECORD]
        self.journal = Journal(settings[CONF_LOG_DAYS], self._excluded_ip)
        self.map_enabled = self._geolocation and settings[CONF_EVENT_LOOKUPS]
        self._unloading = False
        self._journal_store: Store[dict] = Store(
            hass, 1, JOURNAL_KEY, private=True, atomic_writes=True
        )
        self._journal_pending = False
        self._history: ActivityHistory
        self._observations: ObservationHistory
        self._inventory: dict[str, Session] | None = None
        self._inventory_at: datetime | None = None
        self._bans: dict[str, datetime] | None = None
        self._enricher = AddressEnricher(
            hass,
            self._provider if self._geolocation else None,
            settings[CONF_DNS],
        )
        self._listeners_to_remove: list[CALLBACK_TYPE] = []

    async def _async_setup(self) -> None:
        """Restore private history and subscribe to Core's log and account events."""
        stored = await self._store.async_load()
        if stored is None and self._entry.data.get(CONF_IMPORT_HISTORY):
            legacy_store: Store[dict] = Store(
                self.hass, 1, LEGACY_STORAGE_KEY, private=True, read_only=True
            )
            stored = await legacy_store.async_load()
            if stored is None:
                stored = await self.hass.async_add_executor_job(
                    _read_legacy_history, self.hass.config.path(LEGACY_OUTFILE)
                )
        # Options changes reload the entry. Drop excluded addresses before the
        # first poll, which saves the filtered baseline and never issues alerts.
        known = load_history(stored if isinstance(stored, dict) else {})
        self._history = ActivityHistory(
            {ip: row for ip, row in known.items() if not self._excluded_ip(ip)},
            self._retention_days,
        )
        if self.journal.restore(await self._journal_store.async_load(), dt_util.utcnow()):
            await self._journal_store.async_save(self.journal.serialize())
        observations = await self._diagnostic_store.async_load()
        self._observations = ObservationHistory(
            observations if isinstance(observations, dict) else {}
        )
        self._listeners_to_remove.append(
            self.hass.bus.async_listen(EVENT_SYSTEM_LOG, self._handle_invalid_auth)
        )
        if self.account_diagnostics:
            self._listeners_to_remove.extend(
                self.hass.bus.async_listen(event_type, self._handle_account_change)
                for event_type in ACCOUNT_EVENTS
            )
        self._entry.async_on_unload(self._unsubscribe)

    async def _async_update_data(self) -> Snapshot:
        users = await self.hass.auth.async_get_users()
        rows = await async_read_activity(self.hass, users)
        eligible = {
            session: (activity, client)
            for session, (activity, client) in rows.items()
            if client not in self._clients and not self._excluded_ip(activity.ip)
        }
        sessions = {session: activity for session, (activity, _) in eligible.items()}
        previous = self._history.sessions
        old_history = self._history.known
        now = dt_util.utcnow()
        if self.journal.rows and self.journal.prune(now):
            self._schedule_journal_save()
        # Capture the inventory and source metadata together, before yielding.
        inventory = record_inventory(users, self._clients, now)
        snapshot, new_ips = self._history.update(sessions, now)
        sign_ins = self._publish_sign_ins(
            inventory,
            sessions,
            {row.ip for row in new_ips},
            clients={key: client for key, (_, client) in eligible.items()},
        )
        self._inventory_at = now
        diagnostics = self._inventory_and_ban_metrics(inventory, now)
        for old, current in source_changes(previous, sessions):
            self._publish(
                "source_ip_changed",
                previous_ip=old.ip,
                ip=current.ip,
                username=current.username,
                last_used_at=current.used_at.isoformat(),
            )
        for activity in new_ips:
            self._observations.record_new_source(now)
            self._publish_new_ip(
                activity,
                new_session=activity in sign_ins,
                client_details=source_client_context(eligible, previous, activity.ip),
            )
        if new_ips:
            self._diagnostic_store.async_delay_save(self._observations.serialize, 10)
        if snapshot.latest and self._geolocation:
            ip = snapshot.latest.ip
            if network_scope(ip) == "public" and self._enricher.cached(ip) is None:
                self._enricher.lookup(ip, lambda _: self._refresh_geo(ip))

        if previous is None or old_history != self._history.known:
            await self._store.async_save(self._serialize_history())

        if self.account_diagnostics:
            active = [user for user in users if user.is_active and not user.system_generated]
            diagnostics["administrator_accounts"] = sum(user.is_admin for user in active)
            enabled_mfa = [await self.hass.auth.async_get_enabled_mfa(user) for user in active]
            diagnostics["accounts_without_mfa"] = sum(not modules for modules in enabled_mfa)
        diagnostics["source_matches_trusted_proxy"] = (
            self._source_matches_proxy(snapshot.latest.ip) if snapshot.latest else None
        )
        diagnostics.update(observed_counts(self._history.known, now))
        if self._retention_days < 7:
            diagnostics["unique_source_ips_7d"] = None
        diagnostics.update(self._rolling_metrics(dt_util.utcnow()))

        user_access = latest_activity_by_key(
            (activity.user_id, activity)
            for activity in sessions.values()
            if activity.user_id in self._tracked_users
        )
        client_access = latest_activity_by_key(
            (client, activity)
            for activity, client in eligible.values()
            if client in self._tracked_clients
        )
        user_inventory = {
            user_id: inventory_counts(
                {key: row for key, row in inventory.items() if row.user_id == user_id}, now
            )
            for user_id in self._tracked_users
        }
        return replace(
            snapshot,
            metrics=diagnostics,
            user_access=user_access,
            client_access=client_access,
            user_inventory=user_inventory,
        )

    @callback
    def _excluded_ip(self, value: str) -> bool:
        address = ip_address(value)
        normalized = ip_address(normalize_ip(value))
        return any(address in network or normalized in network for network in self._networks)

    @callback
    def _publish_sign_ins(
        self,
        inventory: dict[str, Session],
        sessions: dict[str, Activity],
        new_ips: set[str],
        *,
        clients: dict[str, str | None],
    ) -> set[Activity]:
        """Report newly issued normal sessions with observed, eligible activity."""
        sign_ins: set[Activity] = set()
        if self._inventory is None or self._inventory_at is None:
            return sign_ins
        for key, session in inventory.items():
            if (
                key in self._inventory
                or session.kind != TOKEN_TYPE_NORMAL
                or session.created_at < self._inventory_at
                or key not in sessions
            ):
                continue
            activity = sessions[key]
            self._publish(
                "new_session_created",
                ip=activity.ip,
                username=activity.username,
                created_at=session.created_at.isoformat(),
                new_ip=activity.ip in new_ips,
                **client_context(clients.get(key)),
            )
            sign_ins.add(activity)
        return sign_ins

    @callback
    def _inventory_and_ban_metrics(self, inventory: dict[str, Session], now: datetime) -> dict:
        metrics = inventory_counts(inventory, now)
        for kind, count in inventory_changes(self._inventory, inventory).items():
            if count:
                self._publish(kind, count=count)
        self._inventory = inventory

        http = read_http(self.hass)
        if http.bans is not None and self._bans is not None:
            for ip in sorted(http.bans.keys() - self._bans.keys()):
                self._publish("ip_ban_added", ip=ip, banned_at=http.bans[ip].isoformat())
            for ip in sorted(self._bans.keys() - http.bans.keys()):
                self._publish("ip_ban_removed", ip=ip)
        newest_ban = max(http.bans.values(), default=None) if http.bans else None
        if newest_ban and (
            self._observations.last_ban is None or newest_ban > self._observations.last_ban
        ):
            self._observations.last_ban = newest_ban
            self._diagnostic_store.async_delay_save(self._observations.serialize, 10)
        self._bans = http.bans
        metrics.update(
            ip_banning_enabled=http.enabled,
            ban_threshold=http.threshold,
            ips_nearing_ban_threshold=http.nearing_threshold,
            blocked_ip_count=len(http.bans) if http.bans is not None else None,
            last_ban_added=self._observations.last_ban,
        )
        return metrics

    @callback
    def _rolling_metrics(self, now: datetime) -> dict:
        if self._observations.prune(now):
            self._diagnostic_store.async_delay_save(self._observations.serialize, 10)
        metrics = self._observations.values(now)
        enabled = bool(getattr(self.hass.data.get("system_log"), "fire_event", False))
        metrics["system_log_events_enabled"] = enabled
        if not enabled:
            metrics.update(dict.fromkeys(INVALID_AUTH_METRICS))
        return metrics

    @callback
    def _publish(self, kind: str, **data) -> None:
        if "ip" in data:
            self._publish_address(EVENT_DIAGNOSTIC, {"kind": kind, **data})
        else:
            self.hass.bus.async_fire(EVENT_DIAGNOSTIC, {"kind": kind, **data})

    @callback
    def _publish_address(self, event_type: str, data: dict) -> None:
        """Capture the source count before any asynchronous work."""
        ip = normalize_ip(data["ip"])
        data["network_scope"] = network_scope(ip)
        if self._excluded_ip(data["ip"]):
            # Core ban changes still reflect the complete list.
            self.hass.bus.async_fire(event_type, data)
            return
        data["source_invalid_auth_requests_1h"] = self._observations.source_count(
            ip, dt_util.utcnow()
        )
        kind = "new_source_ip" if event_type == EVENT_NEW_IP else data["kind"]
        journal = self.journal if self.recording else None
        row = journal.append(kind, data, dt_util.utcnow()) if journal is not None else None
        if row is not None:
            self._schedule_journal_save()

        @callback
        def publish(details: dict) -> None:
            if journal is self.journal and row is not None and details:
                journal.enrich(row, details)
                self._schedule_journal_save()
            # Coordinates stay private, including when the panel is disabled.
            public = {k: v for k, v in details.items() if k not in ("latitude", "longitude")}
            self.hass.bus.async_fire(event_type, {**public, **data})

        if not self._unloading and (self.map_enabled or self._enricher.reverse_dns):
            self._enricher.lookup(ip, publish, data.get("hostname"), allow_geo=self.map_enabled)
        else:
            publish({})

    @callback
    def _schedule_journal_save(self) -> None:
        """Bound the write rate without postponing saves under continuous load."""
        if self._journal_pending:
            return
        self._journal_pending = True

        @callback
        def snapshot() -> dict:
            self._journal_pending = False
            return self.journal.serialize()

        self._journal_store.async_delay_save(snapshot, 10)

    @callback
    def _handle_invalid_auth(self, event: Event) -> None:
        now = dt_util.utcnow()
        parsed = parse_invalid_auth(event.data, now)
        if parsed is None:
            return
        ip, when = parsed.ip, parsed.observed_at
        if self._excluded_ip(ip):
            return
        self._observations.record_invalid(when, ip)
        rolling = self._rolling_metrics(now)
        self._diagnostic_store.async_delay_save(self._observations.serialize, 10)
        self._publish(
            "invalid_auth_detected",
            ip=ip,
            observed_at=when.isoformat(),
            invalid_auth_requests_1h=rolling["invalid_auth_requests_1h"],
            invalid_auth_requests_24h=rolling["invalid_auth_requests_24h"],
            **parsed.details,
        )
        if self.data is not None and self.last_update_success:
            self.data = replace(self.data, metrics={**self.data.metrics, **rolling})
            self.async_update_listeners()

    @callback
    def _handle_account_change(self, event: Event) -> None:
        self._publish(ACCOUNT_EVENTS[event.event_type])

    @callback
    def _source_matches_proxy(self, value: str) -> bool | None:
        """Compare a resolved address with loaded proxy networks."""
        server = getattr(self.hass, "http", None)
        if server is None:
            return None
        address = ip_address(value)
        return any(address in network for network in server.trusted_proxies)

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
    def _publish_new_ip(
        self,
        activity: Activity,
        *,
        new_session: bool = False,
        client_details: dict[str, str | bool] | None = None,
    ) -> None:
        used_at = activity.used_at.isoformat()
        self._publish_address(
            EVENT_NEW_IP,
            {
                "ip": activity.ip,
                "username": activity.username,
                "last_used_at": used_at,
                "new_session": new_session,
                **(client_details or {}),
            },
        )
        if self._notify:
            persistent_notification.async_create(
                self.hass,
                f"IP address: {activity.ip}\n\nUser: {activity.username or 'Unknown'}"
                f"\n\nActivity time: {used_at}",
                title="Home Assistant activity from a new IP",
                notification_id=f"{DOMAIN}_{activity.ip}",
            )

    @callback
    def _refresh_geo(self, ip: str) -> None:
        if self.data and self.data.latest and self.data.latest.ip == ip:
            self.async_update_listeners()

    @callback
    def geolocation(self, ip: str) -> dict[str, str]:
        """Return cached details for the displayed IP."""
        return self._enricher.cached(ip) or {}

    @callback
    def _unsubscribe(self) -> None:
        for unsubscribe in self._listeners_to_remove:
            unsubscribe()
        self._listeners_to_remove.clear()

    @callback
    def cancel_geo_lookup(self) -> None:
        """Stop lookups and discard cached details on unload."""
        self._enricher.cancel()

    @callback
    def begin_unload(self) -> None:
        """Flush basic alerts while their native event listeners still exist."""
        self._unloading = True
        self.cancel_geo_lookup()

    @callback
    def cancel_unload(self) -> None:
        """Resume enrichment if Home Assistant could not unload the platforms."""
        self._unloading = False

    async def async_clear_log(self) -> None:
        """Replace only the private journal after explicit administrator confirmation."""
        self.journal = Journal(self.journal.days, self._excluded_ip)
        self._journal_pending = False
        await self._journal_store.async_save(self.journal.serialize())

    async def async_flush_observations(self) -> None:
        """Write pending rolling counts before a new entry instance starts."""
        self._unsubscribe()
        self.cancel_geo_lookup()
        if self._journal_pending:
            await self._journal_store.async_save(self.journal.serialize())
            self._journal_pending = False
        await self._diagnostic_store.async_save(self._observations.serialize())
