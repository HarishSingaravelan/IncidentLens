---
title: UpstreamTimeouts
type: runbook
alert: UpstreamTimeouts
services: [gateway, orders, payments]
owner: platform-oncall
---

# UpstreamTimeouts

Fires when a service sees more than 0.1 timeouts per second calling a dependency (`upstream` label), sustained for 30 seconds.

## Timeouts per call

| Caller → upstream | Timeout |
|---|---|
| gateway → orders (`/catalog`) | 5 s |
| gateway → orders (`/orders`) | 8 s |
| orders → inventory | 3 s |
| orders → payments | 5 s |
| payments → payment-provider (external) | 2 s |

## Triage

1. **Read the `upstream` label.** It names the slow dependency. `upstream=payment-provider` is an **external** dependency we don't operate; see [payment-provider-outage](payment-provider-outage.md).
2. **Is the upstream slow, or the network?** Check the upstream's own p95 latency. If the upstream reports fast responses but callers time out, suspect the network or connection pool of the caller.
3. **Cascade check.** Timeouts at orders → payments may be caused by payments itself timing out on the provider (2 s provider timeout plus DB work). Follow the chain to the deepest timeout.
4. **Recent changes:** deploys to the upstream, or to the caller if the caller's timeout value changed.

## Log signatures

```
upstream payment-provider timed out after 2.0s (POST https://api.payprovider.example/v1/charges)
upstream inventory timed out after 3.0s (GET http://inventory:8000/items)
```

## Mitigation

- Internal upstream slow: see [high-latency](high-latency.md) for that service.
- External provider: we can't fix it. Check the provider status page, then decide whether to fail checkouts fast or queue payments for retry.
- Do **not** raise timeouts during an incident. It ties up more worker capacity and makes the cascade worse.
