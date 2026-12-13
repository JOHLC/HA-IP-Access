"""Optional public-IP geolocation."""

from ipaddress import ip_address

from aiohttp import ClientError, ClientSession, ClientTimeout

PROVIDERS = {
    "ipapi": "https://ipapi.co/{}/json/",
    "extreme": "https://extreme-ip-lookup.com/json/{}",
    "ipvigilante": "https://ipvigilante.com/json/{}",
}


async def async_lookup(
    session: ClientSession, ip: str, provider: str
) -> dict[str, str]:
    """Return optional geolocation for a public unicast address."""
    address = ip_address(ip)
    if not address.is_global or address.is_multicast or address.is_reserved:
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
    fields = {
        "country": data.get("country_name") or data.get("country"),
        "region": data.get("subdivision_1_name") or data.get("region"),
        "city": data.get("city_name") or data.get("city"),
        "network_organization": data.get("org") or data.get("organization"),
        "asn": data.get("asn"),
        "timezone": data.get("timezone"),
    }
    return {key: value for key, value in fields.items() if isinstance(value, str)}
