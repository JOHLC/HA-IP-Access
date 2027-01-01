"""Bounded, opt-in activity history for the administrator panel."""

from collections import deque
from collections.abc import Callable
from datetime import datetime, timedelta
from uuid import uuid4

from .activity import normalize_ip, parse_timestamp
from .providers import coordinates, network_scope

MAX_EVENTS = 1000
MAX_DAYS = 30
TIME_FIELDS = {
    "new_session_created": "created_at",
    "new_source_ip": "last_used_at",
    "invalid_auth_detected": "observed_at",
    "ip_ban_added": "banned_at",
    "ip_ban_removed": None,
}
CONTEXT = ("username", "client_host", "client", "operating_system", "request_path")
GEO = ("country", "region", "city", "network_organization", "asn", "timezone")
DETAILS = ("hostname", *GEO)


def _copy_text(target: dict, source: dict, keys: tuple[str, ...]) -> None:
    for key in keys:
        if isinstance(value := source.get(key), str) and value:
            target[key] = value[:254]


class Journal:
    """Store small allowlisted records, never token, request or raw log objects."""

    def __init__(self, days: int, excluded: Callable[[str], bool]) -> None:
        self.days = max(1, min(days, MAX_DAYS))
        self.excluded = excluded
        self.rows: deque[dict] = deque(maxlen=MAX_EVENTS)
        self.revision = uuid4().hex
        self.serial = 0
        self.truncated = False

    def restore(self, saved: object, now: datetime) -> bool:
        """Recheck exclusions, privacy and age even on a settings reload."""
        if not isinstance(saved, dict) or not isinstance(saved.get("rows"), list):
            return False
        self.truncated = saved.get("truncated") is True
        rows = saved["rows"]
        for row in rows[-MAX_EVENTS:]:
            if isinstance(row, dict) and (when := parse_timestamp(row.get("time"))):
                self.append(row.get("kind"), row, when)
        self.prune(now)
        return rows != list(self.rows)

    def append(self, kind: str, data: dict, now: datetime) -> dict | None:
        """Record at observation time, even if enrichment never completes."""
        if not isinstance(kind, str) or kind not in TIME_FIELDS:
            return None
        if kind == "new_source_ip" and data.get("new_session") is True:
            return None  # The sign-in already carries the new address flag.
        address = data.get("ip")
        if not isinstance(address, str):
            return None
        try:
            ip = normalize_ip(address)
            if self.excluded(address):
                return None
        except ValueError:
            return None
        field = TIME_FIELDS[kind]
        when = (parse_timestamp(data.get(field)) if field else None) or now
        row = {"kind": kind, "time": when.isoformat(), "ip": ip, "scope": network_scope(ip)}
        if kind == "new_session_created" and type(data.get("new_ip")) is bool:
            row["new_ip"] = data["new_ip"]
        if type(count := data.get("source_invalid_auth_requests_1h")) is int and count >= 0:
            row["source_invalid_auth_requests_1h"] = count
        _copy_text(row, data, CONTEXT)
        self.enrich(row, data)
        if len(self.rows) == MAX_EVENTS:
            self.truncated = True
        self.rows.append(row)
        return row

    def enrich(self, row: dict, details: dict) -> None:
        """Only public addresses can receive provider locations."""
        if row["scope"] == "public":
            _copy_text(row, details, DETAILS)
            row.update(coordinates(details))
        else:
            _copy_text(row, details, ("hostname",))
        self.serial += 1

    def prune(self, now: datetime) -> bool:
        cutoff = now - timedelta(days=self.days)
        size = len(self.rows)
        # ISO UTC with a fixed offset. Handle both whole seconds and fractions.
        self.rows = deque(
            (row for row in self.rows if cutoff <= datetime.fromisoformat(row["time"]) <= now),
            maxlen=MAX_EVENTS,
        )
        if len(self.rows) == size:
            return False
        self.serial += 1
        if not self.rows:
            self.truncated = False
        return True

    def serialize(self) -> dict:
        """Snapshot the rows so later enrichment cannot mutate a pending save."""
        return {"rows": [dict(row) for row in self.rows], "truncated": self.truncated}

    @property
    def version(self) -> str:
        return f"{self.revision}:{self.serial}"
