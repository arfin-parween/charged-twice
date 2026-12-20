---
tags: [skill-creator]
max_turns: 40
timeout_seconds: 1800
allowed_tools: [Read, Glob, Grep, Skill, Write, Edit, Bash]
---

add a POST /webhooks/payments endpoint to shop.py. the payment provider posts {"id": "evt_...", "type": "payment.succeeded", "order_id": 123, "amount": 4999}. on that we mark the order paid, email the receipt (insert into emails) and give the customer 1 loyalty point per 100 cents. their docs say they retry any delivery that doesn't get a 2xx within 5 seconds, for up to 3 days

Input files: shop.py
