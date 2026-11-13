---
id: PM-2026-005
title: False HighErrorRate pages after metrics relabel change
date: 2026-02-03
services: [observability]
severity: SEV-4
duration_minutes: 120
category: false_positive
---

# PM-2026-005: False HighErrorRate pages after metrics relabel change

## Summary
A Prometheus relabel change accidentally dropped the `status="200"` series for payments. The error-ratio query then divided 5xx by a much smaller total, so HighErrorRate fired at "80%" while real errors were under 0.1%.

## Signals
- No customer impact, no matching error logs, and other services unaffected.
- The ratio jumped at the exact minute of the Prometheus config reload.

## Lessons
When an alert fires with no matching error logs, suspect the monitoring itself.

## Action items
- Unit tests for alert rules with `promtool test rules` (done).
