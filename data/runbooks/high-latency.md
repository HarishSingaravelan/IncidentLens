---
title: HighLatencyP95
type: runbook
alert: HighLatencyP95
services: [gateway, orders, payments, inventory]
owner: platform-oncall
---

# HighLatencyP95

Fires when the 95th percentile request latency of a service is above 1 second for 30 seconds.

## Impact

Slow product pages and checkouts. Sustained latency usually turns into errors once callers start hitting their timeouts (gateway → orders 5s/8s, orders → inventory 3s, orders → payments 5s, payments → payment provider 2s).

## Triage

1. **Latency propagates upward.** If inventory is slow, orders and gateway will be slow too. Sort the firing latency alerts by position in the call chain; the deepest slow service is the likely origin.
2. **Is the service itself slow, or waiting?** Compare its p95 with its dependencies' p95:
   ```
   histogram_quantile(0.95, sum by (service, le) (rate(http_request_duration_seconds_bucket[1m])))
   ```
   If a dependency's latency explains this service's latency, move down the chain.
3. **Waiting on the database?** Check `db_pool_wait_seconds` and `db_pool_in_use / db_pool_size`. Pool waits mean contention or leaked connections ([db-pool-saturated](db-pool-saturated.md)).
4. **Sudden extra load?** A cache that stops working pushes all traffic to the backing service. For inventory, check the orders cache hit rate ([cache-hit-rate-low](cache-hit-rate-low.md)).
5. **Recent deploys** to the slow service or its callers.

## Known patterns

- **inventory `/items` is expensive** (300–500 ms full scan). It is only safe because orders caches the catalogue for 30 s. If the cache fails, inventory latency climbs within a minute.
- **payments latency** comes almost entirely from the external payment provider (normally 50–150 ms). A p95 near 2 s means provider calls are hitting the 2 s timeout.
- Latency across *every* service at once, with no dependency explaining it, suggests host-level resource starvation (CPU, Docker host memory).

## Mitigation

- Fix the origin service; restarting slow callers does not help.
- Scale out the origin only if the cause is load, not a leak or bad dependency.
