"""Optional public-IP geolocation."""

from ipaddress import ip_address, ip_network
from math import isfinite
import re

from aiohttp import ClientError, ClientSession, ClientTimeout

PROVIDERS = {
    "ipapi": "https://ipapi.co/{}/json/",
    "extreme": "https://extreme-ip-lookup.com/json/{}",
    "ipvigilante": "https://ipvigilante.com/json/{}",
}


_LAN_NETWORKS = tuple(
    ip_network(net) for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")
)


def coordinates(data: dict) -> dict[str, str]:
    """Require a complete, finite pair. Accept numeric strings and actual zeroes."""
    lat = data.get("latitude", data.get("lat"))
    lon = data.get("longitude", data.get("lon", data.get("lng")))
    if any(type(v) not in (int, float, str) for v in (lat, lon)):
        return {}
    try:
        x, y = float(lat), float(lon)
    except (ValueError, OverflowError):
        return {}
    if not isfinite(x) or not isfinite(y) or abs(x) > 90 or abs(y) > 180:
        return {}
    return {"latitude": str(round(x, 2)), "longitude": str(round(y, 2))}


def network_scope(ip: str) -> str:
    """Keep special-use and scoped addresses out of provider queries."""
    address = ip_address(ip)
    if "%" in ip:
        return "special"
    if getattr(address, "ipv4_mapped", None):
        address = address.ipv4_mapped
    if any(address in net for net in _LAN_NETWORKS) or address.is_link_local or address.is_loopback:
        return "local"
    if address.is_global and not address.is_multicast and not address.is_reserved:
        return "public"
    return "special"


async def async_lookup(
    session: ClientSession, ip: str, provider: str
) -> dict[str, str]:
    """Return optional geolocation for a public unicast address."""
    address = ip_address(ip)
    if network_scope(ip) != "public":
        return {}
    try:
        async with session.get(
            PROVIDERS[provider].format(address),
            timeout=ClientTimeout(total=5),
            allow_redirects=False,
        ) as response:
            if response.status != 200:
                return {}
            data = await response.json()
    except (ClientError, TimeoutError, ValueError):
        return {}
    if not isinstance(data, dict) or data.get("error") or data.get("reserved"):
        return {}
    if data.get("status") in ("error", "fail"):
        return {}
    if provider == "ipvigilante":
        data = data.get("data")
        if not isinstance(data, dict):
            return {}
    asn = str(data.get("asn") or "").strip().upper()
    if asn.isdecimal():
        asn = f"AS{asn}"
    fields = {
        "country": data.get("country_name") or data.get("country"),
        "region": data.get("subdivision_1_name") or data.get("region"),
        "city": data.get("city_name") or data.get("city"),
        "network_organization": data.get("org") or data.get("organization"),
        "asn": asn if re.fullmatch(r"AS[0-9]{1,10}", asn) else None,
        "timezone": data.get("timezone"),
    }
    return coordinates(data) | {
        key: " ".join(value.split())[:96]
        for key, value in fields.items()
        if isinstance(value, str) and value.strip() and "<" not in value and ">" not in value
    }
