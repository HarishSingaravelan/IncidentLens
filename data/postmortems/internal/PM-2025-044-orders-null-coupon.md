---
id: PM-2025-044
title: Orders 500s for checkouts without a coupon after promo deploy
date: 2025-12-01
services: [orders, gateway]
severity: SEV-1
duration_minutes: 14
category: buggy_deploy
---

# PM-2025-044: Orders 500s for checkouts without a coupon

## Summary
On Cyber Monday a promotions deploy assumed every order carried a coupon object. Orders without a coupon (about 70%) raised `AttributeError: 'NoneType' object has no attribute 'discount_pct'`.

## Timeline (UTC)
- 08:00 Deploy `orders v1.14.0`: "Cyber Monday promo engine".
- 08:00 `AttributeError` spike in orders logs.
- 08:01 `HighErrorRate` (orders 68%, gateway 51%).
- 08:05 Rolled back.
- 08:14 Recovered after a slow rollout.

## Lessons
- Very high error rate immediately after a deploy, with a new exception type in the deployed service's code: roll back first.
- Fast detection; rollback took longer than it should have because the previous image had been garbage-collected from the registry.

## Action items
- Keep the last 5 images per service (done).
