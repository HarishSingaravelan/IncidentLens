---
id: PM-2026-020
title: Random container restarts from host memory pressure
date: 2026-07-30
services: [gateway, orders, payments, inventory]
severity: SEV-2
duration_minutes: 66
category: host_resource_exhaustion
---

# PM-2026-020: Random container restarts from host memory pressure

## Summary
A new monitoring agent on the host used 3 GB of memory. The host ran out, and the kernel OOM killer picked containers seemingly at random (orders, payments and gateway each restarted once or twice) over an hour.

## How this differs from a service memory leak
- Restarts across **multiple** services, each with flat memory before being killed.
- `docker inspect` showed `OOMKilled=true`, but none of the containers was near its own limit. The host was out of memory, not the container.

## Action items
- Memory limits on agents (done).
- Host memory alert (done).
