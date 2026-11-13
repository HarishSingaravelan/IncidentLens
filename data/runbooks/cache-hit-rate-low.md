---
title: CacheHitRateLow
type: runbook
alert: CacheHitRateLow
services: [orders]
owner: platform-oncall
---

# CacheHitRateLow

Fires when the orders catalogue cache hit rate falls below 50% for 30 seconds. Normal hit rate is above 99% (one miss per 30 s TTL).

## Why it matters

orders caches the product catalogue (key `catalog:v1`) in `shop-redis` because the inventory `/items` query is expensive (400–700 ms, unindexed scan) and inventory has only 5 DB connections. On a miss, every `/products` request goes to inventory. At normal traffic (about 10 product page views per second) inventory cannot keep up:

- inventory DB pool saturates ([db-pool-saturated](db-pool-saturated.md))
- inventory latency climbs, so orders → inventory calls time out (3 s)
- gateway `/products` latency and errors rise

This is a **cache stampede**: the root cause is in orders/redis, but the loudest alerts are on inventory.

## Triage

1. Confirm the miss rate:
   ```
   sum by (result) (rate(cache_requests_total{service="orders"}[1m]))
   ```
2. Look for `cache miss, loading catalog from inventory` in orders logs: a burst of them confirms it.
3. Why are entries disappearing?
   - **Redis memory pressure / eviction**: check `INFO memory` and `evicted_keys` on shop-redis.
   - **Someone flushed the cache** (manual `FLUSHDB`, or a deploy that runs it).
   - **TTL misconfigured**: a deploy changed `CATALOG_TTL_S`.
   - **Redis restarted**: the cache is not persistent.
4. Recent deploys to orders.

## Mitigation

- Fix the eviction cause (see [redis-operations](redis-operations.md)).
- Temporary relief: reduce load on inventory (rate-limit `/products` at the gateway) until the cache refills.
- Long-term: request coalescing (single-flight) so only one request per key reloads the catalogue on a miss.
