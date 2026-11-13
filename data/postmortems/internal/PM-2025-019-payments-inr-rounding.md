---
id: PM-2025-019
title: INR checkouts failing after payments rounding change
date: 2025-07-08
services: [payments]
severity: SEV-3
duration_minutes: 95
category: buggy_deploy
---

# PM-2025-019: INR checkouts failing after payments rounding change

## Summary
A payments deploy changed amount rounding to use the currency's minor-unit table. INR was missing from that table, so every INR charge raised `KeyError: 'INR'`. About 10% of checkouts (the INR share) failed for 95 minutes. The error rate stayed under the 5% alert threshold for most of the incident, so it was found from customer complaints.

## Timeline (UTC)
- 10:15 Deploy `payments v1.8.0`: "Round amounts by currency minor units".
- 10:16 First `KeyError: 'INR'` in payments logs (stack trace in `round_minor_units`).
- 11:30 Support escalates "Indian customers cannot pay".
- 11:41 Rolled back.
- 11:50 Recovered.

## Root cause
Lookup table built from a list of "major" currencies; INR was overlooked. Unit tests only covered USD and EUR.

## Lessons
- A **stable error fraction** matching one currency's traffic share points to a data-dependent bug.
- Exceptions like `KeyError` / `InvalidOperation` with a stack trace in currency code, right after a deploy that touched currency handling, are diagnostic on their own.

## Action items
- Property-based tests across every supported currency (done).
- Per-currency checkout success metric (done).
