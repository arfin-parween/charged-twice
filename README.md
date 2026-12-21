# charged-twice

**Day 18 of [30 Days of Claude Skills](https://github.com/arfin-parween/30-days-of-claude-skills)**

![Before and after: with 15% of responses lost on the way back, 45 of 200 customers were charged two or more times, about 4,999 overcharged per 200 checkouts; the first fix told 45 customers their payment failed while charging them; after the fix nobody was charged twice and every client got the true answer](assets/before-after.png)

The server charges the card, saves the order, and sends `201`. The response never arrives: a tunnel, a flaky gym Wi-Fi, a load balancer timeout. The app sees an error and retries, and **the customer pays twice**. Every test passes, because in tests every response arrives.

The usual fix makes it worse. "Remember the Idempotency-Key, reject duplicates" tells the retry `409 duplicate request`. Now the app shows *Payment failed* to a customer who was charged.

`charged-twice` makes Claude **run requests through a proxy that loses responses after the server did the work**, let the client retry like a real app, and count what happened twice. Then it makes the endpoint safe to retry and runs it again.

## The demo

A checkout API ([`before/app.py`](examples/checkout/before/app.py)). The payment provider is a separate system: most cards clear in 30 ms, one in ten takes 1.3 s (3-D Secure). The app already sends an `Idempotency-Key` on every checkout. The server ignores it.

```
$ python ../../../scripts/retrycheck.py --url "http://127.0.0.1:{port}/checkout" \
    --json '{"cart": "cart-{i}", "amount": 4999}' --header "Idempotency-Key: {key}" \
    --serve "python app.py --port {port}" --setup "python ../seed.py ../shop.db" \
    --applied "python ../applied.py ../shop.db" --op-id "cart-{i}" --check "python ../check.py ../shop.db"

Reliable network, patient client: 200 of 200 told success, 0 applied twice. OK

Flaky network: 15% of responses lost after the server did the work, client timeout 1.0 s, up to 3 retries; failed ones tapped again later.

  run  attempts  told ok  told failed  applied 2x+  told failed, but applied  told ok, not applied
    1       282      200            0           43                        0                     0
    2       284      200            0           45                        0                     0
    3       283      200            0           45                        0                     0

  op 2: dropped -> dropped -> 201  (applied 3x)
  op 8: dropped -> 201  (applied 2x)
  op 11: timeout -> timeout -> timeout -> timeout -> tap again: 201  (applied 5x)
  rule: 200 carts paid, 300 charges, 300 orders: 100 extra charges, 4,999.00 overcharged

BROKEN in 3 of 3 runs: a retry after a lost response does the work again (or the client is told it failed when it didn't).
```

Every customer sees success. **45 of 200 are charged two or more times**, about 100 extra charges per 200 checkouts. Op 11 is a slow card: every attempt times out while the provider is still working, so the customer is charged five times.

### The first fix: remember the key, reject duplicates

[`first-fix/`](examples/checkout/first-fix/app.py) checks the key with a SELECT, returns `409 duplicate request` if it has seen it, and saves the key at the end:

```
  run  attempts  told ok  told failed  applied 2x+  told failed, but applied  told ok, not applied
    1       267      157           43           16                       43                     0
    2       272      155           45           16                       45                     0

  op 11: timeout -> timeout -> 409 -> tap again: 409  (applied 2x)
  op 2: dropped -> dropped -> 409 -> tap again: 409  <- the client shows an error, but it was applied
  rule: 200 carts paid, 216 charges, 200 orders: 16 extra charges, 799.84 overcharged
```

Two new bugs:

- **45 customers see "payment failed" and were charged.** Tapping Pay again gets `409` again, so they pay some other way, or open a dispute.
- **The slow cards are still charged twice.** The retry arrives while the first request is still at the provider. The SELECT finds no key, and both charge. The second one then fails to save the key and rolls back the order, but a card charge can't be rolled back: 216 charges for 200 orders.

### The fix: claim the key first, replay the answer

[`after/`](examples/checkout/after/app.py):

1. `INSERT` the key as `processing` **before** any work, under a primary key. Two retries can't both win an insert.
2. A retry of a finished request gets **the stored response**: same `201`, same order id.
3. A retry while the first is still running gets `409` + `Retry-After: 1`, and the stored response on its next try.
4. The same key with a different body is refused (`422`).
5. The key is **passed on to the payment provider**, which dedupes it too (Stripe, Adyen and PayPal all support this).

| per 200 checkouts | before | first fix | after |
|---|---|---|---|
| customers charged twice or more | **43-45** | **16** (slow cards) | 0 |
| told "failed", but charged | 0 | **43-45** (tapping again: 409) | 0 |
| extra charges | ~100, **4,999.00 overcharged** | 16, with no order | 0 |
| runs clean | 0 / 3 | 0 / 3 | **3 / 3** |

Run it yourself (Python 3.8+, nothing to install; on Windows use `python`):

```bash
git clone https://github.com/arfin-parween/charged-twice
cd charged-twice/examples/checkout/before        # or first-fix, or after
python3 ../../../scripts/retrycheck.py --url "http://127.0.0.1:{port}/checkout" \
  --json '{"cart": "cart-{i}", "amount": 4999}' --header "Idempotency-Key: {key}" \
  --serve "python3 app.py --port {port}" --setup "python3 ../seed.py ../shop.db" \
  --applied "python3 ../applied.py ../shop.db" --op-id "cart-{i}" --check "python3 ../check.py ../shop.db"
```

Which responses get lost is seeded, so the numbers repeat closely.

## How it works

[`scripts/retrycheck.py`](scripts/retrycheck.py) starts your server and puts a small proxy in front of it. The proxy forwards each request and waits for the server to finish. Then, for 15% of attempts (`--drop`), it closes the connection instead of sending the response. The work is done, and the client doesn't know.

The client retries the same request, with the same body and headers, the way retry libraries and impatient users do: on dropped connections, on timeouts (`--timeout`, default 1 s, so slow requests get a retry while the first is still running), on 429/5xx and on any `Retry-After`. Operations that still failed are sent once more at the end, on a good network, like a user tapping Pay again a minute later. The final answer is what counts.

`--applied` prints what the server actually did per operation, and the script compares that with what each client was told:

- **applied 2x+**: charged, booked or emailed more than once.
- **told failed, but applied**: the app shows an error for something that happened.
- **told ok, not applied**: the app shows success for something that didn't.

First it does a run with no lost responses and a patient client. That's what tests see, and it must be clean.

Claude uses it to measure before changing anything. It fixes the endpoint with claim-first, a stored response and the key passed downstream ([patterns](references/idempotency.md): Django, Rails, Express, Postgres `ON CONFLICT`, Redis, Stripe/Adyen/PayPal headers, webhook and queue consumers). Then it runs it again.

It triggers when you write or review endpoints with side effects (payments, orders, bookings, transfers, emails, webhooks), add retries or Idempotency-Key support, or hear *"charged twice"*, *"duplicate orders"* or *"the webhook ran twice"*.

## Install

**Claude Code** (all projects):

```bash
git clone https://github.com/arfin-parween/charged-twice ~/.claude/skills/charged-twice
```

For one project only, clone it into `.claude/skills/charged-twice` inside that project. To update: `git -C ~/.claude/skills/charged-twice pull`

**Claude.ai**: download the repo as a ZIP (Code → Download ZIP) and upload it under Settings → Capabilities → Skills.

## Requirements and limits

- Python 3.8+, standard library only. Works on Windows, Linux and macOS, against any HTTP server.
- You write two small helpers for your data: reset it, and print what was applied per operation.
- Responses are lost after the server finished, the case where retries do harm. Requests lost on the way in are harmless, so they aren't simulated.
- It can't see inside downstream systems. Check that you send them the key and that they honor it.
- Local or staging only: it resets data and sends real requests.

## Contributing

Contributions are welcome, including your first one. [CONTRIBUTING.md](CONTRIBUTING.md) shows how to set up and check a change.

## License

MIT
