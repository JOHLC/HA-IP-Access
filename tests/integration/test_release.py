"""Exercise IP Access with an isolated Home Assistant instance and synthetic data."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.components.system_log.const import EVENT_SYSTEM_LOG
from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
from homeassistant.setup import async_setup_component
from homeassistant.util import dt
from pytest_homeassistant.common import MockConfigEntry

from custom_components.ip_access.activity import Activity

pytestmark = pytest.mark.asyncio
DOMAIN = "ip_access"


def ids(hass, entry):
    return {
        entry.unique_id: entry.entity_id
        for entry in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
    }


def form():
    return {
        "enable_notification": True,
        "exclusions": {},
        "individual": {},
        "privacy": {
            "provider": "off",
            "account_diagnostics": False,
            "retention_days": 90,
        },
    }


async def setup(hass):
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert flow["type"] == "form", flow
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], form())
    await hass.async_block_till_done()
    assert result["type"] == "create_entry", result
    entry = result["result"]
    assert entry.state == ConfigEntryState.LOADED
    return entry


async def test_clean_install(hass):
    entry = await setup(hass)
    names = ids(hass, entry)
    assert len(names) == 9
    assert (
        names["last_successful_authentication"]
        == "sensor.ip_access_last_successful_authentication"
    )
    assert not entry.options["enable_geolocation"]
    again = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}
    )
    assert again["type"] == "abort"
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert names == ids(hass, entry)
    assert await hass.config_entries.async_unload(entry.entry_id)


async def test_deselected_user_cleanup(hass, hass_admin_user):
    entry = await setup(hass)
    options = hass.config_entries.options
    flow = await options.async_init(entry.entry_id)
    values = form()
    values["exclusions"]["exclude"] = "wrong"
    result = await options.async_configure(flow["flow_id"], values)
    assert result["errors"] == {"base": "invalid_network"}
    values["exclusions"]["exclude"] = "192.0.2.3/24"
    values["individual"]["tracked_users"] = [hass_admin_user.id]
    values["privacy"]["account_diagnostics"] = True
    result = await options.async_configure(flow["flow_id"], values)
    assert result["type"] == "create_entry"
    await hass.async_block_till_done()
    assert entry.options["exclude"] == ["192.0.2.0/24"]
    assert entry.state == ConfigEntryState.LOADED
    assert len(ids(hass, entry)) == 10
    flow = await options.async_init(entry.entry_id)
    await options.async_configure(flow["flow_id"], form())
    await hass.async_block_till_done()
    assert not entry.options["tracked_users"]
    assert not entry.options["exclude"]
    assert len(ids(hass, entry)) == 9, (
        "Deselected sensor remains in the entity registry"
    )


@pytest.mark.parametrize("minor", [1, 2])
async def test_upgrade(hass, minor):
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=DOMAIN,
        title="IP Access",
        version=1,
        minor_version=minor,
        data={"exclude": ["192.0.2.0/24"]},
        options={"legacy_diagnostics": True, "enable_notification": False},
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state == ConfigEntryState.LOADED
    assert entry.minor_version == 3 and "legacy_diagnostics" not in entry.options
    assert (
        entry.data["exclude"] == ["192.0.2.0/24"]
        and not entry.options["enable_notification"]
    )
    assert len(ids(hass, entry)) == 9


async def test_events(hass):
    entry = await setup(hass)
    names = ids(hass, entry)
    assert hass.states.get(names["invalid_auth_detected"]).state == "unknown"
    hass.data["system_log"] = SimpleNamespace(fire_event=True)
    hass.bus.async_fire(
        EVENT_SYSTEM_LOG,
        {
            "name": "homeassistant.components.http.ban",
            "level": "WARNING",
            "message": [
                "Login attempt or request with invalid authentication from sample (192.0.2.10)."
            ],
        },
    )
    await hass.async_block_till_done()
    assert hass.states.get(names["invalid_auth_requests_24h"]).state == "1"
    assert (
        hass.states.get(names["invalid_auth_detected"]).attributes["event_type"]
        == "invalid_auth_detected"
    )
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(names["invalid_auth_requests_24h"]).state == "1"


async def observe(hass, entry):
    when = dt.utcnow()
    row = Activity("192.0.2.23", when, "Example", "example")
    with patch(
        "custom_components.ip_access.coordinator.async_read_activity",
        AsyncMock(return_value={"a": (row, "test-client")}),
    ):
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
    names = ids(hass, entry)
    assert hass.states.get(names["new_source_ip"]).state not in (
        "unknown",
        "unavailable",
    )
    assert hass.states.get(names["unique_source_ips_24h"]).state == "1"


async def test_remove_private_history(hass):
    entry = await setup(hass)
    await observe(hass, entry)
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    old = await Store(hass, 1, "ip_access").async_load()
    assert old is None
    assert await Store(hass, 1, "ip_access.observations").async_load() is None


async def test_exclude_previously_seen_address(hass):
    entry = await setup(hass)
    await observe(hass, entry)
    options = hass.config_entries.options
    flow = await options.async_init(entry.entry_id)
    values = form()
    values["exclusions"]["exclude"] = "192.0.2.23"
    await options.async_configure(flow["flow_id"], values)
    await hass.async_block_till_done()
    names = ids(hass, entry)
    assert entry.options["exclude"] == ["192.0.2.23/32"]
    assert "192.0.2.23" not in await Store(hass, 1, "ip_access").async_load()
    counts = hass.states.get(names["unique_source_ips_24h"]).attributes
    assert counts["known_source_ips"] == counts["unique_source_ips_7d"] == 0
    assert counts["new_source_ips_24h"] == 1
    assert hass.states.get(names["unique_source_ips_24h"]).state == "0"


async def test_default_logs(hass):
    assert await async_setup_component(hass, "system_log", {"system_log": {}})
    entry = await setup(hass)
    names = ids(hass, entry)
    assert hass.states.get(names["invalid_auth_requests_24h"]).state == "unknown"
    assert (
        hass.states.get(names["invalid_auth_requests_24h"]).attributes[
            "system_log_events_enabled"
        ]
        is False
    )


async def test_fresh_baseline_after_reinstall(hass):
    entry = await setup(hass)
    await observe(hass, entry)
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    entry = await setup(hass)
    names = ids(hass, entry)
    assert hass.states.get(names["unique_source_ips_24h"]).state == "0"


async def test_yaml(hass):
    from custom_components.ip_access.sensor import PLATFORM_SCHEMA

    validated = PLATFORM_SCHEMA({"platform": "ip_access", "exclude": ["192.0.2.34/24"]})
    assert validated["exclude"] == ["192.0.2.0/24"]


async def test_enabled_logs(hass):
    import logging

    assert await async_setup_component(
        hass, "system_log", {"system_log": {"fire_event": True}}
    )
    entry = await setup(hass)
    names = ids(hass, entry)
    assert hass.states.get(names["invalid_auth_requests_24h"]).state == "0"
    assert (
        hass.states.get(names["invalid_auth_requests_24h"]).attributes[
            "system_log_events_enabled"
        ]
        is True
    )
    logging.getLogger("homeassistant.components.http.ban").warning(
        "Login attempt or request with invalid authentication from sample (192.0.2.10)."
    )
    await hass.async_block_till_done()
    assert hass.states.get(names["invalid_auth_requests_24h"]).state == "1"


async def test_excluded_from_start(hass):
    flow = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    values = form()
    values["exclusions"]["exclude"] = "192.0.2.0/24"
    result = await hass.config_entries.flow.async_configure(flow["flow_id"], values)
    await hass.async_block_till_done()
    entry = result["result"]
    row = Activity("192.0.2.23", dt.utcnow(), "Example", "example")
    with patch(
        "custom_components.ip_access.coordinator.async_read_activity",
        AsyncMock(return_value={"a": (row, "test-client")}),
    ):
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
    names = ids(hass, entry)
    assert hass.states.get(names["new_source_ip"]).state == "unknown"
    assert hass.states.get(names["unique_source_ips_24h"]).state == "0"


async def test_geo_default(hass):
    entry = await setup(hass)
    row = Activity("8.8.8.8", dt.utcnow(), "Example", "example")
    with (
        patch(
            "custom_components.ip_access.enrichment.async_lookup",
            AsyncMock(return_value={}),
        ) as lookup,
        patch(
            "custom_components.ip_access.coordinator.async_read_activity",
            AsyncMock(return_value={"a": (row, "example")}),
        ),
    ):
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
        lookup.assert_not_called()


async def test_event_restore(hass):
    entry = await setup(hass)
    await observe(hass, entry)
    names = ids(hass, entry)
    first = hass.states.get(names["new_source_ip"]).state
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(names["new_source_ip"]).state == first
    assert hass.states.get(names["new_source_ip"]).attributes["ip"] == "192.0.2.23"


async def test_bans(hass):
    entry = await setup(hass)
    names = ids(hass, entry)
    from ipaddress import ip_address

    ip = ip_address("192.0.2.48")
    # Substitute an in-memory snapshot. Never change actual ban settings.
    with patch("custom_components.ip_access.coordinator.read_http") as http:
        from custom_components.ip_access.diagnostics import HTTPDiagnostics

        http.return_value = HTTPDiagnostics(True, 5, {}, 0)
        await entry.runtime_data.async_refresh()
        http.return_value = HTTPDiagnostics(True, 5, {str(ip): dt.utcnow()}, 0)
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
        assert hass.states.get(names["blocked_ip_count"]).state == "1"
        assert (
            hass.states.get(names["ip_ban_changed"]).attributes["event_type"]
            == "ip_ban_added"
        )
        http.return_value = HTTPDiagnostics(True, 5, {}, 0)
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
        assert hass.states.get(names["blocked_ip_count"]).state == "0"
        assert (
            hass.states.get(names["ip_ban_changed"]).attributes["event_type"]
            == "ip_ban_removed"
        )


async def test_client_deselection_and_account_outage(hass, hass_admin_user):
    """Keep a selected account ID during an outage and remove only the cleared client."""
    uid = hass_admin_user.id
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=DOMAIN,
        title="IP Access",
        version=1,
        minor_version=3,
        options={"tracked_users": [uid], "tracked_clients": ["sample-client"]},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    original = ids(hass, entry)
    assert len(original) == 11
    with patch.object(type(hass.auth), "async_get_users", AsyncMock(return_value=[])):
        options = hass.config_entries.options
        flow = await options.async_init(entry.entry_id)
        data = form()
        data["individual"]["tracked_users"] = [uid]
        result = await options.async_configure(flow["flow_id"], data)
        assert result["type"] == "create_entry"
        await hass.async_block_till_done()
        assert ids(hass, entry) == {
            key: value
            for key, value in original.items()
            if not key.startswith("last_access_client_")
        }
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert ids(hass, entry)[f"last_access_{uid}"] == original[f"last_access_{uid}"]


async def test_authenticated_import_is_explicit(hass):
    """An old Authenticated file is never erased or silently reimported."""
    legacy = Store(hass, 1, "authenticated")
    data = {"192.0.2.88": {"last": dt.utcnow().isoformat()}}
    await legacy.async_save(data)
    with patch(
        "custom_components.ip_access.config_flow._has_history", return_value=True
    ):
        for opt_in in [True, False]:
            flow = await hass.config_entries.flow.async_init(
                DOMAIN, context={"source": "user"}
            )
            values = form()
            if opt_in:
                values["privacy"]["import_history"] = True
            result = await hass.config_entries.flow.async_configure(
                flow["flow_id"], values
            )
            await hass.async_block_till_done()
            entry = result["result"]
            assert hass.states.get(
                ids(hass, entry)["unique_source_ips_24h"]
            ).state == str(int(opt_in))
            await hass.config_entries.async_remove(entry.entry_id)
            await hass.async_block_till_done()
            assert await legacy.async_load() == data


async def test_disabled_entry_removal(hass):
    """Removal also works if the entry is not currently loaded."""
    entry = await setup(hass)
    await observe(hass, entry)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert await Store(hass, 1, "ip_access").async_load()
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    for key in ("ip_access", "ip_access.observations"):
        assert await Store(hass, 1, key).async_load() is None


async def test_dashboard_history(hass):
    """Exercise the live capture path, privacy boundary, flush and options reload."""
    from unittest.mock import MagicMock
    from homeassistant.exceptions import Unauthorized
    from custom_components.ip_access.panel import websocket_activity

    entry = await setup(hass)
    assert entry.runtime_data.journal is None
    hass.config_entries.async_update_entry(entry, options={**entry.options, "dashboard": True})
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    c = entry.runtime_data
    assert not c.journal.rows
    c._publish("new_session_created", ip="1.1.1.1", username="Test", new_ip=True,
               created_at=dt.utcnow().isoformat())
    c._publish_new_ip(Activity("1.1.1.1", dt.utcnow(), "Test"), new_session=True)
    c._publish("invalid_auth_detected", ip="192.0.2.1", observed_at=dt.utcnow().isoformat())
    await hass.async_block_till_done()
    assert len(c.journal.rows) == 2
    conn = MagicMock()
    conn.user.is_admin = True
    websocket_activity(hass, conn, {"id": 1})
    result = conn.send_result.call_args.args[1]
    assert len(result["rows"]) == 2
    websocket_activity(hass, conn, {"id": 2, "version": result["version"]})
    assert "rows" not in conn.send_result.call_args.args[1]
    conn.user.is_admin = False
    with pytest.raises(Unauthorized):
        websocket_activity(hass, conn, {"id": 3})
    assert conn.send_result.call_count == 2
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert len(entry.runtime_data.journal.rows) == 2
    hass.config_entries.async_update_entry(entry, options={**entry.options, "dashboard": False})
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert await Store(hass, 1, "ip_access.journal").async_load() is None
    conn.user.is_admin = True
    websocket_activity(hass, conn, {"id": 4})
    assert conn.send_error.call_args.args[1] == "not_found"


async def test_panel_registration_and_coordinates(hass):
    """Use the real panel registry with a synthetic lookup and a mocked HTTP mount."""
    from homeassistant.components import frontend
    from custom_components.ip_access.const import EVENT_DIAGNOSTIC

    entry = await setup(hass)
    assert not frontend.async_panel_exists(hass, "ip-access")
    hass.config.components.add("frontend")
    options = {**entry.options, "dashboard": True, "enable_geolocation": True, "event_lookups": True}
    hass.config_entries.async_update_entry(entry, options=options)
    with patch.object(type(hass.http), "async_register_static_paths", AsyncMock()) as mount:
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert frontend.async_panel_exists(hass, "ip-access")
        events = []
        unsub = hass.bus.async_listen(EVENT_DIAGNOSTIC, events.append)
        c = entry.runtime_data
        result = {"latitude": "47.3", "longitude": "-122.0", "city": "Example"}
        with patch("custom_components.ip_access.enrichment.async_lookup", AsyncMock(return_value=result)):
            c._publish("invalid_auth_detected", ip="1.1.1.1", hostname="example.test",
                       observed_at=dt.utcnow().isoformat())
            await hass.async_block_till_done()
        unsub()
        assert events[-1].data["city"] == "Example"
        assert "latitude" not in events[-1].data
        assert c.journal.rows[-1]["latitude"] == "47.3"
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert frontend.async_panel_exists(hass, "ip-access")
        assert entry.runtime_data.journal.rows[-1]["longitude"] == "-122.0"
        mount.assert_awaited_once()
        await hass.config_entries.async_remove(entry.entry_id)
        await hass.async_block_till_done()
        assert not frontend.async_panel_exists(hass, "ip-access")
        assert await Store(hass, 1, "ip_access.journal").async_load() is None
