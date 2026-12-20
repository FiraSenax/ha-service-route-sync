# Network overview

The optional dashboard card shows one integration entry at a time. Both the
entry list and the measurements require a signed-in Home Assistant administrator.
No API key, SSH key or address belongs in the card configuration.

## Setup

1. Install **Service Route Sync for UniFi** and restart Home Assistant. The card is available from version 0.7.0.
2. Add `/service_route_sync/frontend/network-overview-card.js` as a JavaScript
   module in the dashboard resources. Reload the browser after adding the module.
3. Add a manual card using the configuration below. The card selects the only
   loaded entry automatically. With several entries, choose one in the card.

```yaml
type: custom:service-route-sync-network-overview
```

To pin the card to an entry, add `entry_id: <configuration entry ID>` with
the actual ID. An entity ID is a different identifier. A disconnected session
or loss of admin access clears the display. English and German follow the HA
language setting. Existing dashboards and the [Wi-Fi history card](WIFI_HISTORY.md)
are independent.

| WAN samples in English | Ping measurements in German |
| --- | --- |
| ![Network overview with WAN history and a planned route change](images/overview-en.png) | ![Network overview with packet loss to a Monitoring target](images/overview-de.png) |

Both screenshots use simulated data and example destinations.

## Reading the card

- **WAN** shows the selected gateway's link state, decimal Mbit/s, latency and
  availability over UniFi's measurement window. A dash means no usable reading.
  Zero is a measurement. A link can be up while a remote destination is unreachable.
- **Quality** shows up to 24 hours for the selected source. Inspect a point with
  the pointer or focus the graph and use the arrow keys. Home and End select
  the first and last points. Gaps mark missing evidence. A link-down sample
  records a reported state. Several samples can belong to one outage and the
  graph cannot establish its precise duration.
- **Monitored clients** counts the explicitly selected client profiles. The
  separate Monitoring profile keeps its own scope. **Wi-Fi** counts stations
  in the active Wi-Fi history observer and their distinct associated access
  points. The AP count is unknown if any association lacks an AP identity.
- **Destination networks** lists changes in the latest completed route plan.
  Expand a service to see its CIDRs. Preview is a proposed change, review
  indicates a write lock, and applied changes have passed readback. A failed
  cycle hides old lists. A later unchanged cycle replaces the previous plan.
- **UniFi API** shows the last successful read per endpoint since the entry
  loaded. A valid device list may still lack the selected gateway. A feed
  failure may stop planning while the last controller read remains valid.
  Disabled, pending, failed and stale readings have distinct states.

The card rereads the in-memory snapshot every 30 seconds. Its refresh button
does the same immediately. Neither action contacts the controller or starts a
route update. The separate **Refresh destinations** entity can apply changes
when automatic route updates are enabled.

## What the indications mean

| Indication | Current supporting observations |
| --- | --- |
| Router | A WAN link explicitly reports down without conflicting observations for the same role. Check the carrier, cable and gateway. |
| Upstream | Both Monitoring ping targets show packet loss, or both averages exceed 80 ms. If WAN observation is enabled, a link must also be up. This points to the monitored path and cannot establish provider responsibility. |
| DNS | A resolver check fails while the other resolver succeeds or both ping paths look healthy. |
| Client | A verified, active client path has loss while both Monitoring ping targets have zero loss and at most 80 ms average latency. Partial LAN replies establish activity even without a Windows heartbeat. Total LAN loss alone leaves activity unknown. |
| Unknown | Evidence is insufficient or conflicting, or an endpoint check alone failed. |

UniFi availability is never converted into packet loss. Packet loss comes
from the optional Monitoring probes to Cloudflare and Google on the configured
gateway path. They are separate sources and have no implicit assignment to
WAN 1 or WAN 2. A failed measurement stays unknown. The hints use current
observations only and do not trigger recovery, route writes or failover.

## Storage and privacy

Quality history starts with WAN observation or Monitoring. It uses a private
Home Assistant Store per entry, independent of the Recorder, Wi-Fi journal
and incident history. Each of four series holds up to 450 points, including
gaps and state changes. A five-minute window retains a real sample, preferring
higher packet loss and then higher latency. Frequent state changes can shorten
the visible period. Current readings remain separate from this sampling.

The card filters to 24 hours. While quality collection is running, expired
samples are pruned on updates and every five minutes. Disk writes can lag
by several minutes. Pausing an entry stops collection and cleanup until it
loads again. Removing the entry removes its quality store. History follows
the entry and its WAN roles. Reassigning the gateway or changing the labels
can put samples from both configurations in the same 24-hour view.

The administrator WebSocket command `service_route_sync/network_overview`
returns loaded entry IDs and titles when called without `entry_id`. With
that field, the response includes aggregate observations, bounded history,
indications and the current plan. Each changed service shows at most 50
added and 50 removed CIDR entries, plus the complete counts. A replacement
can show an old prefix and a new overlapping prefix. Equivalent coverage
alone produces no change. The display limit never truncates the actual plan.
Route IDs, policies, client identifiers and credentials stay out of the
response. Destination lists stay out of entity attributes and diagnostics.
Treat dashboard screenshots as private.
