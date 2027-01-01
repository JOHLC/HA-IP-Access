"""Run the blueprint with real IP Access entities and a simulated phone."""

import asyncio
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from homeassistant.components.automation.config import AUTOMATION_BLUEPRINT_SCHEMA
from homeassistant.components.blueprint import Blueprint, BlueprintInputs
from homeassistant.components.system_log.const import EVENT_SYSTEM_LOG
from homeassistant.helpers import device_registry as dr
from homeassistant.setup import async_setup_component
from homeassistant.util import dt
from homeassistant.util.yaml.loader import load_yaml
from pytest_homeassistant.common import MockConfigEntry, async_mock_service

from custom_components.ip_access.activity import Activity
from custom_components.ip_access.const import DOMAIN, EVENT_DIAGNOSTIC, EVENT_NEW_IP

FILE = Path(__file__).resolve().parents[2] / "blueprints/automation/ip_access_notifications.yaml"
PHONE = "a" * 32
IP = "192.0.2.17"


async def setup_alerts(hass, integration=None, **options):
    entry = MockConfigEntry(
        domain=DOMAIN,
        options=integration or {},
        unique_id=DOMAIN,
        title="IP Access",
        version=1,
        minor_version=3,
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    data = await hass.async_add_executor_job(load_yaml, str(FILE))
    bp = Blueprint(data, schema=AUTOMATION_BLUEPRINT_SCHEMA, expected_domain="automation")
    inputs = BlueprintInputs(
        bp,
        {
            "alias": "IP Access test",
            "id": "test_alerts",
            "use_blueprint": {
                "path": FILE.name,
                "input": {
                    "ip_access_device": device.id,
                    "phone": PHONE,
                    **options,
                },
            },
        },
    )
    inputs.validate()
    config = inputs.async_substitute()
    # Exercise the native trigger, queue and all templates. Only replace the final
    # Companion app transport, so tests cannot deliver to a real device.
    action = config["actions"][-1]
    assert action["domain"] == "mobile_app" and action["type"] == "notify"
    assert action["device_id"] == PHONE
    config["actions"][-1] = {
        "action": "test.push",
        "data": {key: action[key] for key in ("title", "message", "data")},
    }
    calls = async_mock_service(hass, "test", "push")
    assert await async_setup_component(hass, "automation", {"automation": [config]})
    await hass.async_block_till_done()
    assert hass.states.is_state("automation.ip_access_test", "on")
    assert not calls
    return calls, device.id, entry


@pytest.mark.asyncio
async def test_phone_notifications(hass):
    calls, device, entry = await setup_alerts(hass, details="account")
    hass.bus.async_fire(EVENT_NEW_IP, {"ip": IP, "username": "Sample person"})
    await hass.async_block_till_done()
    assert len(calls) == 1
    assert "Sample person" in calls[0].data["message"]
    for kind in ("invalid_auth_detected", "ip_ban_added", "ip_ban_removed"):
        hass.bus.async_fire(EVENT_DIAGNOSTIC, {"kind": kind, "ip": IP})
        await hass.async_block_till_done()
    assert len(calls) == 4
    for call in calls:
        assert IP in call.data["message"]
        assert (
            call.data["data"]["clickAction"]
            == call.data["data"]["url"]
            == f"/config/devices/device/{device}"
        )
    assert "rejected" in calls[1].data["message"]
    assert calls[1].data["data"]["alert_once"] is True
    assert "blocked" in calls[2].data["message"]
    assert "removed" in calls[3].data["message"]
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert len(calls) == 4
    await hass.services.async_call(
        "automation",
        "trigger",
        {"entity_id": "automation.ip_access_test"},
        blocking=True,
    )
    await hass.async_block_till_done()
    assert len(calls) == 5
    assert "Test notification" in calls[-1].data["title"]
    assert IP not in calls[-1].data["message"]


@pytest.mark.asyncio
@pytest.mark.parametrize("options", [{}, {"details": "ip"}])
async def test_selected_events_and_privacy(hass, options):
    calls, _, _ = await setup_alerts(hass, events=["new_source_ip"], **options)
    hass.bus.async_fire(EVENT_DIAGNOSTIC, {"kind": "invalid_auth_detected", "ip": IP})
    hass.bus.async_fire(EVENT_NEW_IP, {"ip": IP, "username": "Sample person"})
    await hass.async_block_till_done()
    assert len(calls) == 1
    assert "Sample person" not in str(calls[0].data)
    assert (IP in str(calls[0].data)) == bool(options)


@pytest.mark.asyncio
@pytest.mark.parametrize("details", ["private", "ip", "account", "full"])
async def test_invalid_request_context(hass, details):
    """Run Core warning -> IP Access event -> blueprint without sending a real push."""
    hass.data["system_log"] = SimpleNamespace(fire_event=True)
    calls, _, _ = await setup_alerts(hass, details=details)
    warning = (
        f"Login attempt or request with invalid authentication from OFFICE-PC.example ({IP}). "
        "Requested URL: '/auth/login_flow/secret-flow-id?token=private-query'. "
        "(Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/158.0.0.0 "
        "Safari/537.36 Edg/158.0.0.0 untrusted-agent-text)"
    )
    hass.bus.async_fire(
        EVENT_SYSTEM_LOG,
        {
            "name": "homeassistant.components.http.ban",
            "level": "WARNING",
            "message": [warning],
        },
    )
    await hass.async_block_till_done()
    assert len(calls) == 1
    payload = calls[0].data
    event = hass.states.get("event.ip_access_invalid_auth_detected")
    assert event.attributes["hostname"] == "OFFICE-PC.example"
    assert event.attributes["client"] == "Edge 158"
    assert event.attributes["operating_system"] == "Windows"
    assert event.attributes["request_path"] == "/auth/login_flow/…"
    for secret in (
        "secret-flow-id",
        "private-query",
        "untrusted-agent-text",
        "Mozilla/5.0",
    ):
        assert secret not in str(event.attributes)
        assert secret not in str(payload)
    assert payload["data"]["actions"][0]["uri"] == "/config/logs"
    assert "expired" not in payload["message"]
    assert (IP in payload["message"]) == (details != "private")
    if details == "full":
        assert payload["title"] == "IP Access · Sign-in request rejected"
        assert payload["message"].splitlines() == [
            f"🔹 {IP} (OFFICE-PC.example)",
            "💻 Edge 158 on Windows",
            "🔗 /auth/login_flow/…",
            "⚠️ 1 attempt in the last hour",
        ]
    else:
        for detail in ("OFFICE-PC", "Edge", "Windows", "login_flow", "All sources"):
            assert detail not in str(payload)


LOOKUPS = {"event_lookups": True, "enable_geolocation": True, "provider": "ipapi"}
MODULE = "custom_components.ip_access.enrichment"
GEO = {
    "city": "Toronto",
    "region": "Ontario",
    "country": "Canada",
    "network_organization": "Example ISP",
    "asn": "AS12345",
}


def warning(hass, ip, hostname=None):
    hass.bus.async_fire(
        EVENT_SYSTEM_LOG,
        {
            "name": "homeassistant.components.http.ban",
            "level": "WARNING",
            "message": (
                f"Login attempt or request with invalid authentication from {hostname or ip} ({ip}). "
                "Requested URL: '/auth/login_flow/secret'. "
                "(Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/158.0.0.0 Edg/158.0.0.0)"
            ),
        },
    )


async def test_full_event_context(hass):
    hass.data["system_log"] = SimpleNamespace(fire_event=True)
    calls, _, entry = await setup_alerts(hass, LOOKUPS, details="full")
    public = "1.1.1.1"
    with (
        patch(MODULE + ".async_lookup", return_value=GEO) as provider,
        patch(MODULE + ".socket.gethostbyaddr", return_value=("isp.example.", [], [])) as dns,
    ):
        warning(hass, public)
        warning(hass, public)
        await hass.async_block_till_done()
        assert len(calls) == 2
        warning(hass, "10.0.0.1", "OFFICE-PC.example")
        await hass.async_block_till_done()
        assert (
            calls[-1].data["message"].splitlines()[0]
            == "🏠 Local network · OFFICE-PC.example (10.0.0.1)"
        )
        assert "Toronto" not in str(calls[-1].data)
        assert calls[-1].data["data"]["tag"] != calls[0].data["data"]["tag"]
        warning(hass, public)
        await hass.async_block_till_done()
        assert calls[-1].data["data"]["tag"] == calls[0].data["data"]["tag"]
        assert calls[-1].data["message"].splitlines() == [
            "🌐 1.1.1.1 (isp.example)",
            "📍 Toronto, Ontario, Canada",
            "🏢 Example ISP · AS12345",
            "💻 Edge 158 on Windows",
            "🔗 /auth/login_flow/…",
            "⚠️ 3 attempts in the last hour",
        ]
        assert (
            hass.states.get("event.ip_access_invalid_auth_detected").attributes[
                "invalid_auth_requests_1h"
            ]
            == 4
        )

        coordinator = entry.runtime_data
        coordinator._publish_new_ip(Activity(public, dt.utcnow(), "Test account", "example"))
        await hass.async_block_till_done()
        assert "👤 Test account" in calls[-1].data["message"]
        assert "Toronto" in calls[-1].data["message"]
        diagnostics = []
        hass.bus.async_listen(EVENT_DIAGNOSTIC, diagnostics.append)
        for kind in ("ip_ban_added", "ip_ban_removed", "source_ip_changed"):
            coordinator._publish(kind, ip=public)
            await hass.async_block_till_done()
            assert diagnostics[-1].data["kind"] == kind
            assert diagnostics[-1].data["network_organization"] == "Example ISP"
            if kind != "source_ip_changed":
                assert "Example ISP" in calls[-1].data["message"]
        assert len(calls) == 7
        provider.assert_awaited_once()
        dns.assert_called_once_with(public)


async def test_lookup_privacy(hass):
    calls, _, entry = await setup_alerts(
        hass, {**LOOKUPS, "exclude": ["8.8.8.0/24"]}, details="full"
    )
    with (
        patch(MODULE + ".async_lookup") as provider,
        patch(MODULE + ".socket.gethostbyaddr", return_value=("printer.local", [], [])) as dns,
    ):
        warning(hass, "::ffff:10.0.0.2")
        await hass.async_block_till_done()
        assert "Local network · printer.local (10.0.0.2)" in calls[-1].data["message"]
        warning(hass, "8.8.8.8")
        entry.runtime_data._publish("ip_ban_added", ip="::ffff:8.8.8.8")
        await hass.async_block_till_done()
        assert len(calls) == 2
        assert "printer" not in calls[-1].data["message"]
        provider.assert_not_called()
        dns.assert_called_once_with("10.0.0.2")


@pytest.mark.parametrize("options", [{"enable_geolocation": True}, {"event_lookups": True}])
async def test_separate_lookup_options(hass, options):
    calls, _, _ = await setup_alerts(hass, options, details="full")
    with (
        patch(MODULE + ".async_lookup") as provider,
        patch(MODULE + ".socket.gethostbyaddr", side_effect=OSError) as dns,
    ):
        warning(hass, "1.1.1.1")
        await hass.async_block_till_done()
        provider.assert_not_called()
        assert dns.call_count == int(options.get("event_lookups", False))
        assert calls[0].data["message"].startswith("🌐 1.1.1.1\n")


async def test_slow_provider_keeps_dns(hass):
    calls, _, _ = await setup_alerts(hass, LOOKUPS, details="full")

    async def slow(*args):
        await asyncio.sleep(10)

    with (
        patch(MODULE + ".TIMEOUT", 0.1),
        patch(MODULE + ".async_lookup", side_effect=slow),
        patch(MODULE + ".socket.gethostbyaddr", return_value=("host.example", [], [])),
    ):
        warning(hass, "1.1.1.1")
        await hass.async_block_till_done()
        assert len(calls) == 1
        assert "host.example" in calls[0].data["message"]
        assert "1 attempt" in calls[0].data["message"]


async def test_slow_dns_and_rate_limit_keep_alerts(hass):
    calls, _, _ = await setup_alerts(hass, LOOKUPS, details="full")

    async def slow_dns(*args):
        await asyncio.sleep(10)

    with (
        patch(MODULE + ".TIMEOUT", 0.05),
        patch(MODULE + ".MAX_LOOKUPS_PER_MINUTE", 1),
        patch(MODULE + ".async_lookup", return_value=GEO) as provider,
        patch(MODULE + ".AddressEnricher._reverse", side_effect=slow_dns),
    ):
        warning(hass, "1.1.1.1")
        await hass.async_block_till_done()
        assert "Toronto" in calls[-1].data["message"]
        warning(hass, "8.8.8.8")
        await hass.async_block_till_done()
        assert len(calls) == 2
        assert "8.8.8.8" in calls[-1].data["message"]
        assert "Toronto" not in calls[-1].data["message"]
        provider.assert_awaited_once()


async def test_full_preview(hass):
    calls, _, _ = await setup_alerts(hass, details="full")
    await hass.services.async_call(
        "automation",
        "trigger",
        {"entity_id": "automation.ip_access_test"},
        blocking=True,
    )
    await hass.async_block_till_done()
    assert calls[0].data["title"] == "IP Access · Test notification"
    assert "Example only" in calls[0].data["message"]
    assert "Previously recognized IP" in calls[0].data["message"]


def observed_session(key, ip, *, kind="normal", client="test-app"):
    now = dt.utcnow()
    return SimpleNamespace(
        id=key,
        token_type=kind,
        client_id=client,
        expire_at=None,
        created_at=now,
        last_used_at=now,
        last_used_ip=ip,
    )


async def poll_sessions(hass, entry, *tokens):
    user = SimpleNamespace(
        id="private-id",
        name="Test account",
        is_active=True,
        system_generated=False,
        refresh_tokens={t.id: t for t in tokens},
    )
    with patch.object(hass.auth, "async_get_users", return_value=[user]):
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()


async def test_successful_sign_in_and_refresh(hass):
    calls, _, entry = await setup_alerts(hass, LOOKUPS, details="full")
    first = observed_session("private-key", "1.1.1.1")
    with (
        patch(MODULE + ".async_lookup", return_value=GEO) as provider,
        patch(MODULE + ".socket.gethostbyaddr", return_value=("host.example", [], [])),
    ):
        await poll_sessions(hass, entry, first)
        assert len(calls) == 1
        payload = calls[0].data
        assert payload["title"] == "IP Access · Successful sign-in"
        assert payload["message"].splitlines() == [
            "👤 Test account",
            "🌐 1.1.1.1 (host.example)",
            "📍 Toronto, Ontario, Canada",
            "🏢 Example ISP · AS12345",
            "🕐 " + dt.as_local(first.created_at).strftime("%I:%M %p"),
            "🆕 New source IP",
        ]
        event = hass.states.get("event.ip_access_new_session_created")
        assert event.attributes["new_ip"] is True
        assert event.attributes["created_at"] == first.created_at.isoformat()
        assert hass.states.get("event.ip_access_new_source_ip").attributes["new_session"]
        for private in ("private-key", "private-id", "test-app"):
            assert private not in str(payload) + str(event.attributes)
        first.last_used_at = dt.utcnow()
        await poll_sessions(hass, entry, first)
        assert len(calls) == 1
        second = observed_session("second", first.last_used_ip)
        await poll_sessions(hass, entry, first, second)
        assert len(calls) == 2
        assert "✅ Previously recognized IP" in calls[-1].data["message"]
        assert calls[-1].data["title"] == "IP Access · Successful sign-in"
        assert calls[0].data["data"]["tag"] != calls[-1].data["data"]["tag"]
        provider.assert_awaited_once()
        await poll_sessions(hass, entry, second)
        assert len(calls) == 2


@pytest.mark.parametrize("level", ["private", "ip", "account", "full"])
async def test_local_session_privacy(hass, level):
    calls, _, entry = await setup_alerts(
        hass, LOOKUPS, details=level, events=["new_session_created"]
    )
    with (
        patch(MODULE + ".async_lookup") as provider,
        patch(MODULE + ".socket.gethostbyaddr", return_value=("OFFICE-PC", [], [])),
    ):
        await poll_sessions(hass, entry, observed_session("one", "10.0.0.8"))
        provider.assert_not_called()
    assert len(calls) == 1
    payload = str(calls[0].data)
    assert ("Test account" in payload) == (level in ("account", "full"))
    assert ("10.0.0.8" in payload) == (level != "private")
    assert ("OFFICE-PC" in payload) == (level == "full")
    assert ("Local network" in payload) == (level == "full")
    assert ("🕐" in payload) == (level == "full")


async def test_source_only_subscription(hass):
    calls, _, entry = await setup_alerts(hass, details="full", events=["new_source_ip"])
    await poll_sessions(hass, entry, observed_session("one", IP))
    assert len(calls) == 1
    assert calls[0].data["title"] == "IP Access · New source IP"


async def test_session_exclusions_and_baseline(hass):
    calls, _, entry = await setup_alerts(
        hass,
        {"exclude": ["10.0.0.0/8"], "exclude_clients": ["excluded"]},
        events=["new_session_created"],
        details="full",
    )
    old = observed_session("old", IP)
    old.created_at -= timedelta(days=1)
    await poll_sessions(
        hass,
        entry,
        old,
        observed_session("private", "10.0.0.5"),
        observed_session("client", IP, client="excluded"),
        observed_session("api", IP, kind="long_lived_access_token"),
        observed_session("unused", None),
    )
    assert not calls
    old.last_used_ip = "192.0.2.22"
    old.last_used_at = dt.utcnow()
    await poll_sessions(hass, entry, old)
    assert not calls
    assert hass.states.get("event.ip_access_new_session_created").state == "unknown"


async def test_two_sessions_during_one_poll(hass):
    calls, _, entry = await setup_alerts(hass, details="full")
    await poll_sessions(hass, entry, observed_session("a", IP), observed_session("b", IP))
    assert len(calls) == 2
    assert all(call.data["title"] == "IP Access · Successful sign-in" for call in calls)
    assert len({call.data["data"]["tag"] for call in calls}) == 2


async def test_existing_session_does_not_alert_after_reload(hass):
    calls, _, entry = await setup_alerts(hass, details="full")
    token = observed_session("before-reload", IP)
    user = SimpleNamespace(
        id="existing",
        name="Sample",
        is_active=True,
        system_generated=False,
        refresh_tokens={token.id: token},
    )
    with patch.object(hass.auth, "async_get_users", return_value=[user]):
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert not calls
        token.last_used_at = dt.utcnow()
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
        assert not calls
    assert hass.states.get("event.ip_access_new_session_created").state == "unknown"


async def test_new_ip_alert_survives_missing_session_entity(hass):
    calls, _, _ = await setup_alerts(hass, details="full")
    hass.states.async_remove("event.ip_access_new_session_created")
    hass.bus.async_fire(EVENT_NEW_IP, {"ip": IP, "new_session": True})
    await hass.async_block_till_done()
    assert len(calls) == 1
    assert calls[0].data["title"] == "IP Access · New source IP"


@pytest.mark.parametrize("fingerprint", [False, True])
async def test_quiet_existing_oauth_client_only(hass, fingerprint):
    client = "https://oauth.example.org/project"
    calls, _, entry = await setup_alerts(
        hass,
        LOOKUPS,
        details="full",
        quiet_clients=("sha256:" + sha256(client.encode()).hexdigest() if fingerprint else client)
        + " | AS12345",
    )
    first = observed_session("first", "1.1.1.1", client=client)
    with (
        patch(MODULE + ".async_lookup", return_value=GEO),
        patch(MODULE + ".socket.gethostbyaddr", return_value=("host.example", [], [])),
    ):
        await poll_sessions(hass, entry, first)
        assert len(calls) == 1
        assert calls[-1].data["title"] == "IP Access · Successful sign-in"
        assert "oauth.example.org" in calls[-1].data["message"]
        assert client not in calls[-1].data["message"]

        first.last_used_ip = "8.8.8.8"
        first.last_used_at = dt.utcnow()
        await poll_sessions(hass, entry, first)
        assert len(calls) == 1
        event = hass.states.get("event.ip_access_new_source_ip")
        assert event.attributes["ip"] == first.last_used_ip
        assert event.attributes["existing_session"] is True
        assert event.attributes["client_id_hash"] == sha256(client.encode()).hexdigest()
        assert event.attributes["asn"] == "AS12345"
        assert client not in str(event.attributes)

        new = observed_session("second", "9.9.9.9", client=client)
        await poll_sessions(hass, entry, first, new)
        assert len(calls) == 2
        assert calls[-1].data["title"] == "IP Access · Successful sign-in"

    # No attribution, invalid auth, and a similar but different client must still alert.
    hass.bus.async_fire(EVENT_NEW_IP, {"ip": "192.0.2.20", "new_session": False})
    hass.bus.async_fire(EVENT_DIAGNOSTIC, {"kind": "invalid_auth_detected", "ip": IP})
    hass.bus.async_fire(
        EVENT_NEW_IP,
        {
            "ip": "192.0.2.21",
            "new_session": False,
            "existing_session": True,
            "client_id_hash": sha256((client + "2").encode()).hexdigest(),
            "asn": "AS12345",
        },
    )
    hass.bus.async_fire(
        EVENT_NEW_IP,
        {
            "ip": "192.0.2.24",
            "new_session": False,
            "existing_session": True,
            "client_id_hash": sha256(client.encode()).hexdigest(),
            "asn": "AS999",
        },
    )
    hass.bus.async_fire(
        EVENT_NEW_IP,
        {
            "ip": "192.0.2.25",
            "new_session": False,
            "existing_session": True,
            "client_id_hash": sha256(client.encode()).hexdigest(),
        },
    )
    await hass.async_block_till_done()
    assert len(calls) == 7


async def test_quiet_client_does_not_hide_shared_source(hass):
    client = "https://oauth.example.org/project"
    calls, _, entry = await setup_alerts(
        hass, quiet_clients=client + " | AS12345", events=["new_source_ip"]
    )
    a = observed_session("a", IP, client=client)
    b = observed_session("b", IP, client="other")
    await poll_sessions(hass, entry, a, b)
    assert len(calls) == 1
    a.last_used_ip = b.last_used_ip = "192.0.2.23"
    a.last_used_at = b.last_used_at = dt.utcnow()
    await poll_sessions(hass, entry, a, b)
    assert len(calls) == 2
    event = hass.states.get("event.ip_access_new_source_ip")
    assert "client_id_hash" not in event.attributes


@pytest.mark.parametrize("reload_entry", [False, True])
async def test_lookup_during_reload_delivers_once(hass, reload_entry):
    """Logging, the event entity and a phone automation must agree during a reload."""
    calls, _, entry = await setup_alerts(hass, {**LOOKUPS, "dashboard": True}, details="full")
    started, release = asyncio.Event(), asyncio.Event()
    received = []
    unsubscribe = hass.bus.async_listen(EVENT_DIAGNOSTIC, received.append)

    async def slow_lookup(*args):
        started.set()
        await release.wait()
        return GEO

    with patch(MODULE + ".async_lookup", side_effect=slow_lookup):
        warning(hass, "1.1.1.1", "example.test")
        await asyncio.wait_for(started.wait(), 1)
        if reload_entry:
            assert await hass.config_entries.async_reload(entry.entry_id)
        release.set()
        await hass.async_block_till_done()
    unsubscribe()
    assert len(entry.runtime_data.journal.rows) == 1
    assert len([e for e in received if e.data["kind"] == "invalid_auth_detected"]) == 1
    assert len(calls) == 1
    assert "1.1.1.1" in calls[0].data["message"]
    assert ("Toronto" in calls[0].data["message"]) is not reload_entry


async def test_event_dns_does_not_enable_location(hass):
    calls, _, entry = await setup_alerts(
        hass, {**LOOKUPS, "event_lookups": False, "reverse_dns": True}, details="full"
    )
    with (
        patch(MODULE + ".async_lookup", return_value=GEO) as provider,
        patch(MODULE + ".socket.gethostbyaddr", return_value=("device.example", [], [])),
    ):
        entry.runtime_data._enricher.lookup("1.1.1.1", lambda _: None)
        await hass.async_block_till_done()
        warning(hass, "1.1.1.1")
        warning(hass, "8.8.8.8")
        await hass.async_block_till_done()
        provider.assert_awaited_once()
        assert len(calls) == 2
        assert all("Toronto" not in call.data["message"] for call in calls)
        assert not entry.runtime_data.map_enabled
