"""Reduce a Core warning to a hostname, known route and reported client family."""

import re
from ipaddress import ip_address

_REQUEST = re.compile(r"Requested URL: '([^'\r\n]*)'\. \(([^\r\n]*)\)")
_HOST_LABEL = re.compile(r"[a-zA-Z0-9_](?:[a-zA-Z0-9_-]{0,61}[a-zA-Z0-9_])?")
# Return only fixed route names. Paths may include credentials, webhook IDs
# or other private identifiers, even without a query string.
_ROUTES = (
    "/auth/login_flow",
    "/auth/authorize",
    "/auth/token",
    "/api/config",
    "/api/websocket",
    "/api/webhook",
    "/api/mobile_app",
    "/api/states",
    "/api/services",
    "/api/camera_proxy",
    "/api/hassio",
    "/api",
    "/auth",
)
# Order matters. Edge and Opera also advertise Chrome and Safari.
_CLIENTS = (
    ("Home Assistant", r"Home ?Assistant(?:Companion)?(?:/| )"),
    ("Edge", r"(?:Edg|EdgiOS|EdgA|Edge)/"),
    ("Opera", r"OPR/"),
    ("Firefox", r"(?:Firefox|FxiOS)/"),
    ("Chrome", r"(?:Chrome|CriOS)/"),
    ("Safari", r"Version/(?=\d+\.[^)\r\n]*Safari/)"),
    ("curl", r"curl/"),
    ("Python Requests", r"python-requests/"),
    ("aiohttp", r"aiohttp/"),
)
_SYSTEMS = (
    ("Android", "Android"),
    ("iPhone", "iPhone"),
    ("iPad", "iPad"),
    ("Windows", "Windows NT"),
    ("ChromeOS", "CrOS"),
    ("macOS", "Macintosh"),
    ("Linux", "Linux"),
)


def _client(agent: str) -> str | None:
    """Use fixed labels and at most four digits from the reported version."""
    for name, pattern in _CLIENTS:
        if match := re.search(r"\b" + pattern + r"([0-9]{1,4})(?![0-9])", agent, re.I):
            return f"{name} {match[1]}"
    return None


def valid_hostname(host: str, address: str) -> str | None:
    """Accept a DNS name, excluding literal IP fallback values."""
    host = host.removesuffix(".")
    if (
        host != address
        and len(host) <= 253
        and all(_HOST_LABEL.fullmatch(label) for label in host.split("."))
    ):
        try:
            ip_address(host)
        except ValueError:
            return host
    return None


def request_context(host: str, suffix: str, address: str) -> dict[str, str]:
    """Avoid persisting raw URLs, user agents or arbitrary text from the log."""
    result = {}
    if hostname := valid_hostname(host, address):
        result["hostname"] = hostname
    if not (match := _REQUEST.fullmatch(suffix)):
        return result
    path = match[1].partition("?")[0].partition("#")[0]
    for route in _ROUTES:
        if path == route or path.startswith(route + "/"):
            result["request_path"] = route if path == route else route + "/…"
            break

    agent = match[2][:1024]
    if client := _client(agent):
        result["client"] = client
    for system, marker in _SYSTEMS:
        if marker in agent:
            result["operating_system"] = system
            break
    return result
