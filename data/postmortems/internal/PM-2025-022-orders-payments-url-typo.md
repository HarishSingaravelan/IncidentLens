---
id: PM-2025-022
title: All checkouts failing after orders config change (PAYMENTS_URL typo)
date: 2025-07-28
services: [orders, gateway]
severity: SEV-1
duration_minutes: 18
category: bad_config_deploy
---

# PM-2025-022: All checkouts failing after orders config change

## Summary
100% of checkouts failed for 18 minutes after an orders deploy changed `PAYMENTS_URL` to `http://payment:8000` (missing "s"). Browsing was unaffected.

## Timeline (UTC)
- 16:20 Deploy `orders v1.9.0`: "Consolidate service URLs into env file".
- 16:21 orders logs: `cannot connect to upstream payments at http://payment:8000/charge: [Errno -2] Name or service not known`.
- 16:22 `UpstreamConnectionErrors` (orders → payments) and `HighErrorRate` (orders, gateway).
- 16:30 On-call investigated payments first (it was named in the alert) and found it healthy, with no traffic at all.
- 16:36 Noticed the hostname in the error message; rolled back orders; recovery.

## Root cause
A typo in a hand-edited env file. No validation of upstream addresses at startup.

## Lessons
- "Name or service not known" means the **caller's** config is wrong, not the callee.
- A healthy upstream receiving *zero* traffic is a strong hint that callers can't reach it.
- The deploy happened two minutes before the first error. Rolling back immediately would have cut the outage to under 5 minutes.

## Action items
- Startup check that resolves all `*_URL` hosts and fails readiness if any don't resolve (done).
- Deploy pipeline diff of env changes highlighted in the deploy message (done).
