---
title: Feature flags
type: runbook
services: [gateway, payments]
owner: platform-oncall
---

# Procedure: feature flags

Flags are environment variables shipped with a deploy (`victim/.deploy/<service>.env`). Turning one off is a deploy without the flag, and is equivalent to a rollback when the flag is the only change.

| Service | Flag | What it changes | Risk |
|---|---|---|---|
| gateway | `FEATURE_RESPONSE_CACHE` | in-process memoisation of product pages | memory growth if entries are never evicted |
| payments | `FEATURE_FAST_CURRENCY_CONVERSION` | FX rates from provider snapshot table | missing or renamed currencies raise errors at charge time |

## Disable a flag

```bash
python victim/deploy.py <service> --variant rollback
```

## Guidance

- A new flag enabled in the last hour is a prime suspect for any new error signature in that service.
- Flags that change data handling (currencies, formats) tend to fail on a *subset* of requests. Flags that add caching tend to fail slowly (memory, staleness).
