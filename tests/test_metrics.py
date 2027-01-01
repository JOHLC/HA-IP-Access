"""Regression tests for the new IP Access observations."""

import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType
from unittest import TestCase

# Load the platform-independent modules without starting a Home Assistant instance.
package = ModuleType("_ip_access_metrics")
package.__path__ = [str(Path(__file__).resolve().parents[1] / "custom_components" / "ip_access")]
sys.modules[package.__name__] = package

from _ip_access_metrics.activity import Activity, IPHistory
from _ip_access_metrics.metrics import (
    ObservationHistory,
    Session,
    inventory_changes,
    inventory_counts,
    observed_counts,
    parse_invalid_auth,
    source_changes,
    source_type,
)

NOW = datetime(2026, 12, 12, 18, tzinfo=UTC)


class MetricsTests(TestCase):
    def test_distinct_ip_counts_use_last_observed_time(self):
        rows = {
            "192.0.2.1": IPHistory(NOW - timedelta(hours=24)),
            "192.0.2.2": IPHistory(NOW - timedelta(days=2)),
            "192.0.2.3": IPHistory(NOW - timedelta(days=8)),
        }
        self.assertEqual(
            observed_counts(rows, NOW),
            {"known_source_ips": 3, "unique_source_ips_24h": 1, "unique_source_ips_7d": 2},
        )

    def test_source_change_requires_same_session_and_advancing_timestamp(self):
        before = Activity("192.0.2.1", NOW, "Example", "a")
        after = Activity("192.0.2.2", NOW + timedelta(seconds=1), "Example", "a")
        stale = Activity(after.ip, NOW, after.username, after.user_id)
        self.assertEqual(source_changes(None, {"one": after}), [])
        self.assertEqual(source_changes({"one": before}, {"two": after}), [])
        self.assertEqual(source_changes({"one": before}, {"one": stale}), [])
        self.assertEqual(source_changes({"one": before}, {"one": after}), [(before, after)])

    def test_classifies_ipv6_and_shared_ipv4(self):
        self.assertEqual(source_type("::1"), ("IPv6", "loopback"))
        self.assertEqual(source_type("100.64.1.2"), ("IPv4", "shared"))
        self.assertEqual(source_type("1.1.1.1"), ("IPv4", "public"))

    def test_failure_parser_extracts_only_validated_address_and_time(self):
        data = {
            "name": "homeassistant.components.http.ban",
            "level": "WARNING",
            "message": [
                "Login attempt or request with invalid authentication from example.test "
                "(2001:db8::1). Requested URL: '/example?private=arbitrary'. (untrusted text)"
            ],
            "timestamp": NOW.timestamp() - 2,
        }
        result = parse_invalid_auth(data, NOW)
        self.assertEqual(result.ip, "2001:db8::1")
        self.assertEqual(result.observed_at, NOW - timedelta(seconds=2))
        self.assertEqual(result.details, {"hostname": "example.test"})
        self.assertIsNone(parse_invalid_auth({**data, "name": "custom_components.example"}, NOW))
        self.assertIsNone(parse_invalid_auth({**data, "message": ["Banned IP 192.0.2.1"]}, NOW))

    def test_context_limits_and_unrecognized_requests(self):
        for host, path, client, expected in [
            ("192.0.2.8", "/api/config?secret=unknown", "curl/8.0", {"request_path": "/api/config", "client": "curl 8"}),
            ("192.0.2.8", "/api/webhook/private", "curl/8.0", {"request_path": "/api/webhook/…", "client": "curl 8"}),
            ("<script>", "/private/file", "unrecognized", {}),
            ("host.test", "/auth/token?secret", "Firefox/132.1", {"request_path": "/auth/token", "client": "Firefox 132", "hostname":"host.test"}),
            ("192.0.2.8", "/api/websocket", "Mozilla/5.0 (iPhone) Version/17.1 Mobile Safari/604.1", {"request_path":"/api/websocket","client":"Safari 17","operating_system":"iPhone"}),
        ]:
            with self.subTest(path=path):
                result = parse_invalid_auth({
                    "name":"homeassistant.components.http.ban",
                    "level":"WARNING",
                    "message":(
                        f"Login attempt or request with invalid authentication from {host} (192.0.2.8). "
                        f"Requested URL: '{path}'. ({client})"
                    )
                }, NOW)
                self.assertEqual(result.details, expected)

    def test_source_windows_are_independent_and_expire(self):
        history = ObservationHistory({})
        history.record_invalid(NOW, "10.0.0.1")
        history.record_invalid(NOW, "::ffff:10.0.0.1")
        history.record_invalid(NOW, "10.0.0.2")
        saved = history.serialize()
        self.assertNotIn("10.0.0.", str(saved))
        restored = ObservationHistory(saved)
        self.assertEqual(restored.source_count("10.0.0.1", NOW), 2)
        self.assertEqual(restored.source_count("10.0.0.2", NOW), 1)
        self.assertTrue(restored.prune(NOW + timedelta(minutes=61)))
        self.assertFalse(restored.serialize()["invalid_by_source"])
        self.assertEqual(restored.invalid_auth.total, 3)

    def test_rolling_history_restores_and_drops_expired_data(self):
        history = ObservationHistory({})
        for when in [NOW - timedelta(days=8), NOW - timedelta(days=3), NOW]:
            history.record_new_source(when)
        history.record_invalid(NOW - timedelta(hours=25))
        history.record_invalid(NOW - timedelta(hours=2))
        history.record_invalid(NOW)
        history.last_ban = NOW - timedelta(days=5)
        restored = ObservationHistory(history.serialize())
        self.assertTrue(restored.prune(NOW))
        self.assertEqual(restored.values(NOW), {
            "new_source_ips_24h": 1,
            "new_source_ips_7d": 2,
            "invalid_auth_requests_1h": 1,
            "invalid_auth_requests_24h": 2,
            "last_invalid_auth_request": NOW,
        })
        self.assertEqual(restored.last_ban, history.last_ban)
        self.assertFalse(restored.prune(NOW))

    def test_legacy_rolling_counts_and_bursts(self):
        history = ObservationHistory({
            "invalid_auth": [NOW.isoformat(), "bad", (NOW - timedelta(hours=2)).isoformat()],
            "new_sources": [(NOW - timedelta(days=2)).isoformat(), NOW.isoformat()],
        })
        for _ in range(10000):
            history.record_invalid(NOW)
            history.values(NOW)
        self.assertEqual(len(history.serialize()["invalid_auth"]), 2)
        restored = ObservationHistory(history.serialize())
        values = restored.values(NOW)
        self.assertEqual(values["invalid_auth_requests_1h"], 10001)
        self.assertEqual(values["invalid_auth_requests_24h"], 10002)
        self.assertEqual(values["new_source_ips_24h"], 1)
        self.assertEqual(values["new_source_ips_7d"], 2)
        self.assertEqual(restored.values(NOW + timedelta(minutes=61))["invalid_auth_requests_1h"], 0)
        self.assertEqual(restored.values(NOW + timedelta(days=1, minutes=1))["invalid_auth_requests_24h"], 0)

    def test_inventory_separates_sessions_and_api_tokens(self):
        old = NOW - timedelta(days=31)
        expiry = NOW + timedelta(days=5)
        browser = Session("a", "normal", old, NOW, expiry)
        api = Session("a", "long_lived_access_token", old, None, None)
        recent_api = Session("b", "long_lived_access_token", old, NOW, None)
        current = {"one": browser, "two": api, "three": recent_api}
        self.assertEqual(inventory_counts(current, NOW), {
            "issued_sessions": 1,
            "long_lived_api_tokens": 2,
            "stale_api_tokens": 1,
            "newest_session_created": old,
            "next_session_expiry": expiry,
        })
        self.assertEqual(inventory_changes(None, current), {})
        self.assertEqual(
            inventory_changes({"old": browser, "two": api}, current),
            {"session_added": 1, "session_removed": 1},
        )
