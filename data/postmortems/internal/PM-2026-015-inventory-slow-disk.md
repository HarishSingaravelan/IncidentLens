---
id: PM-2026-015
title: Slow inventory responses during storage volume degradation
date: 2026-05-14
services: [inventory, orders, gateway]
severity: SEV-2
duration_minutes: 55
category: latency_cascade
---

# PM-2026-015: Slow inventory responses during storage volume degradation

## Summary
The disk volume backing the inventory database degraded (IOPS throttled by the cloud provider after burst credits ran out). Every inventory query became slow. orders → inventory calls timed out at 3 s, and checkout errors reached 12%.

## Timeline (UTC)
- 08:10 Morning traffic ramps; inventory DB volume exhausts burst credits.
- 08:14 inventory p95 2–3 s; `HighLatencyP95` on inventory, orders, gateway.
- 08:16 `UpstreamTimeouts` (orders → inventory); `HighErrorRate` (orders 504s).
- 08:40 Disk queue depth metric found; volume switched to provisioned IOPS.
- 09:09 Recovered.

## Lessons
- When latency cascades from a leaf service with no deploy and no error signature, look at infrastructure under the leaf (disk, CPU, network).
- The cascade pattern was identical to PM-2025-018 and PM-2025-036; only the underlying cause differed.

## Action items
- Alert on disk queue depth / burst balance (done).
