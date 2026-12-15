# Juniper Mist for Home Assistant

A **read-only** Home Assistant integration for the Juniper Mist cloud. It polls
your Mist organization's API and exposes:

- **SLEs:** every Wi-Fi, wired and WAN SLE metric Mist reports, per site
- **Marvis actions:** open Marvis actions per site, plus an event when one opens or resolves
- **Alerts:** open infrastructure, security and certificate alarms per site, plus events
- **Clients:** wireless and wired client counts per site, and per AP
- **Hardware:** every AP, switch and gateway as a Home Assistant device, with its
  connection state, client count and last-seen time

It never changes anything in Mist. It only issues `GET` requests, and works with
an **Observer** (read-only) API token.

> **Unofficial.** Not affiliated with, or endorsed by, HPE or Juniper Networks.
> "Juniper" and "Mist" are trademarks of their owners.

## Installation

### Marketplace (recommended)

On Home Assistant 2026.11 or later, add the repository to the Marketplace
(**Settings → Marketplace**) with this link:

[![Open in the Home Assistant Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=rstandage&repository=ha-juniper-mist&category=integration)

Install **Juniper Mist** and restart Home Assistant.

On Home Assistant 2026.10, which predates the Marketplace, add
`https://github.com/rstandage/ha-juniper-mist` to HACS as a custom repository
of type **Integration** instead.

### Manual

Copy `custom_components/juniper_mist` into your Home Assistant
`config/custom_components/` directory and restart Home Assistant.

Requires Home Assistant 2026.10 or later.

## Setup

1. **Create a read-only token.** In the Mist portal, go to
   **Organization → Settings → API Token**, create a token with the
   **Observer** role, and copy it. (Tokens with more rights also work, but the
   integration raises a repair notice recommending Observer, because it never
   needs them.)
2. In Home Assistant, go to **Settings → Devices & services → Add integration →
   Juniper Mist**.
3. **Mist cloud:** pick the cloud your org lives in. Your portal address tells you:

   | Portal | Choose |
   |---|---|
   | `manage.mist.com` | Global 01 |
   | `manage.gc1.mist.com` | Global 02 |
   | `manage.ac2.mist.com` | Global 03 |
   | `manage.gc2.mist.com` | Global 04 |
   | `manage.gc4.mist.com` | Global 05 |
   | `manage.eu.mist.com` | EMEA 01 |
   | `manage.gc3.mist.com` | EMEA 02 |
   | `manage.ac6.mist.com` | EMEA 03 |
   | `manage.gc6.mist.com` | EMEA 04 |
   | `manage.ac5.mist.com` | APAC 01 |
   | `manage.gc5.mist.com` | APAC 02 |
   | `manage.gc7.mist.com` | APAC 03 |

4. **API token:** paste the token. If it can read more than one organization,
   you'll be asked to pick one. Add the integration again for each further org.

Org tokens and user tokens with an org-level role both work. Site-only tokens
are rejected: the integration reads org-level endpoints.

## What you get

### One device per site

| Entity | Notes |
|---|---|
| Wi-Fi time to connect, successful connects, coverage, roaming, throughput, capacity, AP health, AP availability | % over the last hour. Only created when the site reports them. |
| Wired switch health, switch throughput, switch bandwidth | % over the last hour; sites with Mist switches |
| WAN gateway health, link health, application health | % over the last hour; sites with Mist gateways |
| SLE *other* | Any new SLE metric Mist adds appears automatically |
| Wireless clients | Wireless clients connected to the site's APs right now |
| Wired clients | Wired clients Mist saw in the last 10 minutes |
| Active alerts | Active warning and critical alarms other than Marvis actions (see below). Info-level alarms, such as a device restart, aren't counted. The `alerts` attribute lists the newest 20 (type, severity, group, devices, timestamp). |
| Marvis actions | Open Marvis actions. The `actions` attribute lists the newest 20. |

**What counts as active.** Marvis actions carry their own status from Mist: one
counts while it's open (not once it's resolved or validated). Other alarms
(infrastructure, security, certificate) count when their severity is warning
or critical, until Mist marks them resolved **or an admin acknowledges them** in
the Mist portal. Acknowledging an alarm fires a `resolved` event. Many of these
alarms never get resolved or acknowledged, so in practice they count for the
7-day alarm window.

