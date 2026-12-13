"""Read-only adapters for Home Assistant authentication and HTTP state."""

from dataclasses import dataclass
from datetime import UTC, datetime

from homeassistant.auth.models import TOKEN_TYPE_LONG_LIVED_ACCESS_TOKEN, TOKEN_TYPE_NORMAL, User
from homeassistant.components.http.ban import (
    KEY_BAN_MANAGER,
    KEY_FAILED_LOGIN_ATTEMPTS,
    KEY_LOGIN_THRESHOLD,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.hassio import get_supervisor_ip, is_hassio

from .metrics import BAN_WARNING_REMAINING, Session


@dataclass(frozen=True)
class HTTPDiagnostics:
    """Current HTTP enforcement data, or unavailable before HTTP starts."""

    enabled: bool | None
    threshold: int | None
    bans: dict[str, datetime] | None
    nearing_threshold: int | None


def read_http(hass: HomeAssistant) -> HTTPDiagnostics:
    """Inspect Core's live ban manager without modifying it."""
    server = getattr(hass, "http", None)
    if server is None:
        return HTTPDiagnostics(None, None, None, None)
    app = server.app
    if (manager := app.get(KEY_BAN_MANAGER)) is None:
        return HTTPDiagnostics(False, None, {}, None)
    threshold = app.get(KEY_LOGIN_THRESHOLD)
    bans = manager.ip_bans_lookup
    approaching = None
    if threshold is not None and threshold > 0:
        counters = app.get(KEY_FAILED_LOGIN_ATTEMPTS, {})
        supervisor_ip = get_supervisor_ip() if counters and is_hassio(hass) else None
        approaching = sum(
            0 < threshold - attempts <= BAN_WARNING_REMAINING
            for address, attempts in counters.items()
            if address not in bans and str(address) != supervisor_ip
        )
    return HTTPDiagnostics(
        True,
        threshold if threshold is not None and threshold > 0 else None,
        {str(address): ban.banned_at for address, ban in bans.items()},
        approaching,
    )


def record_inventory(
    users: list[User], excluded_clients: set[str], now: datetime
) -> dict[str, Session]:
    """Copy non-secret metadata for retained human-account credentials."""
    return {
        token.id: Session(
            user.id,
            token.token_type,
            token.created_at,
            token.last_used_at,
            datetime.fromtimestamp(token.expire_at, UTC) if token.expire_at else None,
        )
        for user in users if user.is_active and not user.system_generated
        for token in user.refresh_tokens.values()
        if token.token_type in (TOKEN_TYPE_NORMAL, TOKEN_TYPE_LONG_LIVED_ACCESS_TOKEN)
        and token.client_id not in excluded_clients
        and not (token.expire_at and token.expire_at <= now.timestamp())
    }
