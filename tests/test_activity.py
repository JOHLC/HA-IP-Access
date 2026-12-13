"""Regression tests for the activity adapter and known-IP history."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock

from activity import Activity, ActivityHistory, async_read_activity, latest_activity_by_key, load_history

NOW = datetime(2026, 12, 12, 16, tzinfo=UTC)
IP = "192.0.2.10"


class ActivityHistoryTests(TestCase):
    def test_shared_ip_uses_current_user_and_full_timestamp(self):
        history = ActivityHistory({}, 90)
        alice = Activity(IP, NOW, "Alice")
        bob = Activity(IP, NOW + timedelta(microseconds=1), "Bob")
        history.update({"a": alice}, NOW)
        snapshot, alerts = history.update({"a": alice, "b": bob}, bob.used_at)
        self.assertEqual(snapshot.latest, bob)
        self.assertEqual(snapshot.previous, NOW)
        self.assertEqual(alerts, [])

    def test_migration_keeps_inactive_addresses_known_after_restart(self):
        known = load_history(
            {IP: {"last_used_at": "2026-12-11T11:00:00-05:00", "username": "Old user"}}
        )
        history = ActivityHistory(known, 90)
        history.update({}, NOW)
        current = Activity(IP, NOW, "Current user")
        snapshot, alerts = history.update({"session": current}, NOW)
        self.assertEqual(snapshot.latest, current)
        self.assertEqual(snapshot.previous, NOW - timedelta(days=1))
        self.assertEqual(alerts, [])

    def test_first_poll_is_quiet_and_new_address_triggers_once(self):
        history = ActivityHistory({}, 90)
        startup = Activity(IP, NOW, "Alice")
        self.assertEqual(history.update({"a": startup}, NOW)[1], [])
        new = Activity("198.51.100.10", NOW + timedelta(seconds=1), "Alice")
        snapshot, alerts = history.update({"a": new}, new.used_at)
        self.assertTrue(snapshot.new_ip)
        self.assertEqual(alerts, [new])
        snapshot, alerts = history.update({"a": new}, new.used_at)
        self.assertFalse(snapshot.new_ip)
        self.assertEqual(alerts, [])

    def test_legacy_timestamp_does_not_override_active_observation(self):
        known = load_history({IP: {"last_used_at": NOW.isoformat()}})
        history = ActivityHistory(known, 90)
        current = Activity(IP, NOW - timedelta(seconds=1), "Current user")
        snapshot, _ = history.update({"session": current}, NOW)
        self.assertEqual(snapshot.latest, current)
        self.assertIsNone(snapshot.previous)

    def test_expired_address_can_alert_on_new_activity(self):
        old = NOW - timedelta(days=91)
        history = ActivityHistory(load_history({IP: {"last": old}}), 90)
        history.update({"a": Activity(IP, old, "Alice")}, NOW)
        self.assertNotIn(IP, history.known)
        current = Activity(IP, NOW, "Alice")
        self.assertEqual(history.update({"a": current}, NOW)[1], [current])

    def test_legacy_addresses_are_normalized_and_malformed_rows_skipped(self):
        history = load_history(
            {
                "bad IP": {"last": NOW},
                "192.0.2.1": {"last": "bad timestamp"},
                "::ffff:192.0.2.10": {"last_authenticated": NOW, "previous_authenticated_time": "bad"},
            }
        )
        self.assertEqual(set(history), {IP})
        self.assertEqual(history[IP].last, NOW)
        self.assertIsNone(history[IP].previous)


class ActivityAdapterTests(IsolatedAsyncioTestCase):
    async def test_extracts_only_observation_and_client_metadata(self):
        token = SimpleNamespace(
            id="one", last_used_at=NOW, last_used_ip="::ffff:192.0.2.10",
            client_id="example", token="credential", jwt_key="signing-secret",
        )
        invalid = SimpleNamespace(id="two", last_used_at=NOW, last_used_ip="invalid")
        user = SimpleNamespace(id="alice", name="Alice", refresh_tokens={"one": token, "two": invalid})
        hass = SimpleNamespace(auth=SimpleNamespace(async_get_users=AsyncMock(return_value=[user])))
        self.assertEqual(
            await async_read_activity(hass),
            {"one": (Activity(IP, NOW, "Alice", "alice"), "example")},
        )


class PerUserActivityTests(TestCase):
    def test_only_selected_users_get_their_latest_timestamp(self):
        latest_a = NOW + timedelta(seconds=1)
        latest_b = NOW + timedelta(seconds=2)
        rows = [
            Activity(IP, latest_a, "Same display name", "a"),
            Activity(IP, NOW, "Same display name", "a"),
            Activity(IP, latest_b, "Same display name", "b"),
            Activity(IP, NOW + timedelta(seconds=3), "Third user", "c"),
            Activity(IP, NOW, "No account recorded"),
        ]
        selected = {"a", "b", "missing"}
        result = latest_activity_by_key(
            (row.user_id, row) for row in rows if row.user_id in selected
        )
        self.assertEqual(result, {"a": rows[0], "b": rows[2]})
        self.assertEqual(
            latest_activity_by_key((("client-one", rows[1]), ("client-one", rows[0]), (None, rows[2]))),
            {"client-one": rows[0]},
        )
