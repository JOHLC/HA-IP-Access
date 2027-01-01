"""Bounded address lookups shared by access events and the latest IP sensor."""

import asyncio
import socket
from collections import OrderedDict, deque
from collections.abc import Callable
from datetime import datetime, timedelta

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util

from .providers import async_lookup, network_scope
from .request_context import valid_hostname

TIMEOUT = 2.0
MAX_CONCURRENT = 6
MAX_WAITERS = 32
MAX_CACHE = 256
MAX_LOOKUPS_PER_MINUTE = 30
type Details = dict[str, str]
type Listener = Callable[[Details], None]


class AddressEnricher:
    """Share a single request per address and fall back to the original event."""

    def __init__(self, hass: HomeAssistant, provider: str | None, reverse_dns: bool):
        self.hass = hass
        self.provider = provider
        self.reverse_dns = reverse_dns
        self._cache: OrderedDict[str, tuple[datetime, Details]] = OrderedDict()
        self._started: deque[datetime] = deque()
        self._pending: dict[str, list[Listener]] = {}
        self._tasks: set[asyncio.Task] = set()
        self._dns: set[asyncio.Future] = set()

    def cached(self, ip: str) -> Details | None:
        if ip in self._cache:
            expires, result = self._cache[ip]
            if expires > dt_util.utcnow():
                self._cache.move_to_end(ip)
                return result
            del self._cache[ip]
        return None

    def lookup(
        self, ip: str, notify: Listener, hostname: str | None = None, *, allow_geo: bool = True
    ) -> None:
        """Deliver cached or partial context without blocking the event loop."""
        # DNS-only events must never inherit a sensor's public location lookup.
        key = ip if allow_geo else f"dns/{ip}"
        if (result := self.cached(key)) is not None:
            notify(result)
            return
        if key in self._pending:
            if len(self._pending[key]) < MAX_WAITERS:
                self._pending[key].append(notify)
            else:
                notify({})
            return
        scope = network_scope(ip)
        geo = allow_geo and scope == "public" and self.provider is not None
        dns = self.reverse_dns and scope != "special" and not hostname
        if len(self._pending) >= MAX_CONCURRENT or not (dns or geo):
            notify({})
            return
        now = dt_util.utcnow()
        while self._started and self._started[0] <= now - timedelta(minutes=1):
            self._started.popleft()
        if len(self._started) >= MAX_LOOKUPS_PER_MINUTE:
            notify({})
            return
        self._started.append(now)
        self._pending[key] = [notify]
        task = self.hass.async_create_task(
            self._resolve(key, ip, geo, dns, hostname), "IP Access address lookup"
        )
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _reverse(self, ip: str) -> Details:
        # A timed-out system resolver can keep running in the executor.
        if len(self._dns) >= MAX_CONCURRENT:
            return {}
        job = self.hass.async_add_executor_job(socket.gethostbyaddr, ip)
        self._dns.add(job)

        def finished(future):
            self._dns.discard(future)
            if not future.cancelled():
                future.exception()  # Retrieve late resolver failures after a timeout.

        job.add_done_callback(finished)
        host, _, _ = await asyncio.shield(job)
        if name := valid_hostname(host, ip):
            return {"hostname": name}
        return {}

    async def _location(self, ip: str) -> Details:
        if self.provider is None:
            return {}
        return await async_lookup(async_get_clientsession(self.hass), ip, self.provider)

    async def _resolve(self, key: str, ip: str, geo: bool, dns: bool, hostname: str | None) -> None:
        async def limited(request) -> Details:
            async with asyncio.timeout(TIMEOUT):
                return await request

        requests = []
        if geo:
            requests.append(limited(self._location(ip)))
        if dns:
            requests.append(limited(self._reverse(ip)))
        parts = await asyncio.gather(*requests, return_exceptions=True)
        result = {"hostname": hostname} if hostname else {}
        for part in parts:
            if isinstance(part, dict):
                result.update(part)
        ttl = (
            timedelta(hours=12)
            if all(isinstance(p, dict) and p for p in parts)
            else timedelta(minutes=10)
        )
        self._cache[key] = (dt_util.utcnow() + ttl, result)
        if len(self._cache) > MAX_CACHE:
            self._cache.popitem(last=False)
        for notify in self._pending.pop(key, ()):
            notify(result)

    def cancel(self) -> None:
        """Complete each waiter with basic details before cancelling network I/O."""
        pending, self._pending = self._pending, {}
        for task in self._tasks:
            task.cancel()
        self._started.clear()
        self._cache.clear()
        for listeners in pending.values():
            for notify in listeners:
                notify({})
