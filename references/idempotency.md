# Idempotency patterns

## The table

```sql
CREATE TABLE idempotency_keys (
  key           TEXT PRIMARY KEY,          -- or (account_id, key) if keys are per customer
  fingerprint   TEXT NOT NULL,             -- hash of method + path + body
  status        TEXT NOT NULL,             -- processing | done
  response_code INTEGER,
  response      TEXT,
  created_at    TIMESTAMP NOT NULL DEFAULT now()
);
-- expire: DELETE FROM idempotency_keys WHERE created_at < now() - interval '7 days';
```

Scope keys by account (`PRIMARY KEY (account_id, key)`) so one client can't read another's stored response by guessing a key.

## The flow

```python
def handle(key, body):
    fp = sha256(canonical_json(body))
    try:
        with tx():
            insert("idempotency_keys", key=key, fingerprint=fp, status="processing")
    except UniqueViolation:
        row = select_key(key)
        if row.fingerprint != fp:
            return 422, {"error": "Idempotency-Key reused with a different request"}
        if row.status == "processing":
            return 409, {"error": "still processing"}, {"Retry-After": "1"}
        return row.response_code, row.response          # replay, byte for byte
    try:
        with tx():
            result = do_the_work(body, downstream_key=key)   # pass the key on
            update_key(key, status="done", response_code=201, response=result)
        return 201, result
    except Exception:
        delete_key_if_processing(key)                     # nothing happened: let a retry try
        raise
```

A crash between the downstream call and the final commit leaves the key in `processing`. A retry gets 409 until someone recovers it. Either expire `processing` rows after a few minutes, so the retry proceeds and the downstream key prevents a second charge, or reconcile with the downstream system's records.

Postgres: `INSERT ... ON CONFLICT (key) DO NOTHING RETURNING key` tells you in one statement whether you claimed it. MySQL: `INSERT IGNORE` and check `rowcount`. SQLite: catch `IntegrityError`, or `INSERT OR IGNORE` + `changes()`.

## Frameworks

- **Django**: a model with `key = CharField(unique=True)`. Claim with `create()` inside `transaction.atomic()`, catch `IntegrityError`. Middleware works for many endpoints. Store `response.status_code` and `response.content`.
- **Rails**: `IdempotencyKey.create!(key:)` rescuing `ActiveRecord::RecordNotUnique`. Gems: `idempotent-request`.
- **Express/Nest**: middleware reading `Idempotency-Key`, the same table via the ORM's unique constraint. Don't keep keys in a JS `Map`: it's per process and lost on restart.
- **Spring**: a filter plus a table with a unique index. Libraries exist, but check that they claim atomically.
- **Redis instead of a table**: `SET key processing NX EX 86400` claims atomically. Store the response with `SET key <response> XX`. The work and the stored response no longer commit together with your DB writes, so only use it when the work itself is idempotent downstream.

## Downstream systems

| system | how to pass the key |
|---|---|
| Stripe | `Idempotency-Key` header on POST (24 h) |
| Adyen | `Idempotency-Key` header |
| PayPal | `PayPal-Request-Id` header |
| Square | `idempotency_key` field |
| Razorpay | order id + payment capture is idempotent per payment id |
| Braintree / others | a merchant order id with duplicate checking enabled |
| Email / SMS | your own outbox table with `UNIQUE(idempotency_key)`; a worker sends each row once and marks it |
| Another internal service | forward the same key; that service needs the same pattern |

## Webhooks and queues (you are the consumer)

The sender retries until it gets a 2xx. It will deliver the same event twice, sometimes in parallel, sometimes out of order.

```sql
CREATE TABLE processed_events (event_id TEXT PRIMARY KEY, processed_at TIMESTAMP DEFAULT now());
```

```python
with tx():
    if not insert_ignore("processed_events", event_id=event.id):   # someone already did it
        return 200
    mark_order_paid(event.order_id)        # same transaction
    enqueue_receipt_email(event.order_id)  # outbox row, same transaction
return 200
```

- Return 2xx for an event you already processed. A 4xx/5xx makes the sender retry forever.
- Make the effect itself idempotent where you can: `UPDATE orders SET status='paid' WHERE id=? AND status='pending'`.
- Out of order: compare the event's timestamp or version with the row's before applying.
- SQS/Kafka/RabbitMQ give at-least-once delivery: the same applies to message ids. Kafka's "exactly once" covers Kafka-to-Kafka, not your database or email.

## Natural keys when there's no header

- A client-generated order id or booking reference with a UNIQUE constraint: `INSERT` fails on the retry, so look the row up and return it.
- Upserts for "set" operations: `PUT /users/42/avatar` replacing the value is idempotent by nature. `POST /users/42/credits {"add": 10}` is not.
- Not keys: timestamps, "same user + same amount in 5 minutes", request hashes alone (a customer may really buy two identical things).

## Clients

- Generate the key when the user starts the action (tap Pay), keep it across retries and app restarts until the operation is resolved, and use a new key for a new action.
- Retry on network errors, timeouts, 429/5xx and `Retry-After`. Don't retry 4xx otherwise.
- On final failure, keep the key and the pending state. "Check status" or the next tap with the same key gets the real answer.

## Not fixes

| "fix" | why not |
|---|---|
| `SELECT` the key, then insert at the end | two concurrent retries both see nothing; a slow request plus a timeout retry is enough |
| return 409 "duplicate request" on a finished key | the client shows an error for an operation that happened; users pay twice by other means |
| keys in process memory / a local cache | lost on restart, not shared between workers |
| disable client retries | responses still get lost; now users retry by hand, without a key |
| longer timeouts | fewer retries, same bug; also slower failures |
| rolling back the DB on error | doesn't undo a card charge or a sent email |
