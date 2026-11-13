---
id: PM-2026-009
title: Payment provider rate limiting during flash sale
date: 2026-03-06
services: [payments]
severity: SEV-2
duration_minutes: 24
category: provider_rate_limit
---

# PM-2026-009: Payment provider rate limiting during flash sale

## Summary
During a flash sale, checkout volume exceeded our contracted rate limit with the payment provider. The provider returned HTTP 429 on about 35% of charges for 24 minutes.

## Timeline (UTC)
- 12:00 Flash sale starts; checkout rate 6× normal.
- 12:03 payments logs: `upstream payment-provider rejected request: 429 Too Many Requests`.
- 12:04 `HighErrorRate` (payments 4xx propagated as 502 by orders).
- 12:15 Provider account manager confirms limit; temporary increase requested.
- 12:27 Limit raised; recovery.

## How this differs from a provider outage
- Errors were fast 429 responses, **not** 2 s timeouts. payments latency stayed normal.
- The error fraction tracked traffic volume.

## Action items
- Client-side rate limiter and charge queue for spikes (done).
- Notify the provider before planned sales (process).
