---
title: UpstreamConnectionErrors
type: runbook
alert: UpstreamConnectionErrors
services: [gateway, orders]
owner: platform-oncall
---

# UpstreamConnectionErrors

Fires when a service cannot open TCP connections to a dependency at more than 0.1 failures per second for 30 seconds.

## What it means

Connection errors are different from timeouts: the request never reached the upstream. The causes are almost always one of:

1. **Wrong address**: the caller's config points to a hostname or port that doesn't exist. Signature: `Name or service not known`, `nodename nor servname provided`, `Temporary failure in name resolution`.
2. **Wrong port, or upstream down**: the host resolves but nothing accepts the connection. Signature: `Connection refused` / `All connection attempts failed`. A [service-down](service-down.md) alert usually fires too.
3. **Network or DNS failure** affecting many services at once.

## Triage

1. Read the full error in the caller's logs:
   ```
   {service="orders", level="error"} |= "cannot connect to upstream"
   ```
   The message includes the URL the caller tried. **Compare that URL with the expected address** (`http://inventory:8000`, `http://payments:8000`, `http://orders:8000`).
2. If the hostname is wrong: check the caller's most recent deploy. Config changes (`*_URL` environment variables) ship with deploys.
3. If the hostname is right: is the upstream up (`up{service="..."}`)? Did it just restart?

## Notes

- orders caches the catalogue for 30 s, so `/products` keeps working briefly after orders loses inventory. `/checkout` (which always calls inventory `/reserve`) fails immediately. "Checkout broken, browse fine for a minute" is the typical shape of a bad inventory URL in orders.

## Mitigation

- Bad config from a deploy: roll back ([rollback-deploy](rollback-deploy.md)). This is the fastest fix and needs no investigation.
- Upstream down: see [service-down](service-down.md) / [crash-looping](crash-looping.md).
