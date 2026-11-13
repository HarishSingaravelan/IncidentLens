---
id: PM-2025-040
title: Shop offline after gateway deployed with wrong orders port
date: 2025-11-04
services: [gateway]
severity: SEV-1
duration_minutes: 9
category: bad_config_deploy
---

# PM-2025-040: Shop offline after gateway deployed with wrong orders port

## Summary
For 9 minutes every request to the shop returned 502. A gateway deploy set `ORDERS_URL=http://orders:8080` while orders listens on 8000.

## Timeline (UTC)
- 09:00 Deploy `gateway v1.22.0`: "Align service ports with new platform defaults".
- 09:00 gateway logs: `cannot connect to upstream orders at http://orders:8080/catalog: [Errno 111] Connection refused`.
- 09:01 `UpstreamConnectionErrors` (gateway → orders), `HighErrorRate` (gateway).
- 09:05 Rollback started.
- 09:09 Recovered.

## Root cause
The port convention change was meant to land in orders first (listen on 8080) and in gateway second. The orders change was still in review when gateway shipped.

## What went well
The on-call engineer correlated the deploy time with the first error within 4 minutes and rolled back without further investigation.

## Lessons
`Connection refused` (host resolves, nothing listening on that port) points to a port mismatch or a stopped upstream. `Name or service not known` points to a wrong hostname.

## Action items
- Contract test between gateway config and orders listen port (done).
