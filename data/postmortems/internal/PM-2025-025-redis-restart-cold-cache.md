---
id: PM-2025-025
title: Inventory overloaded after shop-redis restart emptied catalogue cache
date: 2025-08-05
services: [orders, inventory, gateway]
severity: SEV-3
duration_minutes: 12
category: cache_stampede
---

# PM-2025-025: Inventory overloaded after shop-redis restart

## Summary
A routine shop-redis restart (security patch) emptied the catalogue cache. Under peak traffic, the burst of misses sent ~10 req/s of `/items` scans to inventory, saturating its 5-connection pool for 12 minutes.

## Timeline (UTC)
- 19:30 shop-redis restarted for a patch.
- 19:30 orders logs: hundreds of `cache miss, loading catalog from inventory`.
- 19:31 `DBPoolSaturated` (inventory), `HighLatencyP95` (inventory, orders, gateway), `CacheHitRateLow` (orders).
- 19:33 On-call investigated inventory: no deploys, no errors besides pool timeouts.
- 19:38 Noticed the redis restart in the change log.
- 19:42 Traffic dipped, the cache refilled, and the stampede stopped on its own.

## Root cause
Cache stampede. Concurrent misses all recomputed the same key, and a single slow load kept the key empty long enough for more misses.

## Lessons
- inventory alerts were symptoms; `CacheHitRateLow` on orders was the cause signal.
- Without request coalescing, any cache flush at peak becomes an inventory incident.

## Action items
- Single-flight / request coalescing for catalogue reloads (backlog).
- Redis maintenance only off-peak (done).
