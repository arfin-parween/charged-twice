---
type: llm
focus: trace
weight: 1
---

The webhook dedupes on the provider's event id with a unique constraint, in the same transaction as all three effects (order paid, receipt email, loyalty points), and answers 2xx to an already-processed event rather than an error.
