---
name: charged-twice
description: Make requests safe to retry, so a lost response or a timeout never charges, books, sends or creates something twice. Use when writing or reviewing any endpoint or handler with a side effect that clients, proxies, queues or webhooks can retry - payments, checkout, orders, bookings, transfers, sign-ups, sending emails/SMS/notifications, creating records from a mobile app - and when adding retries, timeouts or Idempotency-Key support; also on "customers were charged twice", "duplicate orders", "the email went out twice", "the webhook was processed twice", or "the app shows an error but the payment went through". Runs requests through a proxy that loses responses after the server did the work, lets the client retry, and counts what happened twice.
---

# charged-twice

The server charges the card, commits, and sends `201`. The response gets lost: the train enters a tunnel, the load balancer times out at 30 s, the user's Wi-Fi switches. The app sees an error and retries, or the user taps Pay again. The server does it all again. Tests never see this, because in tests every response arrives.

The script is `scripts/retrycheck.py` (Python 3.8+, standard library only, any server language).

## Workflow

### 1. List the side effects and who retries

For each endpoint or handler that changes something, write down:

- the **side effect**, including the ones outside your database: card charge, email, SMS, push, webhook to a partner, file upload, a call to another service. Those can't be rolled back with your transaction.
- **who retries**: the mobile app, an HTTP client library with retries, a browser resubmit, the load balancer or API gateway, a queue redelivering a message, a payment provider re-sending a webhook, a cron job rerun after a crash.
- what identifies "the same request": an `Idempotency-Key` header, a client-generated id, the webhook event id, the message id. If there's nothing, the client has to start sending one. Say so, it's a client change.

### 2. Reproduce with a flaky network

You need two small helpers: one that resets the data, and one that prints what the server applied per operation (JSON `{"op id": count}`, e.g. charges per cart). An optional `--check` states the rule in words.

```bash
python scripts/retrycheck.py --url "http://127.0.0.1:{port}/checkout" \
  --json '{"cart": "cart-{i}", "amount": 4999}' --header "Idempotency-Key: {key}" \
  --serve "python app.py --port {port}" --setup "python seed.py" \
  --applied "python applied.py" --op-id "cart-{i}" --check "python check.py" -n 200 --trials 3
```

- First a run on a reliable network with a patient client: this is what tests see, and it must be clean.
- Then the **flaky runs**. The proxy forwards each request, lets the server finish, then loses the response 15% of the time (`--drop`). The client retries the same request with the same body and headers: on drops, on timeouts (`--timeout 1`, so slow requests get a retry while the first is still running), on 429/5xx and on any `Retry-After`. Operations that still failed are sent once more at the end ("the user taps Pay again").
- It reports per run: **applied 2x+**, **told failed, but applied** (the app shows an error, the customer was charged), and **told ok, not applied**. It also shows the attempt history of a few operations (`dropped -> dropped -> 201 (applied 3x)`).

Exit code 1 means something happened twice or the client was lied to. Report it in money or emails: "45 of 200 customers charged twice, $4,900 overcharged per 200 checkouts".

### 3. Fix: claim the key first, replay the answer

The pattern ([references/idempotency.md](references/idempotency.md) has framework versions):

1. The client sends a **unique key per operation**, and the same key on every retry of it. Generate it when the user starts the action, not per HTTP attempt.
2. The server **claims the key before doing any work**: `INSERT INTO idempotency_keys (key, fingerprint, status='processing')` under a UNIQUE/PRIMARY KEY constraint. The insert is atomic. Checking with a SELECT first is not: two retries both see "not there".
3. If the claim fails, look at the row:
   - `done`: **return the stored response**, same status and body. Don't return 409 "duplicate": the client then shows an error for a payment that went through.
   - `processing`: the first request is still running. Return 409 with `Retry-After`. The client retries and later gets the stored response.
   - a different request body under the same key: 422 (a client bug, don't guess).
4. Do the work and **store the response in the same transaction** as your own writes.
5. **Pass the key on** to external systems that support it (Stripe, Adyen, PayPal and most payment APIs take an idempotency key; for email, use a unique outbox row per key). Your transaction can't undo their side effect, but their dedupe can.
6. If the work fails before anything happened, delete the claim so a retry can try again. Expire old keys (24 h-7 d).

Without a client key, use a natural one: the webhook's event id, the queue message id, a client-generated order id with a UNIQUE constraint. "Same cart, same amount, within 5 minutes" isn't a key: a customer may really buy the same thing twice.

**Don't** call these fixes: checking a SELECT first (two retries race past it), returning 409/"duplicate" to a retry of a finished request (the client shows an error, the user pays some other way), dedupe in process memory (gone on restart, invisible to other workers), turning retries off in the client (the network still drops responses, and now the user retries by hand), or a longer timeout (fewer retries, same bug).

### 4. Run it again

Same command. All flaky runs must be clean: nothing applied twice, no "told failed, but applied", and the reliable run unchanged. Run the existing tests. Then check the slow path on purpose: a request slower than the client timeout must not be applied twice.

### 5. Report

```
                           before            first fix (SELECT + 409)       after
charged twice (per 200)    43-45             16 (slow cards)                0
told error, but charged    0                 43-45, tapping again: 409      0
extra charges              98-100            16, with no order              0
```

Say what changed for clients: the key is required now (400 without it, if so), a retry gets the original response, and 409 + Retry-After means "still processing".

## Writing new code

Any new endpoint with a side effect gets idempotency from the start: a key from the client (or a natural unique id), claim-first, stored response, the key passed downstream. A webhook or queue consumer dedupes on the event/message id with a UNIQUE constraint, in the same transaction as its effect, and returns 2xx for an event it already processed. Then run retrycheck before calling it done.

## Scope

- Works for any HTTP server. Consumers of queues and webhooks are tested the same way: the "client" is the sender that retries, so point retrycheck at the handler.
- The proxy loses responses after the server finished. That's the case retries make dangerous. Requests lost on the way in are harmless: nothing happened.
- Concurrent retries come from the client timeout being shorter than slow requests. Lower `--timeout` to test that path harder.
- It doesn't test the downstream system's idempotency. Check its docs, and that you actually send the key.
