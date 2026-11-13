---
title: MemoryHigh
type: runbook
alert: MemoryHigh
services: [gateway]
owner: platform-oncall
---

# MemoryHigh

Fires when the gateway's resident memory (RSS) is above 180 MiB for 15 seconds. The container limit is 256 MiB; above that the kernel OOM-kills the process (exit code 137) and Docker restarts it.

## Normal baseline

gateway runs at 60–80 MiB RSS. It holds no state besides HTTP connection pools, so memory should be **flat** regardless of traffic.

## Triage

1. **Shape of the memory curve:**
   ```
   process_resident_memory_bytes{service="gateway"}
   ```
   - Steady linear growth proportional to traffic, falling to baseline only on restart → **leak** (something retained per request).
   - Sudden step → a large one-off allocation (big response, batch job).
   - Sawtooth that resets every few minutes → leak plus OOM kills; [crash-looping](crash-looping.md) will fire next.
2. The gateway logs `memory usage high` with `rss_mb` and `usage_pct` every 10 s once it is above 70% of the limit.
3. **What changed?** A leak almost always comes with a deploy: new caches, memoisation, global lists or dicts, per-request objects registered on a long-lived structure. Read the diff summaries of recent gateway deploys for anything that *stores* data (cache, memoise, registry, buffer) without eviction or a size bound.

## Mitigation

- Roll back the deploy that introduced the growth ([rollback-deploy](rollback-deploy.md)), or turn off its feature flag ([feature-flags](feature-flags.md)).
- Restarting only resets the clock: the leak returns at the same rate.
- Don't raise the memory limit to fix a leak. It only delays the OOM.
