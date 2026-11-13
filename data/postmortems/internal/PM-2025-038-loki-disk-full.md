---
id: PM-2025-038
title: Logs missing for six hours after Loki volume filled
date: 2025-10-21
services: [observability]
severity: SEV-3
duration_minutes: 360
category: observability_outage
---

# PM-2025-038: Logs missing after Loki volume filled

## Summary
Loki's disk filled because retention was disabled after an upgrade. Log ingestion silently failed for six hours. The shop itself was unaffected, but an unrelated payments incident during that window was much harder to debug.

## Signals
- Log shipper (Alloy) logs: `error sending batch ... 500 ... no space left on device`.
- Loki queries returned nothing for recent time ranges.

## Action items
- Alert on Loki ingestion errors and disk usage (done).
- Retention enabled and verified after each upgrade (done).
