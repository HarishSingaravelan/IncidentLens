---
id: PM-2026-012
title: Checkout broken by inventory hostname rename in orders
date: 2026-04-02
services: [orders, gateway, inventory]
severity: SEV-2
duration_minutes: 26
category: bad_config_deploy
---

# PM-2026-012: Checkout broken by inventory hostname rename in orders

## Summary
After a service-discovery migration, orders pointed `INVENTORY_URL` at `http://inventory.internal:8000`, a name that only existed in the new environment. Checkout failed for 26 minutes. The product page kept working for about 30 seconds, then also failed once the catalogue cache expired.

## Timeline (UTC)
- 13:14 Deploy `orders v1.24.0`: "Use new internal DNS names for upstreams".
- 13:14 `POST /orders` errors: `cannot connect to upstream inventory ... Name or service not known`.
- 13:15 `/catalog` still served from cache.
- 13:15 Cache expires; `GET /catalog` starts failing too.
- 13:16 `UpstreamConnectionErrors` (orders → inventory), `HighErrorRate` (orders, gateway).
- 13:20 The inventory team was paged because inventory appeared in the alert. inventory was healthy and idle.
- 13:38 orders rolled back; recovered at 13:40.

## Root cause
The DNS migration was rolled out per environment; the demo environment did not have the `.internal` zone yet.

## Lessons
- The staggered failure (checkout first, browsing ~30 s later) is the signature of a bad inventory URL in orders, because of the 30 s catalogue cache.
- Paging the owner of the *callee* wasted 18 minutes. The caller had just deployed.

## Action items
- Alert routing: page the caller's team for UpstreamConnectionErrors (done).
- Readiness check resolves upstream hostnames (done after PM-2025-022, but not enforced in orders: now enforced).
