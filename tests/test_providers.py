"""Regression tests for optional IP enrichment."""

from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, MagicMock

from providers import async_lookup


class ProviderTests(IsolatedAsyncioTestCase):
    async def test_nonpublic_ips_never_make_network_requests(self):
        session = MagicMock()
        for address in ("192.168.0.1", "100.64.0.1", "fc00::1", "ff02::1", "127.0.0.1", "::ffff:10.0.0.1", "192.0.2.1", "224.0.0.1", "fe80::1%eth0"):
            with self.subTest(address=address):
                self.assertEqual(await async_lookup(session, address, "ipapi"), {})
        session.get.assert_not_called()

    async def test_provider_outage_returns_no_enrichment(self):
        session = MagicMock()
        session.get.return_value.__aenter__.side_effect = TimeoutError
        self.assertEqual(await async_lookup(session, "1.1.1.1", "ipapi"), {})

    async def test_provider_response_must_contain_valid_fields(self):
        session = MagicMock()
        response = session.get.return_value.__aenter__.return_value
        response.status = 200
        response.json = AsyncMock(return_value=["not", "an", "object"])
        self.assertEqual(await async_lookup(session, "1.1.1.1", "ipapi"), {})
        response.json.return_value = {"country_name": "Example", "region": 42, "asn": 64500, "org": "Example network"}
        self.assertEqual(
            await async_lookup(session, "1.1.1.1", "ipapi"),
            {"country": "Example", "asn": "AS64500", "network_organization": "Example network"},
        )
