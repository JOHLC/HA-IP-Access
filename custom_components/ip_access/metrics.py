"""Pure calculations for IP Access observations and diagnostics."""

from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from ipaddress import ip_address, ip_network
import re

from .activity import Activity, IPHistory, normalize_ip, parse_timestamp
from .request_context import request_context

MAX_SOURCES = 2048
DAY = timedelta(days=1)
WEEK = timedelta(days=7)
HOUR = timedelta(hours=1)
STALE_TOKEN_AGE = timedelta(days=30)
BAN_WARNING_REMAINING = 3
CGNAT = ip_network("100.64.0.0/10")
_AUTH_FAILURE = re.compile(
    r"^Login attempt or request with invalid authentication from ([^\r\n]*?)"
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


@dataclass(frozen=True)
class InvalidAuth:
    """The safe subset of an invalid authentication warning."""

    ip: str
    observed_at: datetime
    details: dict[str, str]


def parse_invalid_auth(data: Mapping, now: datetime) -> InvalidAuth | None:
    """Keep counting valid warnings even when optional request details are absent."""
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
        address = normalize_ip(match[2])
        timestamp = data.get("timestamp")
        when = datetime.fromtimestamp(timestamp, UTC) if isinstance(timestamp, (float, int)) else now
    except (ValueError, OSError, OverflowError):
        return None
    details = request_context(match[1].strip(), messages[0][match.end():], address)
    return InvalidAuth(address, min(when, now), details)


class _RollingCounts:
    """One bucket per UTC minute. Recalculate totals only when the minute changes."""

    def __init__(self, value: object, short: timedelta, long: timedelta) -> None:
        self._short = short // timedelta(minutes=1)
        self._long = long // timedelta(minutes=1)
        self._buckets: dict[int, int] = {}
        self._minute: int | None = None
        self.recent = self.total = 0
        if isinstance(value, list):
            # Versions through 0.6.0 stored a list of individual timestamps.
            for item in value:
                if (when := parse_timestamp(item)) is not None:
                    self.record(when)
        elif isinstance(value, dict):
            for key, count in value.items():
                if (
                    isinstance(key, str) and key.isdecimal() and len(key) <= 10
                    and type(count) is int and count > 0
                ):
                    self._buckets[int(key)] = count

    def record(self, when: datetime) -> None:
        minute = int(when.timestamp() // 60)
        self._buckets[minute] = self._buckets.get(minute, 0) + 1
        if minute == self._minute:
            self.recent += 1
            self.total += 1
        else:
            self._minute = None

    def advance(self, now: datetime) -> bool:
        minute = int(now.timestamp() // 60)
        if self._minute == minute:
            return False
        self._minute = minute
        old_size = len(self._buckets)
        self._buckets = {
            key: count for key, count in self._buckets.items()
            if minute - self._long <= key <= minute
        }
        self.total = sum(self._buckets.values())
        self.recent = sum(
            count for key, count in self._buckets.items() if key >= minute - self._short
        )
        return len(self._buckets) != old_size

    def serialize(self) -> dict[str, int]:
        return {str(key): count for key, count in self._buckets.items()}


def _source_key(ip: str) -> str:
    return sha256(normalize_ip(ip).encode()).hexdigest()


class ObservationHistory:
    """Persist only rolling counts and the latest warning and ban timestamps."""

    def __init__(self, data: Mapping) -> None:
        self.new_sources = _RollingCounts(data.get("new_sources"), DAY, WEEK)
        self.invalid_auth = _RollingCounts(data.get("invalid_auth"), HOUR, DAY)
        self._sources: OrderedDict[str, _RollingCounts] = OrderedDict()
        self._minute: int | None = None
        sources = data.get("invalid_by_source")
        if isinstance(sources, dict):
            for key, buckets in sources.items():
                if isinstance(key, str) and re.fullmatch("[0-9a-f]{64}", key):
                    self._sources[key] = _RollingCounts(buckets, HOUR, HOUR)
                    if len(self._sources) > MAX_SOURCES:
                        self._sources.popitem(last=False)
        self.last_invalid = parse_timestamp(data.get("last_invalid"))
        self.last_ban = parse_timestamp(data.get("last_ban"))

    def prune(self, now: datetime) -> bool:
        sources_pruned = self.new_sources.advance(now)
        invalid_pruned = self.invalid_auth.advance(now)
        minute = int(now.timestamp() // 60)
        if self._minute != minute:
            self._minute = minute
            for key, counts in list(self._sources.items()):
                if counts.advance(now):
                    invalid_pruned = True
                if not counts.total:
                    del self._sources[key]
                    invalid_pruned = True
        return sources_pruned or invalid_pruned

    def record_new_source(self, when: datetime) -> None:
        self.new_sources.record(when)

    def source_count(self, ip: str, now: datetime) -> int:
        """Count observed warnings for this source only, including the current one."""
        if counts := self._sources.get(_source_key(ip)):
            counts.advance(now)
            return counts.total
        return 0

    def record_invalid(self, when: datetime, ip: str | None = None) -> None:
        self.invalid_auth.record(when)
        if ip:
            key = _source_key(ip)
            if key not in self._sources:
                self._sources[key] = _RollingCounts({}, HOUR, HOUR)
            self._sources.move_to_end(key)
            self._sources[key].record(when)
            if len(self._sources) > MAX_SOURCES:
                self._sources.popitem(last=False)
        if self.last_invalid is None or when > self.last_invalid:
            self.last_invalid = when

    def values(self, now: datetime) -> dict[str, int | datetime | None]:
        self.prune(now)
        return {
            "new_source_ips_24h": self.new_sources.recent,
            "new_source_ips_7d": self.new_sources.total,
            "invalid_auth_requests_1h": self.invalid_auth.recent,
            "invalid_auth_requests_24h": self.invalid_auth.total,
            "last_invalid_auth_request": self.last_invalid,
        }

    def serialize(self) -> dict:
        return {
            "new_sources": self.new_sources.serialize(),
            "invalid_auth": self.invalid_auth.serialize(),
            "invalid_by_source": {
                key: counts.serialize() for key, counts in self._sources.items()
            },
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
