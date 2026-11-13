---
id: PM-2025-018
title: Site-wide slowness from inventory missing index after migration
date: 2025-06-30
services: [inventory, orders, gateway]
severity: SEV-2
duration_minutes: 64
category: latency_cascade
---

# PM-2025-018: Site-wide slowness from inventory missing index

## Summary
For about an hour, checkout p95 latency was 4–7 s and about 8% of checkouts timed out. A schema migration in inventory dropped and recreated the `stock` table without its `sku` index, so every reservation became a sequential scan.

## Timeline (UTC)
- 22:00 Scheduled migration `0042_stock_partitioning` runs in inventory.
- 22:05 inventory `/reserve` p95 rises from 15 ms to 2.4 s.
- 22:07 `HighLatencyP95` on inventory, then orders, then gateway.
- 22:09 `UpstreamTimeouts` (orders → inventory, 3 s timeout).
- 22:30 On-call scaled orders (no effect: orders was only waiting).
- 22:52 `EXPLAIN` showed a seq scan on `stock`; index recreated concurrently.
- 23:04 Latency back to baseline.

## Root cause
The migration recreated the table but the index creation step was in a separate migration that had not been merged.

## Lessons
- Latency alerts fired on three services; the **deepest** one (inventory) was the origin. orders and gateway latency was entirely time spent waiting on inventory.
- Scaling the waiting services doesn't help.

## Action items
- Migration CI checks for index parity before/after (done).
- Runbook: "follow latency down the chain" (done).
