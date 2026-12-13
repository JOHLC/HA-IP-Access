"""Run the blueprint with real IP Access entities and a simulated phone."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from homeassistant.components.automation.config import AUTOMATION_BLUEPRINT_SCHEMA
from homeassistant.components.blueprint import Blueprint, BlueprintInputs
from homeassistant.components.system_log.const import EVENT_SYSTEM_LOG
from homeassistant.helpers import device_registry as dr
from homeassistant.setup import async_setup_component
from homeassistant.util.yaml.loader import load_yaml
from pytest_homeassistant.common import MockConfigEntry, async_mock_service

from custom_components.ip_access.const import DOMAIN, EVENT_DIAGNOSTIC, EVENT_NEW_IP

FILE = (
    Path(__file__).resolve().parents[2]
    / "blueprints/automation/ip_access_notifications.yaml"
)
PHONE = "a" * 32
IP = "192.0.2.17"


async def setup_alerts(hass, **options):
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=DOMAIN, title="IP Access", version=1, minor_version=3
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    (device,) = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    data = await hass.async_add_executor_job(load_yaml, str(FILE))
    bp = Blueprint(
        data, schema=AUTOMATION_BLUEPRINT_SCHEMA, expected_domain="automation"
    )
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
            f"OFFICE-PC.example ({IP})",
            "Edge 158 on Windows · /auth/login_flow/…",
            "All sources · 1 in 1h · 1 in 24h",
        ]
    else:
        for detail in ("OFFICE-PC", "Edge", "Windows", "login_flow", "All sources"):
            assert detail not in str(payload)
