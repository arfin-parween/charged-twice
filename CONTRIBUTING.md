# Contributing

Thanks for helping out! First-time contributors are welcome.

## Pick something to work on

- Look for issues labelled [`good first issue`](https://github.com/arfin-parween/charged-twice/issues?q=is%3Aopen+label%3A%22good+first+issue%22) or [`help wanted`](https://github.com/arfin-parween/charged-twice/issues?q=is%3Aopen+label%3A%22help+wanted%22). If there are none, open one with your idea or the bug you found.
- Comment on the issue before you start, so two people don't do the same work.
- For anything bigger than a small fix, wait for an answer before you write the code.

## Set up

You need Python 3.8 or newer. On Windows, use Git Bash for the commands below. If `python3` isn't found, use `python`, or the other way round. There's nothing to install. Fork the repo on GitHub, then:

```bash
git clone https://github.com/<your-username>/charged-twice
cd charged-twice
git switch -c my-change
```

## Check your change

The example has a broken version and a fixed one. Run the check on both, each time from the top folder of the repo.

The broken version:

```bash
cd examples/checkout/before
python3 ../../../scripts/retrycheck.py --url "http://127.0.0.1:{port}/checkout" \
  --json '{"cart": "cart-{i}", "amount": 4999}' --header "Idempotency-Key: {key}" \
  --serve "python3 app.py --port {port}" --setup "python3 ../seed.py ../shop.db" \
  --applied "python3 ../applied.py ../shop.db" --op-id "cart-{i}" --check "python3 ../check.py ../shop.db"
```

You should see `BROKEN in 3 of 3 runs`.

The fixed version:

```bash
cd examples/checkout/after
python3 ../../../scripts/retrycheck.py --url "http://127.0.0.1:{port}/checkout" \
  --json '{"cart": "cart-{i}", "amount": 4999}' --header "Idempotency-Key: {key}" \
  --serve "python3 app.py --port {port}" --setup "python3 ../seed.py ../shop.db" \
  --applied "python3 ../applied.py ../shop.db" --op-id "cart-{i}" --check "python3 ../check.py ../shop.db"
```

You should see `OK: every operation was applied exactly once`.

Then run `git status` to confirm that only the files you meant to change have changed.

## Open a pull request

- Keep each PR to one fix or feature.
- Write `Fixes #<issue number>` in the description if it closes an issue.
- Say what you changed and paste the last lines of both checks.
- If you change an option or the output, update `SKILL.md` and `README.md` too.

## Guidelines

- The proxy may lose responses only after the server did the work, or the test proves nothing.
- The scripts use only what comes with Python. Please don't add dependencies.
- Keep it working on Windows, macOS and Linux.

## Where things are

| Path | What it is |
|---|---|
| `SKILL.md` | The instructions Claude follows |
| `scripts/retrycheck.py` | Loses responses on purpose, retries, and counts what happened twice |
| `references/` | Details Claude reads when it needs them |
| `examples/checkout` | The demo from the README |
| `evals/` | Test cases for the skill itself |
