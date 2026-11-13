---
id: PM-2026-021
title: Catalogue cache evicted continuously after redis maxmemory change
date: 2026-08-12
services: [orders, inventory, gateway]
severity: SEV-2
duration_minutes: 37
category: cache_stampede
---

# PM-2026-021: Catalogue cache evicted continuously after redis maxmemory change

## Summary
An infrastructure change lowered shop-redis `maxmemory` from 256 MB to 1 MB (a units mistake in a Helm value: `1mb` instead of `1gb` while trying to *raise* it). Redis evicted `catalog:v1` almost immediately after every write. orders' hit rate fell from 99% to under 5%, inventory was overloaded, and product pages slowed to 3–5 s with intermittent 502s.

## Timeline (UTC)
- 14:00 Infra change to shop-redis config.
- 14:01 `CacheHitRateLow` (orders), `DBPoolSaturated` (inventory).
- 14:02 `HighLatencyP95` (inventory, orders, gateway), `UpstreamTimeouts` (orders → inventory).
- 14:10 inventory team paged; confirmed no inventory changes.
- 14:25 `INFO stats` on shop-redis shows `evicted_keys` growing by thousands per minute.
- 14:37 maxmemory corrected; cache refilled; recovered.

## Lessons
- Persistent low hit rate (not a short dip) means entries are being **removed**: check `evicted_keys` and TTLs.
- The change was to shop-redis, not to any service, so it wasn't on the deploy timeline. Infra changes need to be recorded as deploys too.

## Action items
- Record infra config changes in the deploy registry (done).
- Alert on redis `evicted_keys` rate (done).
