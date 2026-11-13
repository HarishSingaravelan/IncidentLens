---
id: PM-2025-021
title: Two-minute write outage during Postgres primary failover
date: 2025-07-15
services: [orders, payments, inventory]
severity: SEV-3
duration_minutes: 4
category: database_failover
---

# PM-2025-021: Write outage during Postgres primary failover

## Summary
The managed Postgres primary failed a health check and failed over to the standby. For about 2 minutes all writes failed with `could not connect to server` / `terminating connection due to administrator command`, then the pools reconnected.

## Signals
- All DB-using services errored at the same instant, with connection errors (not pool timeouts).
- The pool metric dropped to 0 in use, then recovered: the opposite of a leak.

## Action items
- `pool_pre_ping` enabled on all services (done).
- Shorter DNS TTL for the DB endpoint (done).
