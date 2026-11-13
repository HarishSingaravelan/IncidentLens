---
id: PM-2025-029
title: Checkout slowdown from flash sale traffic exceeding capacity
date: 2025-08-29
services: [gateway, orders, inventory, payments]
severity: SEV-2
duration_minutes: 35
category: capacity
---

# PM-2025-029: Checkout slowdown during flash sale

## Summary
Marketing launched a flash sale without notice. Traffic rose 8× in two minutes. orders and inventory pools saturated from genuine load, and p95 latency reached 6 s.

## Signals
- Request rate at the gateway jumped sharply. That was the key difference from leak incidents, where traffic is flat.
- Pools saturated in proportion to traffic and drained as soon as traffic fell.
- No deploys, no new exception types.

## Mitigation
Scaled orders and inventory to 3 replicas; enabled gateway rate limiting for `/products`.

## Action items
- Launch calendar shared with on-call (process).
- Autoscaling on request rate (backlog).
