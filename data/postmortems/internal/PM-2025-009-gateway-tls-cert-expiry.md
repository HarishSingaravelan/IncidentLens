---
id: PM-2025-009
title: Shop unreachable after TLS certificate expired on the edge
date: 2025-04-28
services: [gateway]
severity: SEV-1
duration_minutes: 43
category: tls_certificate_expiry
---

# PM-2025-009: Shop unreachable after TLS certificate expired

## Summary
The public TLS certificate for the shop expired at 00:00 UTC. Browsers refused to connect for 43 minutes. Internally everything looked healthy: gateway's error rate was *zero*, because no requests reached it.

## Timeline (UTC)
- 00:00 Certificate expires; auto-renewal had been failing silently for 3 weeks (DNS challenge credentials rotated).
- 00:12 Synthetic check from outside fails; on-call paged.
- 00:20 Internal dashboards normal; traffic graph drops to ~0.
- 00:31 `openssl s_client` shows the expired certificate.
- 00:43 Certificate renewed manually.

## Lessons
- A traffic **drop to zero** with no errors is an edge/network problem, not an application problem.
- Monitor certificate expiry days, not just renewal job success.

## Action items
- Alert at 14 and 7 days before expiry (done).
