---
id: PM-2026-001
title: Orders table locked by migration during peak traffic
date: 2026-01-08
services: [orders, gateway]
severity: SEV-2
duration_minutes: 17
category: migration_lock
---

# PM-2026-001: Orders table locked by a migration

## Summary
`ALTER TABLE orders ADD COLUMN ... DEFAULT now()` took an ACCESS EXCLUSIVE lock and rewrote the table during peak traffic. Every order insert blocked. The orders pool filled with connections waiting on the lock, and checkout failed for 17 minutes.

## How it looked
- Similar to a connection leak: `DBPoolSaturated` on orders, `QueuePool limit ... reached` errors.
- **Difference:** Postgres showed sessions in state `active` waiting on a lock (`wait_event_type = Lock`), not `idle in transaction`. Everything recovered the moment the migration finished, without a restart.

## Action items
- Migrations that rewrite tables run off-peak, with `lock_timeout` set (done).
- Use `ADD COLUMN` without volatile defaults, then backfill (done).
