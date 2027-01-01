"""Record token activity without retaining credential material."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from ipaddress import IPv6Address, ip_address
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from homeassistant.auth.models import User
    from homeassistant.core import HomeAssistant


def normalize_ip(value: str) -> str:
    """Use one representation for IPv4, mapped IPv4, and IPv6."""
    address = ip_address(value)
    if isinstance(address, IPv6Address) and address.ipv4_mapped is not None:
        return str(address.ipv4_mapped)
    return str(address)


def parse_timestamp(value: object) -> datetime | None:
    """Accept ISO timestamps from earlier versions of the integration."""
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return value.replace(tzinfo=value.tzinfo or UTC).astimezone(UTC)


@dataclass(frozen=True)
class Activity:
    """An observed use of a session, with the user that owns it."""

    ip: str
    used_at: datetime
    username: str | None
    user_id: str | None = None


@dataclass(frozen=True)
class IPHistory:
    """The two most recent observed activity timestamps for one address."""

    last: datetime
    previous: datetime | None = None


@dataclass(frozen=True)
class Snapshot:
    """The latest active session and its IP's history."""

    latest: Activity | None
    previous: datetime | None = None
    new_ip: bool = False
    metrics: dict[str, int | bool | datetime | None] = field(default_factory=dict)
    user_access: dict[str, Activity] = field(default_factory=dict)
    client_access: dict[str, Activity] = field(default_factory=dict)
    user_inventory: dict[str, dict[str, int | datetime | None]] = field(default_factory=dict)


async def async_read_activity(
    hass: HomeAssistant, users: list[User] | None = None
) -> dict[str, tuple[Activity, str | None]]:
    """Read a minimal snapshot from Core's in-memory auth manager."""
    activity = {}
    if users is None:
        users = await hass.auth.async_get_users()
    for user in users:
        for token in user.refresh_tokens.values():
            if token.last_used_at is None or not token.last_used_ip:
                continue
            try:
                ip = normalize_ip(token.last_used_ip)
            except ValueError:
                continue
            activity[token.id] = (
                Activity(ip, token.last_used_at, user.name, user.id),
                token.client_id,
            )
    return activity


def client_context(client_id: str | None) -> dict[str, str]:
    """Identify an OAuth client without exposing the raw identifier or URL path."""
    if not client_id:
        return {}
    details = {"client_id_hash": sha256(client_id.encode()).hexdigest()}
    try:
        url = urlsplit(client_id)
        if (
            url.scheme in ("http", "https")
            and url.hostname
            and not url.username
            and not url.password
            and len(url.hostname) <= 253
            and re.fullmatch(r"[a-z0-9.-]+", url.hostname)
        ):
            details["client_host"] = url.hostname
    except ValueError:
        pass
    return details


def client_label(client_id: str) -> str:
    """Use safe labels, including a stable suffix for opaque IDs."""
    details = client_context(client_id)
    host = details.get("client_host")
    if host == "oauth-redirect.googleusercontent.com":
        return f"Google ({host})"
    if host == "home-assistant.io":
        return "Home Assistant (home-assistant.io)"
    if host:
        return host
    return f"App {details['client_id_hash'][:8]}"


def source_client_context(
    rows: dict[str, tuple[Activity, str | None]],
    previous: dict[str, Activity] | None,
    ip: str,
) -> dict[str, str | bool]:
    """Attribute a source only when every observed session at that IP agrees."""
    matching = {key: client for key, (row, client) in rows.items() if row.ip == ip}
    clients = set(matching.values())
    if len(clients) != 1 or None in clients or "" in clients:
        return {}
    client = next(iter(clients))
    return {
        **client_context(client),
        "existing_session": previous is not None and matching.keys() <= previous.keys(),
    }


def latest_activity_by_key(
    rows: Iterable[tuple[str | None, Activity]],
) -> dict[str, Activity]:
    """Find the newest observation for each selected account or client."""
    latest: dict[str, Activity] = {}
    for key, row in rows:
        if key is not None and (key not in latest or row.used_at > latest[key].used_at):
            latest[key] = row
    return latest


def load_history(rows: dict) -> dict[str, IPHistory]:
    """Read current storage and migrate timestamps from the legacy YAML."""
    history = {}
    for key, row in rows.items():
        if not isinstance(key, str) or not isinstance(row, dict):
            continue
        try:
            ip = normalize_ip(key)
        except ValueError:
            continue
        last = parse_timestamp(
            row.get("last") or row.get("last_used_at") or row.get("last_authenticated")
        )
        if last is None:
            continue
        previous = parse_timestamp(
            row.get("previous") or row.get("prev_used_at") or row.get("previous_authenticated_time")
        )
        existing = history.get(ip)
        timestamps = {stamp for stamp in (last, previous) if stamp is not None and stamp <= last}
        if existing is not None:
            timestamps.add(existing.last)
            if existing.previous is not None:
                timestamps.add(existing.previous)
        ordered = sorted(timestamps, reverse=True)
        history[ip] = IPHistory(ordered[0], ordered[1] if len(ordered) > 1 else None)
    return history


class ActivityHistory:
    """Track session changes and remember addresses across restarts."""

    def __init__(self, known: dict[str, IPHistory], retention_days: int) -> None:
        self.known = known
        self.retention = timedelta(days=retention_days)
        self.sessions: dict[str, Activity] | None = None

    def update(
        self, sessions: dict[str, Activity], now: datetime
    ) -> tuple[Snapshot, list[Activity]]:
        """Advance history and emit each newly observed address once."""
        cutoff = now - self.retention
        self.known = {ip: row for ip, row in self.known.items() if row.last >= cutoff}
        changed = (
            row
            for session, row in sessions.items()
            if row.used_at >= cutoff
            and (self.sessions is None or row != self.sessions.get(session))
        )
        new_ips = {}
        for row in sorted(changed, key=lambda row: row.used_at):
            known = self.known.get(row.ip)
            if known is None:
                self.known[row.ip] = IPHistory(row.used_at)
                if self.sessions is not None:
                    new_ips[row.ip] = row
            elif row.used_at > known.last:
                self.known[row.ip] = IPHistory(row.used_at, known.last)
            elif row.used_at < known.last and (
                known.previous is None or row.used_at > known.previous
            ):
                self.known[row.ip] = IPHistory(known.last, row.used_at)
        self.sessions = sessions
        latest = max(sessions.values(), key=lambda row: row.used_at, default=None)
        if latest is None:
            return Snapshot(None), list(new_ips.values())
        known = self.known.get(latest.ip)
        previous = known.previous if known and known.last == latest.used_at else None
        if (
            known
            and known.last > latest.used_at
            and known.previous
            and known.previous < latest.used_at
        ):
            previous = known.previous
        return Snapshot(latest, previous, latest.ip in new_ips), list(new_ips.values())
