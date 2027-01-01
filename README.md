# IP Access

![IP Access shield](custom_components/ip_access/brand/icon.png)

IP Access shows the latest IP address that Home Assistant observed using a session and can alert when a session uses an unfamiliar source address. It reads Home Assistant's in-memory token activity metadata. Session refreshes and network changes count as access activity, and multiple uses between polls can collapse into the latest observation.

Requires Home Assistant 2026.12.2 or later. IP Access uses internal Home Assistant authentication and HTTP interfaces. See the [release notes](CHANGELOG.md) for upgrade information.

**Before installing**, consider who can see Home Assistant states, events and notifications. These can include source IPs, account names, session activity and client IDs. External IP location lookup is off by default.

<!-- ha-marketplace:exclude-start -->
## Install

[![Open IP Access in the Home Assistant Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=JOHLC&repository=HA-IP-Access&category=integration)

1. In Home Assistant Marketplace, add [JOHLC/HA-IP-Access](https://github.com/JOHLC/HA-IP-Access) as a custom repository with the **Integration** category. Install **IP Access**.
2. Restart Home Assistant if prompted.
3. Under **Settings → Devices & services**, choose **Add integration** and search for **IP Access**.

For manual installation, copy `custom_components/ip_access` from this repository into your Home Assistant configuration's `custom_components` folder, then restart.

[![Set up IP Access in Home Assistant](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=ip_access)

<!-- ha-marketplace:exclude-end -->

## IP Access dashboard

In **Settings > Devices & services > IP Access > Configure > Dashboard & activity log**, turn on **Show in the admin sidebar** and **Record new events**. Choose **IP Access** in the sidebar or open `/ip-access`. Administrators only. If a custom sidebar hides new panels, allow this path there too. The panel and static map come with the integration.

- **Current summary** shows distinct session IPs and rejected requests in the last 24 hours, issued sessions and current bans. These use the integration's existing counters and stay independent of the log filters.
- **Activity log** starts when enabled. Filter by time, event, network or text. Expand a row for available account, hostname, client, route, network and per-IP rejection details. A sign-in from a new address appears once and matches both filters. New IPs can also be existing sessions changing networks. Ordinary token refreshes do not create sign-in records. Rejections require [System Log events](#invalid-authentication-monitoring).
- **Access map** groups events at the same approximate network coordinates. Select **Sign-ins** to show only newly issued sessions. Select **Fit points** to zoom to the filtered origins. Select a marker or a public origin to filter the log. Marker size and count show volume. Ring colors show the breakdown by event. Local, special-use and unlocated addresses stay in the log.
- For future map points, open **IP location & DNS**, select **Latest public IP and public events (map and alerts)** and choose a provider. This shares public event addresses with that provider. Reverse DNS is optional. The panel makes no additional lookups or external map requests. A provider may omit coordinates. VPNs, mobile carriers and proxies can move the apparent origin far from the user.

The dashboard is off by default. Recording keeps the latest 1,000 events for 1 to 30 days, independently of how long an IP is remembered. Data stays in a private Home Assistant store independent of Recorder and can appear in backups. It can include source IPs, account names, sanitized request details and approximate coordinates rounded to two decimal places. It never stores credential values. Adding an IP exclusion removes matching rows on reload. Client exclusions apply going forward. Hiding the dashboard keeps the log. Pausing recording stops new entries while older entries continue to expire. Clear saved events requires confirmation. Existing entities, alerts, IP memory and totals remain separate.

The panel checks for changes every 30 seconds while visible. Writes are batched for 10 seconds, so a sudden power loss can lose recent events. The log reflects events observed by IP Access and cannot reconstruct past sign-ins or capture sessions missed between polls.

<details>
<summary>Dashboard screenshots with sample events</summary>

![Dashboard with a map and filtered activity](docs/panel.png)

<img src="docs/mobile.png" width="390" alt="IP Access on a phone in dark mode">

</details>

## Phone alerts

[Import the IP Access phone alerts blueprint](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2FJOHLC%2FHA-IP-Access%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fip_access_notifications.yaml) · [View the YAML](https://github.com/JOHLC/HA-IP-Access/blob/main/blueprints/automation/ip_access_notifications.yaml)

1. Set up IP Access and register your phone in the Home Assistant Companion app.
2. Import the blueprint and create an automation. Choose the IP Access service and your phone.
3. Choose which events to receive and whether to include IP addresses or account names. Save and use **Run actions** to send a test without generating a security event.

The blueprint reports successful sign-ins, new sources, invalid authentication requests and IP bans added or removed. To update an existing automation, install IP Access 0.8.0 or later, re-import the blueprint, and select **Successful sign-in (new session)** under **Send alerts for**. If both sign-in and new-source alerts are selected, a sign-in from a new IP sends one combined phone notification. The separate Home Assistant events and persistent new-IP notification still work. Invalid request alerts require [System Log events](#invalid-authentication-monitoring).

Tap an alert to open the IP Access device or use **System logs** to investigate in Home Assistant. On Android, repeated invalid requests update one notification and alert once while it remains visible. Full details groups these alerts by IP so a different source can still get your attention. Phone alerts are independent of the built-in persistent notifications. The blueprint defaults to event-only messages. If you enable details, the phone can display IP addresses and, for new sessions and new sources, the account name.

Choose **Full details** for the richest messages. Under **Configure > IP location & DNS**, turn on **Resolve event hostnames** for reverse DNS or select public events and a provider for approximate location. Both are optional. Tap **Run actions** to preview the layout with fictional data.

> **IP Access · Sign-in request rejected**<br>
> 🌐 203.0.113.42<br>
> 📍 Toronto, Ontario, Canada<br>
> 🏢 Example ISP · AS12345<br>
> 💻 Edge 158 on Windows<br>
> 🔗 /auth/login_flow/…<br>
> ⚠️ 3 attempts in the last hour

A local source might appear as **🏠 Local network · OFFICE-PC (192.168.1.25)**. Public hostnames appear in parentheses after the address. The blueprint skips missing fields. GeoIP describes the approximate network location, which may be a VPN or a provider’s gateway. Hostnames and client details can be inaccurate.

Attempts count invalid authentication warnings from that IP, including the current request. These can include expired tokens. The warning does not identify an account or explain why authentication failed. The sensor still counts all monitored sources.

### Quiet routine app alerts

In the updated phone blueprint, enter one exact client and expected ASN pair per line under **Quiet new-source alerts for existing clients**. Use an exact OAuth client ID such as `https://example.org/assistant | AS12345` or enter `sha256:` followed by the full `client_id_hash` event attribute, a vertical bar and the expected ASN. Enable public event locations for ASN data.

Only a new IP observed exclusively on previously seen sessions with the same exact app and expected network qualifies. A fresh session, rejected request, ban change, shared source with conflicting apps or missing network details still alerts when selected. Activity recording, counts, events and persistent notifications continue. Network attribution is approximate. This filter cannot establish whether a credential is safe.

### Successful sign-ins

> **IP Access · Successful sign-in**<br>
> 👤 Sample account<br>
> 🏠 Local network · OFFICE-PC (192.168.1.25)<br>
> 🕐 12:40 AM<br>
> ✅ Previously recognized IP

A successful sign-in means IP Access observed a newly issued normal session for an active human account with an eligible source IP. Home Assistant can issue sessions without a manual password entry. Routine refreshes and long-lived API tokens do not trigger this alert. The time is the session creation time in Home Assistant’s time zone. A recognized IP has appeared in retained history for any account. It does not establish that a device is trusted.

The first poll after setup or reload establishes a baseline. Checks run once per minute, so brief sessions between polls can be missed and the observed IP may have changed since sign-in. The event stores the latest observation. Home Assistant Recorder can retain past events according to its settings.

## Entities

IP Access groups five sensors and four events under one Home Assistant service device. Individual timestamp sensors are added only when you select users or clients.

| Entity | State and additional details |
| --- | --- |
| Last source IP | The latest source IP. Attributes include the user, IP type, trusted-proxy match, and optional country, region, city, network organization, ASN, and timezone. New installations normally use `sensor.ip_access_last_successful_authentication`. Older installations may retain `sensor.last_successful_authentication`. |
| Last access | The latest observed access time. Attributes include session and API token counts, newest session creation, next session expiry, and optional account security counts. |
| Unique source IPs (24h) | The number of distinct source addresses in the past day. Attributes include the 7-day distinct count, recent new-IP counts, and retained address count. The 7-day distinct count is unavailable if retention is configured for less than seven days. |
| Invalid auth requests (24h) | The number of Core invalid-auth warnings observed in the past day, with the 1-hour count and latest warning time as attributes. Requires `system_log.fire_event: true`. |
| Blocked IP count | The number of active Core bans. Attributes show whether IP banning is enabled, the threshold, sources within one to three attempts of that threshold, and the latest recorded ban time. |
| New session created | Event for each observed sign-in with the account name, creation time, IP, address history status and optional network details. |
| New source IP | Event for a newly observed source address. |
| Invalid auth detected | Event for an observed Core invalid-auth warning, including warnings about rejected or expired credentials. |
| IP ban changed | Event when IP Access observes Core add or remove an IP ban. |
| Last access for *User or client* | Opt-in timestamp for a selected account or client, with its most recently observed source IP. Selected accounts also include session counts. |

### Invalid authentication monitoring

Home Assistant disables [System Log events](https://www.home-assistant.io/integrations/system_log/#configuration) by default. When they are off, **Invalid auth requests (24h)** shows **Unknown** and its `system_log_events_enabled` attribute is false. IP Access cannot receive invalid authentication warnings in this state. Other monitoring still works.

To enable these events, set `fire_event: true` under `system_log:` in Home Assistant's configuration and restart Home Assistant. This publishes all System Log warnings and errors to the Home Assistant event bus, which can include sensitive information. IP Access never changes this setting. It counts matching Core warnings only while listening. Expired app credentials can trigger them.

### Why do events show Unknown?

Each [Home Assistant event entity](https://www.home-assistant.io/integrations/event/#event-states) shows the last time that particular event occurred. **Unknown** means there is no recorded timestamp yet. For example, the first scan can find 11 distinct IPs without producing a single new-IP alert. Subsequent access from an unfamiliar IP updates **New source IP**. The other events update independently when a session is created, authentication fails or a ban changes.

The `ip_access_new_ip` bus event includes `ip`, `username`, and `last_used_at`. The `ip_access_diagnostic` bus event includes the `kind` for IP changes, invalid-auth warnings, ban and session changes, and optional account changes. Use the bus event for diagnostics without a dedicated event entity. The first poll establishes a baseline without sending new-IP, session, or ban alerts. The `new_session_created` diagnostic includes `created_at`, `ip`, `username` and `new_ip`. Aggregate session changes remain available separately.

New sessions and unambiguous new sources can include `client_host` (a URL hostname) and `client_id_hash` (a SHA-256 fingerprint of the exact OAuth identifier). Treat fingerprints as correlatable identifiers. The raw identifier and URL query are omitted from these events. On a new source, `existing_session` requires that every matching session was present on the previous poll.

Address events include `network_scope` (public, local or special). Monitored addresses also include `source_invalid_auth_requests_1h`. Optional lookups apply to new sessions, new sources, source changes, invalid authentication and IP ban changes. They can supply `hostname`, `city`, `region`, `country`, `network_organization`, `asn` and `timezone`. Excluded addresses skip lookups even for ban changes.

New-source and invalid-auth counts reflect observations collected since those features were enabled. IP and session changes are based on observations across polls. A removed session may have expired or been revoked. A stale API token has gone unused for at least 30 days, measured from creation if it has never been used.

## Settings

Setup offers the admin dashboard and persistent notifications. Importing old Authenticated addresses is an extra choice only when history exists. Open **Configure** to change one group at a time.

- **Dashboard & activity log** controls sidebar visibility, recording, retention and clearing the log. Existing installations inherit their previous effective log window.
- **Notifications** controls persistent new-IP alerts and how long inactive IPs are remembered. Phone notifications are managed in the automation.
- **IP location & DNS** controls provider sharing and hostname resolution independently. Selecting public events enables map points for future events with coordinates.
- **Users & apps** adds a Last access sensor for each selected user or app, plus optional account security diagnostics. One app can represent several people. Removing a selection removes its sensor, so check dependent automations first.
- **Exclusions** accepts IP addresses or CIDR networks, one per line. Select apps by name or enter an exact OAuth client ID. You cannot both exclude and track an app. Review the normalized ranges before saving. Matching IPs are removed from known addresses and the activity log. They no longer trigger invalid request alerts. Past rolling event totals remain unchanged. App exclusions affect future session monitoring. The ban count always reflects Home Assistant's own list.

### Upgrading from 0.4 or 0.5

Version 0.6 removes the standalone diagnostic option. If you used the extra entities, update any affected dashboards and automations before upgrading. Source details are attributes of **Last source IP**, session and account data are on **Last access**, and the rolling counts and thresholds are on their corresponding count sensors. Use the `ip_access_diagnostic` event for source, session or account changes.

### Privacy and removal

- **Local data.** IP Access reads session metadata from Home Assistant. It keeps the two latest observation times per IP in a private store for 90 days by default. It stores minute counts of new addresses for seven days and invalid requests for 24 hours, plus the latest invalid request and ban timestamps. Per-IP counts use hashed addresses in the private observation store for one hour, starting at upgrade, with a limit of 2,048 recent sources. Hashes can be matched to known IPs. Counts may include the partial minute at the start of each window. These stores contain no credential values or request text.
- **Shared data.** Entity attributes, notifications and events may include IPs and usernames. Invalid authentication events can also contain the hostname, known route prefix, reported client family and major version, OS and aggregate counts. Phone privacy choices control the push message only. Home Assistant can retain these event attributes. IP Access omits the raw user agent, query strings, login flow identifiers and unknown path segments. Optional account details include aggregate administrator and MFA counts. Selected user and client IDs are part of the integration settings.
- **Lookups.** Selecting a provider sends the latest eligible public session IP over HTTPS. Choose public events to extend provider lookups to those IPs. Reverse DNS uses the system resolver for public and local addresses. Core may already supply a hostname. Local and special-use IPs skip GeoIP. With the provider off, DNS can still work. Lookups run concurrently with a two-second timeout. Results stay in memory for up to 12 hours. IP Access limits new lookups to six at once and 30 per minute. Alerts still go out with available details when lookups fail or reach these limits.
- **Import.** If setup detects an Authenticated history file, you can opt in to copying its known IP addresses and timestamps during setup. The original files are left untouched. Existing IP Access history survives upgrades and reloads.
- **Removal.** Removing the integration entry in Devices & services deletes the private IP, observation and dashboard stores. Remove the entry before uninstalling its code. Reinstalling starts from session information still available in Home Assistant. Recorder, event history, notifications, backups and any original Authenticated files are managed separately.

The IP is whatever Home Assistant recorded. For reverse proxies, consult [Home Assistant's HTTP integration documentation](https://www.home-assistant.io/integrations/http/#reverse-proxies) and compare against an access test from a known external network. IP Access currently observes activity and does not manage Home Assistant's IP bans.

## Development

Use Python 3.14 in an isolated Linux environment. From the repository root, run the unit and Home Assistant integration tests with these commands.

```sh
python -m pip install homeassistant==2026.12.2 pytest-homeassistant==2026.12.2 habluetooth==7.2.1
PYTHONPATH=custom_components/ip_access python -m unittest discover -s tests -v
python -c "import homeassistant, pytest, sys; sys.exit(pytest.main())" -q -o asyncio_mode=auto -o asyncio_default_fixture_loop_scope=function tests/integration
```

For the offline dashboard tests, install Playwright and Chromium in a separate test environment and run `python tests/browser_panel.py`. Set `IP_ACCESS_SCREENSHOTS=1` to regenerate the examples using fictional events. GitHub Actions also checks the release version, hassfest and Marketplace validation.

## Credits

IP Access was inspired by [Authenticated](https://github.com/custom-components/authenticated) by Joakim Sørensen (@ludeeus). The project retains the original [MIT notice](LICENSE) and supports importing Authenticated's known-IP history.

The offline map uses simplified [Natural Earth](https://www.naturalearthdata.com/) boundaries from the QGIS world map.
