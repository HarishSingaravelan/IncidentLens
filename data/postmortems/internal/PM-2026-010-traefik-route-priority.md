---
id: PM-2026-010
title: API requests served the frontend HTML after router priority change
date: 2026-03-19
services: [gateway, edge]
severity: SEV-2
duration_minutes: 21
category: edge_routing
---

# PM-2026-010: API requests served frontend HTML after a router priority change

## Summary
An edge router config change set an explicit priority on the frontend catch-all route that was higher than the `/api` route. API calls received `index.html` with status 200. The mobile app crashed parsing HTML as JSON.

## Signals
- No 5xx anywhere, so backend dashboards were green.
- Mobile crash reports spiked; responses had `content-type: text/html`.

## Action items
- Synthetic check asserts the API returns JSON (done).
- Router config reviewed by the platform team (process).
