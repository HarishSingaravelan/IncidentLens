---
id: PM-2025-014
title: Checkout failures from payments connection pool exhaustion (refund path)
date: 2025-06-11
services: [payments, orders, gateway]
severity: SEV-2
duration_minutes: 47
category: db_pool_exhaustion
---

# PM-2025-014: Checkout failures from payments connection pool exhaustion

## Summary
For 47 minutes about 60% of checkouts failed. payments could not get database connections: every slot in its pool was held by transactions that had been opened and never committed.

## Impact
~3,100 failed checkouts. Product browsing was unaffected.

## Timeline (UTC)
- 14:02 Partial refunds feature enabled for support agents.
- 14:09 `DBPoolSaturated` fires for payments (8/8 connections in use).
- 14:10 `HighErrorRate` on payments, orders and gateway.
- 14:18 On-call restarts payments; errors stop.
- 14:26 Errors return; the pool climbs back to 8/8 within six minutes.
- 14:41 Logs show `slow query still running` for `UPDATE payments SET refunded_amount ...` transactions open for minutes.
- 14:49 Partial refunds disabled; payments restarted; recovery.

## Root cause
The partial-refund handler opened a transaction, then raised on validation failure (refund amount > captured amount) **before** the `commit/rollback` block. The exception was caught higher up, but the connection was never returned. Each invalid refund attempt leaked one connection. Support agents retrying failed refunds drained the pool.

## What went well / badly
- The restart bought time but misled us into thinking the incident was over.
- The pool metric clearly showed a staircase pattern with flat traffic: a classic leak, recognised late.

## Action items
- Use the session context manager everywhere; lint rule against manual `begin()` (done).
- Alert on transactions open longer than 30 s (done).
- Add a runbook section distinguishing leak vs load (done).
