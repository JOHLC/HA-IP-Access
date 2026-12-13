# IP Access

![IP Access shield](custom_components/ip_access/brand/icon.png)

IP Access shows the latest IP address that Home Assistant observed using a session and can alert when a session uses an unfamiliar source address. It reads Home Assistant's in-memory token activity metadata. Session refreshes and network changes count as access activity, and multiple uses between polls can collapse into the latest observation.

Requires Home Assistant 2026.12.2 or later.

<!-- ha-marketplace:exclude-start -->
## Install

[![Open IP Access in the Home Assistant Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=JOHLC&repository=HA-IP-Access&category=integration)

1. In Home Assistant Marketplace, add [JOHLC/HA-IP-Access](https://github.com/JOHLC/HA-IP-Access) as a custom repository with the **Integration** category. Install **IP Access**.
2. Restart Home Assistant if prompted.
3. Under **Settings → Devices & services**, choose **Add integration** and search for **IP Access**.

For manual installation, copy `custom_components/ip_access` from this repository into your Home Assistant configuration's `custom_components` folder, then restart.

[![Set up IP Access in Home Assistant](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=ip_access)

<!-- ha-marketplace:exclude-end -->

## Entities

Home Assistant groups the sensors and events on one **IP Access** service device.

The IP address, last access time, 24-hour distinct IP and invalid-auth counts, and blocked IP count are visible by default. The **New source IP**, **Invalid auth detected**, and **IP ban changed** event entities are also visible. Selected account and client sensors are visible as well.

Additional diagnostics are hidden by default and continue to report state. To show one, open its settings under **Devices & services → Entities** and turn on **Visible**. Automations can target hidden entities by entity ID.

| Entity | What it shows |
| --- | --- |
| Last observed Home Assistant access | Latest observed source IP. The legacy ID is `sensor.last_successful_authentication`. |
| IP Access · Last access | Timestamp of the latest observed access, suitable for dashboard cards. |
| IP Access · New source IP | Timestamp and details of the latest unfamiliar source IP observation. Use this event entity in an automation. |
| IP Access · Last access · *User* | Latest activity timestamp for a selected account, with the source IP and session counts. Account sensors are optional. |

The `ip_access_new_ip` event is also available on Home Assistant's event bus. It contains `ip`, `username`, and `last_used_at`, with one event for each unfamiliar address observed. An automation can trigger on either the event entity or the bus event. The first poll after startup establishes a baseline without sending alerts.

## Additional diagnostics

| Area | Entities and behavior |
| --- | --- |
| Source history | **Known source IPs**, **Unique source IPs · 24h / 7d**, **New source IPs · 24h / 7d**, **Last source type**, and **Source IP changed**. Counts use observed activity. New-source counts start collecting when this version is installed. The 7-day distinct count is unavailable when the configured retention window is shorter than seven days. An IP change requires the same session to be eligible in two consecutive polls. |
| Per-client access | Select client IDs in the options to add their own **Last access** timestamp. The entity includes its latest source IP. |
| Invalid authentication | **Invalid-auth requests · 1h / 24h**, **Last invalid-auth request**, and **Invalid auth detected**. Set `system_log.fire_event: true` in Home Assistant to use these. They count Core's observed invalid-auth warnings, which include rejected or expired client credentials. Rolling history starts when monitoring is enabled; only timestamps are persisted. |
| Enforcement | **Blocked IP count**, **Last ban added**, **IP ban changed**, **IP banning enabled**, **Ban threshold**, and **IPs nearing ban threshold**. These read Home Assistant's live ban manager. Nearing the threshold means one to three counted attempts remain. An inactive automatic threshold shows as unknown. Changes while the integration is offline are not replayed. |
| Session inventory | **Issued sessions**, **Long-lived API tokens**, **Stale API tokens**, **Newest session created**, **Session changed**, and **Next session expiry**. Stale means unused for 30 days or more, based on creation time if the token has never been used. Session counts exclude system accounts and configured excluded clients. An issued session can exist while its client is disconnected. Expiry and revocation can both cause a session to disappear. |
| Account security | Enable **Show account security diagnostics and account changes** to add **Administrator accounts**, **Accounts without MFA**, and **Account changed**. Counts cover active non-system accounts. The event describes Core account additions, updates, and removals without exposing account IDs. |
| Proxy and network details | **Source matches trusted proxy** checks the observed IP against Core's configured ranges. It does not identify the full forwarded chain. If optional geolocation supplies them, the latest source IP also includes network organization, ASN, and timezone as attributes. |

## Options and privacy

- Exclude source IP addresses, CIDR ranges, or Home Assistant client IDs. Enter one value per line. These filters apply to the shared and per-user sensors and to new-IP alerts.
- Choose whether to show a built-in persistent notification. The native event and event bus still work when that notification is disabled.
- Known IPs are kept locally for 90 days by default. If present, history from the previous Authenticated integration is imported once and pruned to the configured retention window. Recorder and backups have their own retention settings.
- Optional geolocation sends public IPs to the selected external provider. It defaults to off and does not delay new-IP events.
- When adding entities to a shared dashboard, consider who should see account activity and source IPs.

The IP is whatever Home Assistant recorded. For reverse proxies, consult [Home Assistant's HTTP integration documentation](https://www.home-assistant.io/integrations/http/#reverse-proxies) and compare against an access test from a known external network. IP Access currently observes activity and does not manage Home Assistant's IP bans.

## Development

On Python 3.14 with `aiohttp` installed, run `PYTHONPATH=custom_components/ip_access python -m unittest discover -s tests -v`. GitHub Actions also runs Home Assistant's manifest validator and the Marketplace/HACS repository validator.

IP Access is a rewrite of the installed integration in the tradition of [Authenticated](https://github.com/custom-components/authenticated) by Joakim Sørensen (@ludeeus). It can import Authenticated's known-IP history and retains the original [MIT notice](LICENSE).
