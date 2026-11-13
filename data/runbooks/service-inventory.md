---
title: inventory service overview
type: runbook
services: [inventory]
owner: catalog-team
---

# Service: inventory

Owns the product catalogue and stock levels. Leaf service: it calls nothing else.

## Endpoints

| Route | Cost | Notes |
|---|---|---|
| `GET /items` | **400–700 ms** (unindexed scan) | only called by orders on a catalogue cache miss |
| `POST /reserve` | 5–20 ms | called on every checkout |

## Capacity

- Postgres pool: **5 connections**, 2 s acquire timeout.
- `/items` can sustain only about 8–9 requests/s (5 connections ÷ ~0.55 s) before the pool saturates. It relies on the orders cache absorbing product page traffic.

## Failure modes seen before

- Overload from cache stampedes in orders. inventory alerts fire, but the cause is upstream.
- Slow queries / host contention making every endpoint slow, which cascades to orders and gateway.

## Ownership note

When inventory alerts fire, check `CacheHitRateLow` on orders **before** paging the catalog team.
