"""Regression tests for the shared setup and options forms."""

from json import loads
from pathlib import Path
import sys
from types import ModuleType
from unittest import TestCase

COMPONENT = Path(__file__).resolve().parents[1] / "custom_components" / "ip_access"
package = ModuleType("_ip_access_settings")
package.__path__ = [str(COMPONENT)]
sys.modules[package.__name__] = package

from _ip_access_settings.settings import form_values, from_form


class SettingsTests(TestCase):
    def test_same_form_for_setup_and_editing(self):
        strings = loads((COMPONENT / "translations" / "en.json").read_text("utf-8"))
        step = strings["config"]["step"]["user"]
        # Only initial setup with existing Authenticated files offers an import.
        privacy = step["sections"]["privacy"]
        self.assertTrue(privacy["data"].pop("import_history"))
        self.assertTrue(privacy["data_description"].pop("import_history"))
        self.assertEqual(step, strings["options"]["step"]["init"])
        values = form_values({})
        self.assertEqual(set(step["data"]), {"enable_notification"})
        for key, section in step["sections"].items():
            self.assertEqual(set(section["data"]), set(values[key]))
        self.assertEqual(values["privacy"]["provider"], "off")
        defaults = from_form(values, {})
        self.assertFalse(defaults["enable_geolocation"])
        self.assertFalse(defaults["dashboard"])
        self.assertFalse(defaults["account_diagnostics"])
        self.assertFalse(defaults["event_lookups"])
        self.assertEqual(defaults["tracked_users"], [])
        self.assertEqual(defaults["tracked_clients"], [])

    def test_round_trip_drops_only_retired_switch(self):
        settings = {
            "enable_notification": False,
            "dashboard": True,
            "exclude": ["192.0.2.0/24", "2001:db8::/64"],
            "exclude_clients": ["example"],
            "enable_geolocation": True,
            "event_lookups": True,
            "provider": "extreme",
            "retention_days": 125,
            "tracked_users": ["alice"],
            "tracked_clients": ["client"],
            "account_diagnostics": True,
        }
        old = {**settings, "legacy_diagnostics": True}
        self.assertEqual(from_form(form_values(old), old), settings)

    def test_clearing_optional_fields_overrides_previous_values(self):
        old = {"exclude": ["192.0.2.1"], "tracked_users": ["alice"]}
        values = form_values(old)
        values["exclusions"] = {}
        values["individual"] = {}
        saved = from_form(values, old)
        self.assertEqual(saved["exclude"], [])
        self.assertEqual(saved["tracked_users"], [])

    def test_provider_off_stays_local_across_edits(self):
        old = {"enable_geolocation": True, "provider": "ipvigilante"}
        values = form_values(old)
        values["privacy"]["provider"] = "off"
        off = from_form(values, old)
        self.assertFalse(off["enable_geolocation"])
        self.assertEqual(form_values(off)["privacy"]["provider"], "off")
        values["privacy"]["provider"] = "ipapi"
        enabled = from_form(values, off)
        self.assertTrue(enabled["enable_geolocation"])
        self.assertEqual(enabled["provider"], "ipapi")

    def test_network_validation(self):
        values = form_values({})
        values["exclusions"]["exclude"] = " 192.0.2.3/24\n\n2001:db8::5 "
        values["exclusions"]["exclude_clients"] = " one \n\n two"
        saved = from_form(values, {})
        self.assertEqual(saved["exclude"], ["192.0.2.0/24", "2001:db8::5/128"])
        self.assertEqual(saved["exclude_clients"], ["one", "two"])
        values["exclusions"]["exclude"] = "invalid"
        with self.assertRaises(ValueError):
            from_form(values, {})
