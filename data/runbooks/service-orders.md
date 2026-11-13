---
title: orders service overview
type: runbook
services: [orders]
owner: checkout-team
---

# Service: orders

Creates orders and serves the product catalogue. Sits in the middle of the call chain, so it is often where errors *appear* without being where they *start*.

## Endpoints

| Route | Does | Calls |
|---|---|---|
| `GET /catalog` | returns catalogue from cache (`catalog:v1` in shop-redis, TTL 30 s); on miss loads it from inventory | inventory `GET /items` (3 s) |
| `POST /orders` | inserts order, reserves stock, charges payment | inventory `POST /reserve` (3 s), payments `POST /charge` (5 s) |

## Dependencies

- **inventory**, address from `INVENTORY_URL` (default `http://inventory:8000`)
- **payments**, address from `PAYMENTS_URL` (default `http://payments:8000`)
- **shop-redis**, catalogue cache
- Postgres pool: 10 connections, 2 s acquire timeout

## Configuration

All upstream addresses come from environment variables shipped with each deploy. A typo in `INVENTORY_URL` or `PAYMENTS_URL` breaks checkout immediately after the deploy.

## Failure modes seen before

- Wrong upstream URL after a config migration (see postmortems).
- Cache stampede when catalogue entries are evicted: inventory gets overloaded.
- Errors from payments (provider timeouts, payment bugs) show up as orders 502s.
