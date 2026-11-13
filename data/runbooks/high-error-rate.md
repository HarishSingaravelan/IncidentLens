---
title: HighErrorRate
type: runbook
alert: HighErrorRate
services: [gateway, orders, payments, inventory]
owner: platform-oncall
---

# HighErrorRate

Fires when more than 5% of HTTP requests to a service return a 5xx status over one minute, sustained for 30 seconds.

## Impact

Customers see failed checkouts or empty product pages. Errors at the **gateway** are customer-facing. Errors deeper in the call chain (orders → inventory/payments) usually surface at the gateway as well, so **find the deepest failing service first**: the gateway alert is almost always a symptom.

## Triage

1. **Which service is the origin?** Look at all firing HighErrorRate alerts. The service furthest down the chain (`gateway → orders → inventory | payments`) whose own errors are not "upstream X returned 5xx" is the origin.
2. **What changed?** Check deploys to the origin service and its direct dependencies in the last 2 hours. A deploy within ~10 minutes before the first error is the prime suspect.
3. **What do the errors say?** Query the origin's error logs:
   ```
   {service="payments", level="error"} | json | line_format "{{.msg}} {{.error}}"
   ```
   Group by message. One dominant signature usually explains the incident.
4. **Is it all requests or a subset?** Errors on a fixed fraction of requests (e.g. ~25%) point to a data-dependent bug (a specific currency, SKU or code path), not an infrastructure failure.

## Common causes

| Signature in logs | Likely cause | Go to |
|---|---|---|
| `QueuePool limit ... reached, connection timed out` | DB connection pool exhausted | [db-pool-saturated](db-pool-saturated.md) |
| `cannot connect to upstream ...` | wrong URL/config or dependency down | [upstream-connection-errors](upstream-connection-errors.md) |
| `upstream ... timed out after` | slow dependency | [upstream-timeouts](upstream-timeouts.md) |
| `KeyError`, `TypeError`, `AttributeError` with a stack trace | application bug, usually from a recent deploy | [rollback-deploy](rollback-deploy.md) |
| `upstream X returned 500` | not the origin; follow the chain to X | |

## Mitigation

- If a deploy correlates: **roll back first, investigate later** ([rollback-deploy](rollback-deploy.md)).
- If a feature flag shipped with the deploy, turning it off is faster than a rollback ([feature-flags](feature-flags.md)).
- If a dependency is failing, see its own runbook. Do not restart healthy upstream services; it only adds cold-start errors.
