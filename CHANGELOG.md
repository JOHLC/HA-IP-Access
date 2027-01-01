# IP Access releases

## 2027.1.0

- Start with local monitoring and two choices. Configure visibility, alerts, IP location, sensors and exclusions independently.
- Display the admin sidebar and record events independently. Keep up to 1,000 events for 1 to 30 days. Confirm clearing history, shortening retention or adding IP ranges.
- Keep the existing dashboard, IP memory, alert choices, DNS behavior and app selections on upgrade. The activity log inherits its previous effective retention period.
- Deliver pending alerts once during integration reloads, even when a provider has not responded.
- Separate reverse DNS from location sharing. Label configuration API requests without retaining query strings.
- Show app hostnames for new sessions and unambiguous new sources. The updated phone blueprint can silence a routine address change for a previously observed OAuth session only when both the client and network match.
- Include the sidebar dashboard, local map and new session events previously available on the development branch.

Requires Home Assistant 2026.12.2 or later. Restart Home Assistant after updating the integration. Re-import the IP Access phone blueprint for the new optional quiet rules. Review existing rules before enabling them. External location lookup and detailed activity logging remain opt-in for new installations.
