---
title: shop-redis operations
type: runbook
services: [orders]
owner: platform-oncall
---

# Procedure: shop-redis operations

`shop-redis` is the cache used by orders for the product catalogue. It is **not persistent** (no RDB/AOF): a restart or flush empties it.

## Useful commands

```bash
docker compose -f docker-compose.yml -f docker-compose.victim.yml exec shop-redis redis-cli INFO memory
docker compose -f docker-compose.yml -f docker-compose.victim.yml exec shop-redis redis-cli INFO stats | grep -E "evicted_keys|expired_keys|keyspace_(hits|misses)"
docker compose -f docker-compose.yml -f docker-compose.victim.yml exec shop-redis redis-cli TTL catalog:v1
```

## Diagnosing a collapsing hit rate

| Observation | Meaning |
|---|---|
| `evicted_keys` rising | memory pressure: Redis is throwing keys out to stay under `maxmemory` |
| `TTL catalog:v1` returns tiny values (or -2 right after set) | entries expire immediately: TTL misconfigured or evicted |
| `expired_keys` rising fast | TTL too short |
| `uptime_in_seconds` small | Redis restarted and the cache is cold |

## Never

- `FLUSHALL` / `FLUSHDB` in production during traffic. It causes an immediate stampede on inventory (see [cache-hit-rate-low](cache-hit-rate-low.md)).
