---
id: PM-2025-036
title: Inventory latency from noisy neighbour on shared host
date: 2025-10-09
services: [inventory, orders, gateway]
severity: SEV-3
duration_minutes: 41
category: latency_cascade
---

# PM-2025-036: Inventory latency from noisy neighbour on shared host

## Summary
inventory became 5–10× slower for 41 minutes because a batch analytics job on the same host used all CPU. Timeouts from orders → inventory caused about 5% checkout failures.

## Timeline (UTC)
- 01:00 Nightly analytics export starts on host `node-3` (shared with inventory).
- 01:03 inventory p95: 2.8 s on `/reserve`, 6 s on `/items`.
- 01:04 `HighLatencyP95` (inventory, orders, gateway); `UpstreamTimeouts` (orders → inventory).
- 01:20 No deploys found; DB pool for inventory healthy (connections returned fast once acquired).
- 01:35 Host CPU steal / saturation noticed; export job paused.
- 01:41 Recovered.

## Root cause
Missing CPU limits on the analytics job.

## Signals that distinguished this incident
- No recent deploys anywhere.
- Every inventory endpoint slowed down proportionally (not one query).
- No error signature in inventory logs, only `slow request` warnings.

## Action items
- CPU limits on batch jobs; move batch workloads to dedicated nodes (done).
