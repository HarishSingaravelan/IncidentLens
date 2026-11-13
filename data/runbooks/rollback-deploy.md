---
title: Rolling back a deploy
type: runbook
services: [gateway, orders, payments, inventory]
owner: platform-oncall
---

# Procedure: rolling back a deploy

**Rule of thumb:** if an incident starts within ~15 minutes of a deploy to the affected service (or a direct dependency), roll back first and investigate after. A rollback is cheap and reversible; a long investigation during an outage is not.

## How

```bash
python victim/deploy.py <service> --variant rollback
```

This restores the previous configuration and flags, recreates the container, and records the rollback as a deploy so it shows up on the incident timeline.

## Before you roll back

- **Is the deploy really related?** A deploy to a service that isn't in the failing call path is a coincidence. A deploy whose diff only touches logging, typing or docs is rarely the cause of a 5xx spike. Don't let a recent deploy anchor the investigation if the errors point elsewhere (e.g. an external provider timing out).
- Note the deploy SHA and the time of the first error for the postmortem.

## After

- Confirm the error rate returns to baseline within 2–3 minutes.
- If it doesn't, the deploy wasn't the cause. Keep investigating.
