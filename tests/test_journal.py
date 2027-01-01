"""Test the private log without a Core instance or real lookups."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
import sys
from types import ModuleType
from unittest import TestCase

package = ModuleType("_ip_access_journal")
package.__path__ = [str(Path(__file__).resolve().parents[1] / "custom_components" / "ip_access")]
sys.modules[package.__name__] = package

from _ip_access_journal.journal import Journal, MAX_EVENTS
from _ip_access_journal.providers import coordinates


class JournalTests(TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 10, tzinfo=UTC)
        self.log = Journal(90, lambda ip: ip == "10.0.0.2")

    def test_sign_ins_and_new_sources(self):
        source = {"ip": "1.1.1.1", "new_ip": True, "username": "Sample"}
        row = self.log.append("new_session_created", source, self.now)
        self.log.append("new_source_ip", {**source, "new_session": True}, self.now)
        self.log.append("source_ip_changed", source, self.now)
        self.assertEqual(len(self.log.rows), 1)
        self.assertTrue(row["new_ip"])
        self.log.append("new_session_created", {**source, "new_ip": False}, self.now)
        self.log.append("new_source_ip", {"ip": "10.0.0.1"}, self.now)
        self.assertEqual(len(self.log.rows), 3)
        self.assertFalse(self.log.rows[1]["new_ip"])

    def test_privacy_and_reloading(self):
        fields = {
            "ip": "::ffff:10.0.0.1", "latitude": 1, "longitude": 2,
            "user_agent": "ignore", "token": "ignore", "city": "ignore",
            "source_invalid_auth_requests_1h": 1, "client": "Firefox",
        }
        row = self.log.append("invalid_auth_detected", fields, self.now)
        self.assertEqual(row["scope"], "local")
        self.assertEqual(row["ip"], "10.0.0.1")
        self.assertNotIn("ignore", repr(row))
        self.assertNotIn("latitude", row)
        self.assertIsNone(self.log.append("ip_ban_added", {"ip": "10.0.0.2"}, self.now))
        self.assertIsNone(self.log.append("ip_ban_removed", {"ip": "bad"}, self.now))
        other = Journal(7, lambda ip: False)
        self.assertFalse(other.restore(self.log.serialize(), self.now))
        self.assertEqual(list(other.rows), [row])
        blocked = Journal(7, lambda ip: ip == row["ip"])
        self.assertTrue(blocked.restore(self.log.serialize(), self.now))
        self.assertFalse(blocked.rows)

    def test_enrichment_after_capture(self):
        row = self.log.append("invalid_auth_detected", {"ip": "1.1.1.1"}, self.now)
        version, snapshot = self.log.version, self.log.serialize()
        self.log.enrich(row, {"city": "Test", "latitude": "44.25", "longitude": -74.351})
        self.assertNotEqual(version, self.log.version)
        self.assertNotIn("city", snapshot["rows"][0])
        self.assertEqual(row["longitude"], "-74.35")
        self.assertEqual(row["city"], "Test")

    def test_retention_and_corrupt_data(self):
        self.assertEqual(self.log.days, 30)
        self.log.restore({"rows": [None, {}, {"time": "bad"}, 7]}, self.now)
        self.assertFalse(self.log.rows)
        for n in range(MAX_EVENTS + 5):
            self.log.append("ip_ban_added", {"ip": "1.1.1.1"}, self.now - timedelta(seconds=n))
        self.assertTrue(self.log.truncated)
        self.assertEqual(len(self.log.rows), MAX_EVENTS)
        shorter = Journal(1, lambda _: False)
        self.assertTrue(shorter.restore(self.log.serialize(), self.now + timedelta(days=2)))
        self.assertFalse(shorter.rows)
        self.assertTrue(self.log.prune(self.now + timedelta(days=31)))
        self.assertFalse(self.log.rows)

    def test_coordinates(self):
        self.assertEqual(coordinates({"lat": 0, "lon": "0"}), {"latitude": "0.0", "longitude": "0.0"})
        for value in (None, True, "NaN", -91, 92, "inf", "north", []):
            self.assertFalse(coordinates({"latitude": value, "longitude": 23}))
        self.assertFalse(coordinates({"lat": 23, "lng": -181}))
        self.assertFalse(coordinates({"lat": 23}))
