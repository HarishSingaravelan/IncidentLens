---
id: PM-2025-031
title: Payments pool drained by provider webhook retries
date: 2025-09-03
services: [payments]
severity: SEV-2
duration_minutes: 33
category: db_pool_exhaustion
---

# PM-2025-031: Payments pool drained by provider webhook retries

## Summary
`QueuePool limit of size 8 overflow 0 reached, connection timed out` errors in payments caused checkout failures for 33 minutes. Connections were held by stuck transactions from the payment-provider webhook handler.

## Timeline (UTC)
- 03:12 Provider starts re-sending a backlog of `charge.updated` webhooks after their own incident.
- 03:15 payments pool at 100%, p95 latency at 2 s (acquire timeout).
- 03:16 `DBPoolSaturated` and `HighErrorRate` (payments) page on-call.
- 03:30 Identified long-running `SELECT ... FOR UPDATE` on the payments table from the webhook handler.
- 03:45 Webhook endpoint temporarily disabled; restart; recovery.

## Root cause
The webhook handler took a row lock with `SELECT ... FOR UPDATE` and then made an HTTP call back to the provider **inside the transaction**. During the retry storm the provider was slow, so transactions stayed open for 20+ seconds each, holding connections. This was not a classic leak: connections were eventually returned, but far too slowly.

## Lessons
- Never do network I/O inside a DB transaction.
- The leak-vs-load check from the runbook was ambiguous here: traffic to the webhook endpoint had spiked (load), but each request also held its connection for abnormally long.

## Action items
- Move provider calls outside the transaction (done).
- Statement and idle-in-transaction timeouts on the payments DB role (done).
