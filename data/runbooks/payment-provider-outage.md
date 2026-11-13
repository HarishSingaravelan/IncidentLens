---
title: Payment provider outage
type: runbook
services: [payments]
owner: payments-team
---

# Procedure: payment provider outage

The payment provider (`api.payprovider.example`) is a third-party dependency. When it is slow or down, payments times out after 2 s on every charge and checkout fails. Product browsing is unaffected.

## Recognise it

- `UpstreamTimeouts` with `upstream="payment-provider"` on payments.
- payments logs: `upstream payment-provider timed out after 2.0s (POST https://api.payprovider.example/v1/charges)`
- payments p95 latency sits at about 2 s; orders shows `upstream payments returned 504` / `502`.
- **No** DB pool saturation and **no** new exception types in payments. That distinguishes it from a payments bug.
- Usually independent of our deploys. If a deploy happened around the same time, check whether it touched the provider client before blaming it.

## Actions

1. Check https://status.payprovider.example and the provider's incident channel.
2. Post a customer-facing status update: "Checkout temporarily unavailable".
3. If the outage lasts more than 15 minutes, consider enabling queued payments (accept the order, charge later) after approval from the payments team lead.
4. Do **not** retry charges aggressively; that risks double charges once the provider recovers.

## Afterwards

Ask the provider for an incident report and record the duration for SLA credits.
