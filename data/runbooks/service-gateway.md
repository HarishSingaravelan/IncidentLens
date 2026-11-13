---
title: gateway service overview
type: runbook
services: [gateway]
owner: storefront-team
---

# Service: gateway

Public edge of the shop. Stateless: it forwards requests to orders and holds no data.

## Endpoints

| Route | Calls | Timeout |
|---|---|---|
| `GET /products` | orders `GET /catalog` | 5 s |
| `POST /checkout` | orders `POST /orders` | 8 s |

## Dependencies

- **orders** (only dependency). Every gateway error that isn't a gateway bug is an orders problem or something below it.

## Resources

- Container memory limit **256 MiB** (kernel OOM-kills above it). Normal RSS is 60–80 MiB.
- Logs runtime memory stats every 10 s; warns above 70% of the limit.

## Feature flags

| Flag | Default | Notes |
|---|---|---|
| `FEATURE_RESPONSE_CACHE` | false | in-process memoisation of rendered product pages |

## Failure modes seen before

- Memory growth after adding in-process caches (see postmortems).
- 5xx and latency are usually inherited from orders. Check orders first.
