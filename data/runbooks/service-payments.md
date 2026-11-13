---
title: payments service overview
type: runbook
services: [payments]
owner: payments-team
---

# Service: payments

Charges orders through an external payment provider and records payments in Postgres.

## Endpoint

`POST /charge` with `{order_id, amount, currency}`:
1. Converts the amount to USD using the FX table (`USD`, `EUR`, `GBP`, `INR` are supported).
2. Inserts a `pending` payment row.
3. Calls the provider: `POST https://api.payprovider.example/v1/charges` with a **2 s timeout**. Normal latency is 50–150 ms.
4. Marks the payment `captured`.

## Dependencies

- **payment-provider** (external, operated by a third party). Status page: https://status.payprovider.example
- Postgres pool: **8 connections**, 2 s acquire timeout.

## Feature flags

| Flag | Default | Notes |
|---|---|---|
| `FEATURE_FAST_CURRENCY_CONVERSION` | false | uses a precomputed FX table from a provider snapshot instead of the static table |

## Traffic mix

Currency mix of checkouts: USD ~50%, EUR ~25%, GBP ~15%, INR ~10%. An error rate that stays at a fixed fraction (for example ~25%) usually means one currency is broken.

## Failure modes seen before

- Provider outages and slowness (timeouts, 504s).
- Connection pool exhaustion from transactions not being closed on error paths.
- FX/currency handling bugs after deploys.
