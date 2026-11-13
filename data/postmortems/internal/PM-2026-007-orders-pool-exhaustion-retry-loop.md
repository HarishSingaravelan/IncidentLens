---
id: PM-2026-007
title: Orders connection pool exhausted by retry loop holding transactions
date: 2026-02-19
services: [orders, gateway]
severity: SEV-2
duration_minutes: 22
category: db_pool_exhaustion
---

# PM-2026-007: Orders connection pool exhausted by retry loop

## Summary
orders exhausted its 10-connection pool for 22 minutes. New orders failed with pool timeouts. Root cause: a retry decorator wrapped the whole "create order" function, including its transaction, so every retry kept the original transaction open while sleeping.

## Timeline (UTC)
- 11:40 Deploy `orders v1.18.0` adds `@retry(attempts=5, backoff=2s)` around order creation to smooth over inventory blips.
- 11:52 Brief inventory slowness causes reservation calls to retry.
- 11:53 `DBPoolSaturated` (orders), then `HighErrorRate` on orders and gateway.
- 12:05 Thread dumps show coroutines sleeping inside the retry with a connection checked out.
- 12:14 Rolled back to v1.17.2; recovery.

## Root cause
Retries with backoff ran while the transaction was open. Each in-flight order held a connection for up to ~30 s. The trigger (inventory slowness) was minor; the deploy turned it into an outage.

## Detection notes
- The first page was HighLatencyP95 on inventory, which pointed us at the wrong service for 8 minutes.
- `db_pool_wait_seconds` for orders was the most direct signal.

## Action items
- Retries only around idempotent HTTP calls, never around transactions (done).
- Code review checklist item for retry scope (done).
