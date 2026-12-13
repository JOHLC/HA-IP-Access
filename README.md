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

IP Access groups five sensors and three events under one Home Assistant service device. Individual timestamp sensors are added only when you select users or clients.

| Entity | State and additional details |
| --- | --- |
| Last source IP | The latest source IP. Attributes include the user, IP type, trusted-proxy match, and optional country, region, city, network organization, ASN, and timezone. Its legacy ID is `sensor.last_successful_authentication`. |
| Last access | The latest observed access time. Attributes include session and API token counts, newest session creation, next session expiry, and optional account security counts. |
| Unique source IPs (24h) | The number of distinct source addresses in the past day. Attributes include the 7-day distinct count, recent new-IP counts, and retained address count. The 7-day distinct count is unavailable if retention is configured for less than seven days. |
| Invalid auth requests (24h) | The number of Core invalid-auth warnings observed in the past day, with the 1-hour count and latest warning time as attributes. Requires `system_log.fire_event: true`. |
| Blocked IP count | The number of active Core bans. Attributes show whether IP banning is enabled, the threshold, sources within one to three attempts of that threshold, and the latest recorded ban time. |
| New source IP | Event for a newly observed source address. |
| Invalid auth detected | Event for an observed Core invalid-auth warning, including warnings about rejected or expired credentials. |
| IP ban changed | Event when IP Access observes Core add or remove an IP ban. |
| Last access for *User or client* | Opt-in timestamp for a selected account or client, with its most recently observed source IP. Selected accounts also include session counts. |

### Why do events show Unknown?

Each [Home Assistant event entity](https://www.home-assistant.io/integrations/event/#event-states) shows the last time that particular event occurred. **Unknown** means there is no recorded timestamp yet. For example, the first scan can find 11 distinct IPs without producing a single new-IP alert. Subsequent access from an unfamiliar IP updates **New source IP**. The other two events update independently when Home Assistant reports an invalid authentication request or a ban changes.

The `ip_access_new_ip` bus event includes `ip`, `username`, and `last_used_at`. The `ip_access_diagnostic` bus event includes the `kind` for IP changes, invalid-auth warnings, ban and session changes, and optional account changes. Use the bus event for diagnostics without a dedicated event entity. The first poll establishes a baseline without sending new-IP, session, or ban alerts.

New-source and invalid-auth counts reflect observations collected since those features were enabled. IP and session changes are based on observations across polls. A removed session may have expired or been revoked. A stale API token has gone unused for at least 30 days, measured from creation if it has never been used.

## Settings

Setup and **Configure** use the same form. To start with the defaults, leave notifications on and save. The integration sends a persistent Home Assistant notification for each new source IP. Turning notifications off leaves the event entities and automation events active.

- **Exclusions** accepts IP addresses, CIDR networks and exact client IDs, one per line in the corresponding field. These filters apply to session activity and new-IP notifications. IP exclusions also apply to invalid request observations. The ban count always reflects Home Assistant's own list.
- **Individual sensors** adds a Last access sensor for each selected user or client. A single app may share a client ID across users. You cannot both exclude and track the same client.
- **History and privacy** controls how long to remember addresses, external location lookup and account security details. Select a provider only if you want to send public IP addresses to that service. The default is **Off**. Account security details add aggregate administrator and MFA counts to Last access and enable account change events.

### Upgrading from 0.4 or 0.5

Version 0.6 removes the standalone diagnostic option. If you used the extra entities, update any affected dashboards and automations before upgrading. Source details are attributes of **Last source IP**, session and account data are on **Last access**, and the rolling counts and thresholds are on their corresponding count sensors. Use the `ip_access_diagnostic` event for source, session or account changes.

### Data retention

- Known IPs are kept locally for 90 days by default. If present, history from the previous Authenticated integration is imported once and pruned to the configured retention window. Recorder and backups have their own retention settings.
- When adding entities to a shared dashboard, consider who should see account activity and source IPs.

The IP is whatever Home Assistant recorded. For reverse proxies, consult [Home Assistant's HTTP integration documentation](https://www.home-assistant.io/integrations/http/#reverse-proxies) and compare against an access test from a known external network. IP Access currently observes activity and does not manage Home Assistant's IP bans.

## Development

On Python 3.14 with `aiohttp` installed, run `PYTHONPATH=custom_components/ip_access python -m unittest discover -s tests -v`. GitHub Actions also runs Home Assistant's manifest validator and the Marketplace/HACS repository validator.

IP Access is a rewrite of the installed integration in the tradition of [Authenticated](https://github.com/custom-components/authenticated) by Joakim Sørensen (@ludeeus). It can import Authenticated's known-IP history and retains the original [MIT notice](LICENSE).
