---
id: PM-2025-016
title: Intermittent connection errors across all services from DNS resolver overload
date: 2025-06-18
services: [gateway, orders, payments, inventory]
severity: SEV-2
duration_minutes: 29
category: dns_failure
---

# PM-2025-016: Intermittent connection errors from DNS resolver overload

## Summary
The cluster DNS resolver ran out of CPU. About 15% of name lookups timed out, so every service intermittently logged `Temporary failure in name resolution` when calling any upstream. Errors were spread across all services at once.

## Timeline (UTC)
- 18:02 New log-shipping sidecar deployed cluster-wide, doing a DNS lookup per log batch.
- 18:05 `UpstreamConnectionErrors` on gateway → orders, orders → inventory and orders → payments simultaneously.
- 18:20 Resolver CPU at 100% identified.
- 18:31 Sidecar rolled back; resolver scaled out.

## How to tell this apart from a bad config deploy
- **Every** caller/upstream pair failing at once, intermittently, versus one caller failing 100% to one upstream.
- Error says `Temporary failure in name resolution` (resolver problem), not `Name or service not known` (name doesn't exist).

## Action items
- DNS caching (NodeLocal DNS) (done).
- Resolver CPU alert (done).
