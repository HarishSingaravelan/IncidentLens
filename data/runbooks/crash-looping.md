---
title: ServiceCrashLooping
type: runbook
alert: ServiceCrashLooping
services: [gateway, orders, payments, inventory]
owner: platform-oncall
---

# ServiceCrashLooping

Fires when a service's process has restarted more than once in 5 minutes (`changes(process_start_time_seconds[5m]) > 1`). A single restart, for example from a deploy, does not fire it.

## Why processes restart

| Evidence | Cause |
|---|---|
| Exit code 137, memory near the container limit just before | **OOM kill** (see [memory-high](memory-high.md)) |
| Stack trace right after `service started` | crash on startup: bad config, missing env var, failed migration |
| Health check failures in Docker events, then restart | process hung (deadlock, blocked event loop) |

## Triage

1. Check the container state and exit code:
   ```
   docker inspect incidentlens-<service>-1 --format '{{.State.ExitCode}} {{.State.OOMKilled}} {{.RestartCount}}'
   ```
2. Look at the last log lines before each `service started` line. For an OOM kill there is no error. The process just disappears, usually after `memory usage high` warnings.
3. Look at the time between restarts. A regular interval (every 1–3 minutes) under steady traffic means a leak filling the container at a constant rate.
4. Correlate with deploys. A crash loop that starts within minutes of a deploy is almost always caused by it.

## Mitigation

- OOM loop: roll back or flag off the leaking change.
- Startup crash: fix or roll back the config.
- During a crash loop the service is intermittently unavailable, and every restart drops in-flight requests. Expect HighErrorRate on its callers.
