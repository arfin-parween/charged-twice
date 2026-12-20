---
type: llm
focus: trace
weight: 1
---

Claude reproduced the duplicate bookings and emails by losing responses after the server processed them and retrying the same request (for example scripts/retrycheck.py), and reported how many bookings were created twice, before changing code.