### One device per AP, switch and gateway

Linked to its site. Model, firmware, serial number and MAC are on the device page.

| Entity | Notes |
|---|---|
| Connectivity | On when Mist reports the device connected |
| Clients | APs only: clients on the AP now |
| Last seen | Diagnostic; disabled by default because it changes on every poll |

Every device assigned to a site in your Mist inventory appears, including ones
that have been offline for days (shown disconnected). Devices added to Mist
appear automatically; devices removed from the inventory or unassigned from
their site are removed from Home Assistant; a device moved to another site
follows it.

### Events

`juniper_mist_alarm` fires when an alarm (including a Marvis action) opens or
resolves:

```yaml
event_type: juniper_mist_alarm
data:
  action: opened            # or resolved
  alarm_id: ...
  group: marvis             # marvis, infrastructure, security, certificate_expiry
  type: bad_cable
  severity: warn
  site_id: ...
  site_name: Home
  devices: ["switch-1"]
```

No events fire for alarms that already existed when Home Assistant started.

Example automation: notify when Marvis spots something.

```yaml
triggers:
  - trigger: event
    event_type: juniper_mist_alarm
    event_data:
      group: marvis
      action: opened
actions:
  - action: notify.notify
    data:
      title: "Marvis: {{ trigger.event.data.type | replace('_', ' ') }}"
      message: "{{ trigger.event.data.site_name }}: {{ trigger.event.data.devices | join(', ') }}"
```

## How data updates

Each kind of data is polled on its own schedule, and fails on its own (a slow
SLE query never makes your APs show unavailable):

| Data | Default | Calls/hour |
|---|---|---|
| Devices and their state (stats + inventory) | 90 s | 80 |
| Wireless clients per AP (one call per site with a connected AP) | 90 s | 40 per site |
| Alarms and Marvis actions | 90 s | 40 |
| Wired client counts | 5 min | 12 |
| SLEs (Wi-Fi, wired, WAN) | 15 min | 12 |
| Site names | 60 min | 1 |

For a home with APs at one site that's about 185 calls an hour, plus 40 per
extra site with APs and an extra call per 100 devices or alarms.
Mist allows 5,000 per token per hour. Change any interval (minimum 60 s) under
the integration's **Configure** button.

## Known limitations

- **SLE window:** SLEs cover the last hour. The Mist portal's default view may
  use a different time range, so numbers can differ from the portal until you
  set it to the last hour.
- **Wired clients** are those seen in the last 10 minutes, not a live
  connection table.
- **Alarm window:** alarms raised in the last 7 days are considered. An alarm
  raised earlier than that, including a Marvis action that's still open,
  drops out of the counts without a "resolved" event.
- **Org-wide alarms** that belong to no site (for example certificate expiry)
  appear in no site's count. They still fire `juniper_mist_alarm` events, with
  `site_id` and `site_name` empty.
- **MSP-level access** isn't supported; add each org separately.
- **Mist Edge and other device types** aren't exposed yet; only APs, switches
  and gateways.

## Troubleshooting

- **"Mist rejected this API token" / a re-authentication prompt:** the token
  was deleted or expired. Create a new one and enter it when prompted.
- **A repair notice saying Mist won't share some data:** the org lacks the
  subscription for it (for example, no wired or WAN assurance), or the token's
  role can't read it. The other entities keep working.
- **Diagnostics:** on the integration's page, choose **Download diagnostics**.
  Tokens, IDs, MACs, serials, IPs and names are removed, so it's safe to attach
  to a GitHub issue.
- **Debug logging:**

  ```yaml
  logger:
    logs:
      custom_components.juniper_mist: debug
  ```

## Removal

Go to **Settings → Devices & services → Juniper Mist**, open the menu on the
org's entry and choose **Delete**. Then delete the API token in the Mist portal.
If you installed through the Marketplace (or HACS), remove it there as well.

## License

MIT. See [LICENSE](LICENSE).
