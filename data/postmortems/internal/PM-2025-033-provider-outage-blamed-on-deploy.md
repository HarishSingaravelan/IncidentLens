---
id: PM-2025-033
title: Provider timeouts misattributed to coincident orders deploy
date: 2025-09-17
services: [payments, orders]
severity: SEV-2
duration_minutes: 51
category: upstream_timeout
---

# PM-2025-033: Provider timeouts misattributed to a coincident orders deploy

## Summary
Checkout failed for 51 minutes because the payment provider was timing out. An unrelated orders deploy had gone out 3 minutes earlier. The team rolled it back and spent 25 minutes investigating it before looking at payments' own logs.

## Timeline (UTC)
- 15:01 Deploy `orders v1.12.3`: "Add request_id to error response bodies".
- 15:04 orders errors: `upstream payments returned 504 for POST http://payments:8000/charge`.
- 15:05 `HighErrorRate` (orders, gateway), `UpstreamTimeouts` (payments → payment-provider).
- 15:08 orders rolled back. **No effect.**
- 15:30 payments logs reviewed: `upstream payment-provider timed out after 2.0s`.
- 15:35 Provider status page confirmed partial outage.
- 15:52 Provider recovered.

## Root cause
External provider outage. The orders deploy was a coincidence: its diff only touched error formatting.

## Lessons
- **Recency is not causation.** Check whether a deploy's diff could plausibly cause the error signature, and whether the deployed service is the origin or only a pass-through.
- orders errors said `upstream payments returned 504`. That says orders was a messenger, not the cause.
- A rollback that changes nothing should immediately redirect the investigation.

## Action items
- Incident template asks "does the deploy diff explain the error message?" (done).
