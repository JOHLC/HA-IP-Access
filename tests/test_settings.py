"""Regression tests for independent option defaults and upgrades."""

import sys
from json import loads
from pathlib import Path
from types import ModuleType
from unittest import TestCase

COMPONENT = Path(__file__).resolve().parents[1] / "custom_components" / "ip_access"
package = ModuleType("_ip_access_settings")
package.__path__ = [str(COMPONENT)]
sys.modules[package.__name__] = package

from _ip_access_settings.settings import defaults, networks, split_settings


class SettingsTests(TestCase):
    def test_quick_setup(self):
        strings = loads((COMPONENT / "translations" / "en.json").read_text("utf-8"))
        self.assertEqual(
            set(strings["config"]["step"]["user"]["data"]),
            {"enable_notification", "dashboard", "import_history"},
        )
        steps = strings["options"]["step"]
        for page in steps["init"]["menu_options"]:
            self.assertIn(page, steps)
            self.assertIn(page, steps["init"]["menu_option_descriptions"])
        settings = defaults({})
        for key in (
            "enable_geolocation",
            "reverse_dns",
            "event_lookups",
            "record_events",
            "dashboard",
        ):
            self.assertFalse(settings[key])
        self.assertEqual(settings["log_days"], 30)

    def test_legacy_retention_and_dns(self):
        settings = {"retention_days": 7, "dashboard": True, "event_lookups": True}
        self.assertEqual(
            split_settings(settings),
            {
                "log_days": 7,
                "record_events": True,
                "reverse_dns": True,
            },
        )
        current = defaults(settings)
        current.update({"record_events": False, "log_days": 12, "reverse_dns": False})
        self.assertEqual(defaults(current), current)

    def test_network_validation(self):
        self.assertEqual(
            networks(["192.0.2.3/24", "192.0.2.0/24", " ", "2001:db8::5"]),
            ["192.0.2.0/24", "2001:db8::5/128"],
        )
        with self.assertRaises(ValueError):
            networks(["invalid"])

    def test_version_matches_release_notes(self):
        version = loads((COMPONENT / "manifest.json").read_text())["version"]
        self.assertRegex(version, r"^\d{4}\.(?:[1-9]|1[0-2])\.\d+$")
        notes = (COMPONENT.parents[1] / "CHANGELOG.md").read_text()
        self.assertEqual(
            next(line for line in notes.splitlines() if line.startswith("## ")), f"## {version}"
        )
