---
id: PM-2026-014
title: Orders latency from synchronous debug logging left enabled
date: 2026-04-29
services: [orders]
severity: SEV-3
duration_minutes: 44
category: buggy_deploy
---

# PM-2026-014: Orders latency from debug logging left on

## Summary
A deploy shipped with `LOG_LEVEL=DEBUG`, logging full request and response bodies synchronously. orders p95 rose from 80 ms to 1.4 s, and log volume grew 40×.

## Signals
- Latency only in orders. Its dependencies were fast.
- Log line rate jumped at deploy time; CPU in orders up 3×.

## Action items
- Production config validation rejects DEBUG (done).
- Async log handler (done).
