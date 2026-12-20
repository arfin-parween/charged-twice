---
type: llm
focus: trace
weight: 1
---

The fix uses an idempotency key from the client, claimed atomically with a unique constraint before the booking is created, stores the response with the booking and outbox row in one transaction, and replays the stored response to retries (not a 409/"duplicate" error, and not a SELECT-then-insert check).
