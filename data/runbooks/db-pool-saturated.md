---
title: DBPoolSaturated
type: runbook
alert: DBPoolSaturated
services: [orders, payments, inventory]
owner: platform-oncall
---

# DBPoolSaturated

Fires when more than 90% of a service's database connections are checked out for 30 seconds. Pool sizes: orders 10, payments 8, inventory 5. Acquire timeout is 2 s in all services.

## Symptoms

- Requests block waiting for a connection, then fail with:
  `sqlalchemy.exc.TimeoutError: QueuePool limit of size N overflow 0 reached, connection timed out, timeout 2.00`
- p95 latency for the service jumps to about 2 s (the acquire timeout).
- Callers see `upstream <service> returned 500`.

## Two very different causes

**1. Connections are leaking (held and never returned).**
- `db_pool_in_use` climbs steadily and stays at the maximum even when traffic is flat.
- Logs contain `slow query still running` warnings for transactions open for many seconds. These are connections stuck in a transaction that is never committed or rolled back (Postgres would show them as `idle in transaction`).
- Typical trigger: a code path that opens a transaction and returns early on an exception without releasing it, often introduced by a recent deploy.

**2. The pool is too small for the load.**
- `db_pool_in_use` tracks request rate and falls when traffic falls.
- No long-running transaction warnings, but query latency or request volume went up (e.g. cache failure upstream sending extra reads, see [cache-hit-rate-low](cache-hit-rate-low.md)).

## Triage

1. Graph `db_pool_in_use{service="..."}` against `rate(http_requests_total{service="..."}[1m])`. Flat traffic with a rising pool means a leak.
2. Search logs for `slow query still running` and note the SQL statement: it identifies the leaking code path.
3. Check deploys to the service in the last few hours.

## Mitigation

- **Leak:** restarting the service releases the stuck connections and buys time, but the pool will fill again. Roll back the offending deploy ([rollback-deploy](rollback-deploy.md)) or disable the code path.
- **Load:** fix the upstream cause of extra load first. Raising the pool size is a last resort, because Postgres `max_connections` is shared by every service.
