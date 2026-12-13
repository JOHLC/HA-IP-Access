"""Pure calculations for IP Access observations and diagnostics."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from ipaddress import ip_address, ip_network
import re

from .activity import Activity, IPHistory, normalize_ip, parse_timestamp

DAY = timedelta(days=1)
WEEK = timedelta(days=7)
HOUR = timedelta(hours=1)
STALE_TOKEN_AGE = timedelta(days=30)
BAN_WARNING_REMAINING = 3
CGNAT = ip_network("100.64.0.0/10")
_AUTH_FAILURE = re.compile(
    r"^Login attempt or request with invalid authentication from [^\r\n]*?"
    r"\(([0-9A-Fa-f:.]+)\)\.(?: |$)"
)


def source_type(value: str) -> tuple[str, str]:
    """Classify an IP without assuming a private address is on the LAN."""
    address = ip_address(value)
    family = f"IPv{address.version}"
    if address.is_unspecified:
        return family, "unspecified"
    if address.is_loopback:
        return family, "loopback"
    if address.is_link_local:
        return family, "link_local"
    if address.is_multicast:
        return family, "multicast"
    if address in CGNAT:
        return family, "shared"
    if address.is_reserved:
        return family, "reserved"
    if address.is_global:
        return family, "public"
    return family, "non_public"


def observed_counts(history: Mapping[str, IPHistory], now: datetime) -> dict[str, int]:
    """Count distinct retained addresses by last observation."""
    return {
        "known_source_ips": len(history),
        "unique_source_ips_24h": sum(row.last >= now - DAY for row in history.values()),
        "unique_source_ips_7d": sum(row.last >= now - WEEK for row in history.values()),
    }


def source_changes(
    previous: Mapping[str, Activity] | None, current: Mapping[str, Activity]
) -> list[tuple[Activity, Activity]]:
    """Find changed sources for sessions present in consecutive snapshots."""
    if previous is None:
        return []
    return [
        (old, activity)
        for session_id, activity in current.items()
        if (old := previous.get(session_id))
        and activity.ip != old.ip
        and activity.used_at > old.used_at
    ]


def parse_invalid_auth(data: Mapping, now: datetime) -> tuple[str, datetime] | None:
    """Extract a validated IP and time from a Core ban warning."""
    if data.get("name") != "homeassistant.components.http.ban" or data.get("level") != "WARNING":
        return None
    messages = data.get("message")
    if isinstance(messages, str):
        messages = [messages]
    if not isinstance(messages, list) or not messages or not isinstance(messages[0], str):
        return None
    match = _AUTH_FAILURE.match(messages[0])
    if match is None:
        return None
    try:
        address = normalize_ip(match[1])
        timestamp = data.get("timestamp")
        when = datetime.fromtimestamp(timestamp, UTC) if isinstance(timestamp, (float, int)) else now
    except (ValueError, OSError, OverflowError):
        return None
    return address, min(when, now)


class ObservationHistory:
    """Persist timestamp counts without retaining invalid-auth request text."""

    def __init__(self, data: Mapping) -> None:
        self.new_sources = self._load_times(data.get("new_sources"))
        self.invalid_auth = self._load_times(data.get("invalid_auth"))
        self.last_invalid = parse_timestamp(data.get("last_invalid"))
        self.last_ban = parse_timestamp(data.get("last_ban"))

    @staticmethod
    def _load_times(value: object) -> list[datetime]:
        if not isinstance(value, list):
            return []
        return sorted(parsed for item in value if (parsed := parse_timestamp(item)) is not None)

    def prune(self, now: datetime) -> bool:
        """Keep only the longest reporting window for each series."""
        total = len(self.new_sources) + len(self.invalid_auth)
        self.new_sources = [time for time in self.new_sources if now - WEEK <= time <= now]
        self.invalid_auth = [time for time in self.invalid_auth if now - DAY <= time <= now]
        return total != len(self.new_sources) + len(self.invalid_auth)

    def record_invalid(self, when: datetime) -> None:
        """Record an observed invalid-auth warning."""
        self.invalid_auth.append(when)
        if self.last_invalid is None or when > self.last_invalid:
            self.last_invalid = when

    def values(self, now: datetime) -> dict[str, int | datetime | None]:
        """Calculate values for the rolling diagnostics."""
        return {
            "new_source_ips_24h": sum(time >= now - DAY for time in self.new_sources),
            "new_source_ips_7d": len(self.new_sources),
            "invalid_auth_requests_1h": sum(time >= now - HOUR for time in self.invalid_auth),
            "invalid_auth_requests_24h": len(self.invalid_auth),
            "last_invalid_auth_request": self.last_invalid,
        }

    def serialize(self) -> dict:
        """Return a timestamp-only representation."""
        return {
            "new_sources": [time.isoformat() for time in self.new_sources],
            "invalid_auth": [time.isoformat() for time in self.invalid_auth],
            "last_invalid": self.last_invalid.isoformat() if self.last_invalid else None,
            "last_ban": self.last_ban.isoformat() if self.last_ban else None,
        }


@dataclass(frozen=True)
class Session:
    """Non-secret metadata about an issued session or long-lived token."""

    user_id: str
    kind: str
    created_at: datetime
    last_used_at: datetime | None
    expires_at: datetime | None


def inventory_counts(sessions: Mapping[str, Session], now: datetime) -> dict[str, int | datetime | None]:
    """Summarize retained credentials without exposing identifiers."""
    issued = [item for item in sessions.values() if item.kind == "normal"]
    api = [item for item in sessions.values() if item.kind == "long_lived_access_token"]
    return {
        "issued_sessions": len(issued),
        "long_lived_api_tokens": len(api),
        "stale_api_tokens": sum(
            (item.last_used_at or item.created_at) <= now - STALE_TOKEN_AGE for item in api
        ),
        "newest_session_created": max((item.created_at for item in issued), default=None),
        "next_session_expiry": min(
            (item.expires_at for item in issued if item.expires_at and item.expires_at > now),
            default=None,
        ),
    }


def inventory_changes(
    previous: Mapping[str, Session] | None, current: Mapping[str, Session]
) -> dict[str, int]:
    """Report observed changes in normal sessions, excluding long-lived tokens."""
    if previous is None:
        return {}
    old_ids = {key for key, item in previous.items() if item.kind == "normal"}
    new_ids = {key for key, item in current.items() if item.kind == "normal"}
    return {"session_added": len(new_ids - old_ids), "session_removed": len(old_ids - new_ids)}
