---
id: PM-2025-042
title: Login failures from clock skew invalidating tokens
date: 2025-11-18
services: [gateway]
severity: SEV-3
duration_minutes: 50
category: clock_skew
---

# PM-2025-042: Login failures from clock skew

## Summary
NTP stopped syncing on one gateway host after a firewall change. Its clock drifted 4 minutes ahead, so tokens it issued were "not yet valid" for other hosts. About a third of logins failed with 401.

## Signals
- Errors were 401s, not 5xx, so `HighErrorRate` did not fire. Customer reports found it.
- Only requests routed through one replica failed.

## Action items
- Alert on NTP offset (done).
- Token validation allows 60 s leeway (done).
