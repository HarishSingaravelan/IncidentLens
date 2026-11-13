---
id: PM-2026-018
title: EUR charges failing after FX table regenerated from provider snapshot
date: 2026-06-23
services: [payments, orders, gateway]
severity: SEV-2
duration_minutes: 31
category: buggy_deploy
---

# PM-2026-018: EUR charges failing after FX table regenerated from provider snapshot

## Summary
The weekly regenerated FX table shipped without `EUR` because the provider's snapshot file renamed it to `EUR_SEPA`. Every EUR charge failed with a `KeyError` for 31 minutes, about 25% of all checkouts.

## Timeline (UTC)
- 07:00 Automated deploy of payments with the refreshed FX table.
- 07:01 payments logs: `unhandled exception` / `KeyError: 'EUR'` in `convert_to_usd`.
- 07:02 `HighErrorRate` fires for payments (~25% 5xx), orders, gateway.
- 07:15 Correlated with deploy; table diff shows EUR removed.
- 07:31 Previous table restored.

## Lessons
- Generated config is still code: diff it like code.
- Error rate pinned at the share of one currency → a currency-specific bug.

## Action items
- Validation step: FX table must contain every supported currency (done).
