"""Bounded address lookups shared by access events and the latest IP sensor."""

import asyncio
from collections import OrderedDict, deque
from collections.abc import Callable
from datetime import datetime, timedelta
import socket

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

    def __init__(self, hass: HomeAssistant, provider: str | None, event_lookups: bool):
        self.hass = hass
        self.provider = provider
        self.event_lookups = event_lookups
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

    def lookup(self, ip: str, notify: Listener, hostname: str | None = None) -> None:
        """Deliver cached or partial context without blocking the event loop."""
        if (result := self.cached(ip)) is not None:
            notify(result)
            return
        if ip in self._pending:
            if len(self._pending[ip]) < MAX_WAITERS:
                self._pending[ip].append(notify)
            else:
                notify({})
            return
        scope = network_scope(ip)
        geo = scope == "public" and self.provider is not None
        dns = self.event_lookups and scope != "special" and not hostname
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
        self._pending[ip] = [notify]
        task = self.hass.async_create_task(
            self._resolve(ip, geo, dns, hostname), "IP Access address lookup"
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

    async def _resolve(
        self, ip: str, geo: bool, dns: bool, hostname: str | None
    ) -> None:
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
        self._cache[ip] = (dt_util.utcnow() + ttl, result)
        if len(self._cache) > MAX_CACHE:
            self._cache.popitem(last=False)
        for notify in self._pending.pop(ip):
            notify(result)

    def cancel(self) -> None:
        """Discard outstanding work when the integration unloads."""
        for task in self._tasks:
            task.cancel()
        self._started.clear()
        self._pending.clear()
        self._cache.clear()
