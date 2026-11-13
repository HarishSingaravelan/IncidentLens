---
id: PM-2026-003
title: Orders memory growth from in-process idempotency key store
date: 2026-01-22
services: [orders]
severity: SEV-3
duration_minutes: 180
category: memory_leak
---

# PM-2026-003: Orders memory growth from in-process idempotency key store

## Summary
A deploy added idempotency for `POST /orders` by storing every key in a module-level dict, never evicted. orders memory grew about 40 MiB/hour. It had no memory limit at the time, so it slowly degraded the host for three hours before alerting.

## Timeline (UTC)
- 09:00 Deploy `orders v1.21.0`: "Deduplicate retried order submissions".
- 12:00 Host memory alert; orders RSS at 300 MiB and rising.
- 12:20 Root cause found in diff; rolled back.

## Root cause
`_seen_keys: dict[str, OrderResult] = {}` at module level with no TTL or size bound. Idempotency state must live in Redis/Postgres with an expiry, not in process memory.

## Lessons
- Memory leaks in our services almost always come from **in-process caches or registries added by a deploy**. Diffs mentioning "cache", "memoise", "dedupe" or "registry" deserve extra scrutiny.
- Without a container memory limit the leak was slow and silent. With one (as gateway has) it would have been a fast OOM loop.

## Action items
- Memory limits on all services (done).
- Idempotency keys moved to Redis with 24 h TTL (done).
