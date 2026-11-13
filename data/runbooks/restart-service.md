---
title: Restarting a service
type: runbook
services: [gateway, orders, payments, inventory]
owner: platform-oncall
---

# Procedure: restarting a service

```bash
docker compose -f docker-compose.yml -f docker-compose.victim.yml restart <service>
```

## When a restart helps

- **Leaked resources** (DB connections stuck in transactions, file handles): a restart releases them immediately. It is a mitigation, not a fix. The leak resumes at the same rate.
- **Wedged process** (health checks failing, no logs).

## When a restart does not help

- Bad config or a buggy deploy: the same code comes back. Roll back instead.
- A failing dependency: the restarted service fails the same way, and you add cold-start errors.
- Memory leak: buys a few minutes at most.

## Side effects

- In-flight requests fail; expect a short error spike on callers.
- In-memory state is lost (gateway caches, in-process counters).
- A restart counts toward `ServiceCrashLooping` (more than one restart in 5 minutes).
