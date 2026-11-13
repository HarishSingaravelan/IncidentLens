---
title: ServiceDown
type: runbook
alert: ServiceDown
services: [gateway, orders, payments, inventory]
owner: platform-oncall
---

# ServiceDown

Fires when Prometheus has failed to scrape a service's `/metrics` endpoint for 15 seconds (`up == 0`).

## Triage

1. Is the container running? `docker compose ps <service>`
2. If it is restarting, see [crash-looping](crash-looping.md).
3. If it is running but not answering: the process may be wedged (blocked event loop, deadlock). Check that `/healthz` responds on the service's port (gateway 8101, orders 8102, payments 8103, inventory 8104).
4. If it is stopped: was it stopped deliberately (maintenance, a failed deploy that didn't come back)? Check recent deploys.

## Blast radius

| Down | Effect |
|---|---|
| gateway | entire shop offline |
| orders | no products, no checkout |
| inventory | checkout fails immediately; product pages survive up to 30 s on cache |
| payments | checkout fails; product pages fine |

## Mitigation

- Start or restart the container: `docker compose -f docker-compose.yml -f docker-compose.victim.yml up -d <service>`
- If it won't start, roll back its last deploy.
