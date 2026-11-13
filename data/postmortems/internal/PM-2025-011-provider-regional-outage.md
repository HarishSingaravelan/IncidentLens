---
id: PM-2025-011
title: Checkout down during payment provider regional outage
date: 2025-05-20
services: [payments, orders, gateway]
severity: SEV-1
duration_minutes: 38
category: upstream_timeout
---

# PM-2025-011: Checkout down during payment provider regional outage

## Summary
The payment provider's EU region stopped responding. Every charge timed out after 2 s, so all checkouts failed for 38 minutes. Browsing was unaffected.

## Timeline (UTC)
- 17:42 First `upstream payment-provider timed out after 2.0s` in payments logs.
- 17:43 `UpstreamTimeouts` (payments → payment-provider), `HighErrorRate` (payments, orders, gateway).
- 17:48 Provider status page shows "Investigating: elevated latency in EU".
- 17:50 Customer status banner posted.
- 18:20 Provider recovers; error rate back to baseline at 18:20.

## Root cause
External. Provider regional failure.

## Signals
- Single error signature: provider timeouts. No new exception types, DB pool normal.
- payments p95 pinned at exactly ~2 s (the timeout).
- No correlated deploy.

## Lessons
- We spent 6 minutes checking our own deploys. The `upstream=payment-provider` label alone should send the on-call to the provider status page.

## Action items
- Investigate secondary provider failover (in progress).
- Runbook for provider outages (done).
