---
id: PM-2025-027
title: Gateway OOM restarts from unbounded metrics label cardinality
date: 2025-08-19
services: [gateway]
severity: SEV-2
duration_minutes: 72
category: memory_leak
---

# PM-2025-027: Gateway OOM restarts from unbounded metrics label cardinality

## Summary
gateway memory grew linearly until it was OOM-killed at 256 MiB, roughly every 9 minutes, for over an hour. Each restart dropped in-flight requests, causing error spikes at the edge.

## Timeline (UTC)
- 10:05 Deploy `gateway v1.15.0`: "Add per-path latency histogram".
- 10:14 First OOM kill (exit 137). `MemoryHigh` fired 1 minute earlier.
- 10:23 Second OOM kill; `ServiceCrashLooping` fires.
- 10:50 Heap analysis: millions of histogram time series.
- 11:17 Rolled back; memory flat at 70 MiB.

## Root cause
The new histogram used the **raw request path** as a label (`/products?session=...`), creating a new time series per unique URL. Memory grew with every unique request and was never freed.

## Signals
- Memory growth proportional to request count, flat when traffic paused.
- Sawtooth memory graph with a regular period.
- Started right after a deploy whose diff added a per-request data structure.

## Action items
- Metrics middleware uses route templates, never raw paths (done).
- Lint for label values from user input (done).
