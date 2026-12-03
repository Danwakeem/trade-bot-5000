---
task: T-0002
author: worker
---

## Summary

The harness is built, and `work-check (ubuntu-latest)` is green on PR #3, including the Python tests. The worker's permissions deny edits under `.github/`, so the executive added the `Install uv` workflow step (`pipx install uv==0.13.12`, commit `2c88d11`).

## Review round 3: time checks separated from their actions

Fixed as a class: each check now shares one clock reading with the action it guards.

- **Bar admission** (`Engine._refuse_bar`): one sample refuses a bar that is mismatched, drifted over 250 ms, closing in the future or over 5 s old, before the broker or features use it.
- **One submit gate** (`Engine._submit_gate`, the only caller of `Broker.submit`): after the busy check, one `Clock.sample()` decides drift, data age and budget and stamps the order. Only the `Order` construction lies between it and `submit`; the bar's monotonic instants are computed beforehand.
- **R3-1** (drift starting mid-decision still ordered): the gate checks drift. The test that expected an order after a 3 s in-call step now expects `clock_drift`, and checks elapsed times separately.
- **R3-2** (future bar filled and stopped a pending order): admission runs before `broker.on_bar`.
- **R3-3** (clock conversion after the last check): no clock read or conversion follows the gate's sample.
- **Found by the generated test:** `sample()` read wall then monotonic, so a pause between them could cancel a forward step and hide drift over 250 ms. The wall read is now bracketed by two monotonic reads and the worse drift kept.

**Generated tests** (`tests/test_time_invariants.py`, standard-library `random`, no new dependency): 300 seeded scenarios of 8 consecutive bars on the real `SystemClock`, about 3 s. Wall steps (both directions, any size) and pauses are injected at every clock read and conversion and every engine call (data, model, broker); bars arrive future, late, stale or swapped. Invariants:

- no `submit` more than 1,500 ms of true elapsed time after the close;
- no `submit` when drift at the gate's wall read exceeds 250 ms;
- no `on_bar` (so no fill, stop or exit) with a future, over-5-s-old, drifted or wrong bar; every trade comes from admitted bars; no order on a bar that was not admitted;
- the order stamp matches true elapsed time;
- every bar is logged with a reason, matching what was returned.

It also asserts that orders, fills, trades and each refusal occurred at least 20 times. Checked once by hand: 20,000 seeds pass, and re-introducing each of R3-1, R3-2 and R3-3 makes it fail. Violations are collected rather than raised in the fake broker, because the engine's fail-closed handler would swallow an `AssertionError`.

**What these invariants do not cover:**

- "No broker call after the budget" means no new order. A validated bar arriving after 1.5 s but within 5 s still manages existing positions, and a `submit` that itself overruns is followed by `cancel`.
- A wall step landing after the gate's wall read cannot be seen by that gate, and Python cannot make a check and a call atomic.
- A bar refused for drift or age is not used for exits either. The fake then holds the position until the next admitted bar. A real broker must hold the stop itself (D-0006).

## Review round 2: R2-1, elapsed time from the wall clock

`SystemClock` combined wall and monotonic samples, so a pause between two reads could be lost. The fix removes the whole class:

- `Clock` separates `now()` (timestamps) from `monotonic_ns()` (all elapsed time). `monotonic_ns_at(bar close)` uses one anchor taken when the clock is made, monotonic side first, so a pause there only makes events look older.
- The engine computes the deadline once per bar as a monotonic instant and compares it directly. The same reading passes the deadline and stamps the order's `submitted_at`.
- Audited and moved to monotonic readings: budget checks, data age, client timeout, `model_ms`, `feature_ms`, `submit_ms`, `total_ms`, news latency. `Event.wait` is already monotonic and is followed by a monotonic check. Windows between recorded timestamps (features, news lookback, time exit) are market time, not processing time.
- The source is `CLOCK_BOOTTIME` (Linux) or `CLOCK_MONOTONIC` (macOS), which keep counting during sleep; `time.monotonic_ns()` does not on macOS.
- The wall clock is only compared with the anchor: more than 250 ms apart gives `skipped / clock_drift`; a bar closing in the future gives `clock_behind_data`.

`tests/test_clock.py` drives the real `SystemClock`: backward and forward steps with a 1.6 s pause before entry, during the model call and before submit; a disturbance inside every single clock read; steps without a pause; client timeout and data age.

## Review round 1: changes per blocking finding

1. **News failure still ordered.** With news on, any needed judgment that failed (timeout, connection or client error, 402, 403, other non-2xx, malformed, refusal, unknown or missing answer, wrong served model) now gives `no_decision / news_unavailable:<reason>`; the price question is not asked. The failure is cached, so later bars that rely on that headline are blocked too. News off is unaffected. Tests: `test_a_failed_news_judgment_means_no_trade`, `test_the_same_bar_orders_when_news_succeeds_or_is_switched_off`.
2. **Contradictory replies ordered.** Repeated JSON keys, any `error` member, undocumented fields in an answer and an invalid `confidence` are now no decision. A choice that is not the largest probability already was. Test: `test_a_reply_that_contradicts_itself_is_no_decision`.
3. **Provider changes masked.** Names are no longer redacted or truncated before comparison. A name is kept unchanged or stored as `[unsafe]` (bad characters, over 100 long, or shares 8 characters with the key), which alerts and blocks. A name that disappears after being seen also alerts. Test: `test_no_provider_change_is_masked`.
4. **Key via exception class names.** Reasons and engine logs use `error_class`, a fixed list matched by exact type; everything else is `Other`. Tests: `test_an_injected_exception_cannot_carry_the_key_out`, `test_a_hostile_exception_class_never_reaches_the_log` (includes DuckDB file bytes).
5. **Fill before submission.** `Order` carries `submitted_at`; the entry bar is the first whole minute starting at or after it. A stop on a bar that opened below it now fills at the open on the entry bar too. Tests: in `tests/test_broker.py`, and `test_no_trade_is_entered_before_its_order_was_submitted`. The fixtures gained a longer lower wick and the wide bar moved to minute 23, so the replay still exercises fills and stop-first.
6. **Late submit then cancel.** The budget is checked on the timestamp the order is stamped with, immediately before `submit`. The cancel after a slow `submit` stays. Test: `test_the_budget_is_checked_immediately_before_submit` (the reviewer's 590 + 900 + 11 ms case).
7. **CODEOWNERS.** Added by the executive (`fc4efa5`). This round adds no other file that handles the key or places orders.

Suggestion on a monotonic deadline: see round 2 above. Not taken: transport cancellation on timeout (follow-up below).

## Delivered

- `.github/workflows/work-check.yml`: pinned `uv` install step (executive).
- `.github/CODEOWNERS`: key and order modules (executive).

- `pyproject.toml`, `uv.lock`, `.python-version`: package `tradebot`.
- `src/tradebot/`: `clock`, `market` (Parquet schemas and loaders), `datasource`, `features`, `news`, `question`, `decision` (client), `broker` (fake), `engine`, `declog`, `config`, `fakes`, `cli`.
- `tests/`: 214 tests, synthetic fixtures (invented symbols `SYNA`, `SYNB`) and their generator.
- `scripts/ci-local` step 6 (ruff, format check, pytest) with tests in `scripts/ci-local.test.sh`; `scripts/doctor` now requires `uv`.
- `README.md`, `work/README.md`.

## Acceptance criteria

1. Met. `uv run pytest` passes (conftest blocks sockets and removes key variables); `scripts/ci-local` includes the Python checks and passes locally and on GitHub.
2. Met. `features.py` filters bars and quotes by `asof` itself. `tests/test_features.py`: later bars and quotes rewritten or appended, features unchanged; a forming bar and a post-close quote are not used.
3. Met. `tests/test_decision.py` covers timeout (hung call and clock), connection errors, 301/402/403/other non-2xx, malformed bodies, refusal, unknown choice, unpinned ID, unexpected and changed served model or provider; key absent from replies, logs and exception-derived reasons. `tests/test_engine.py::test_no_failure_becomes_a_trade_and_the_key_stays_out_of_the_log` checks the same end to end, including the DuckDB file bytes.
4. Met. `tests/test_news.py`, and `test_news_appears_only_after_arrival_and_a_refusal_gives_none` over the replay.
5. Met. `test_one_row_per_symbol_per_bar_with_reasons_and_served_model` (160 rows for 2 symbols x 80 minutes, including `data_gap` and `stale_data`) and `test_replay_trades_follow_the_stop_first_rule`; rules in `tests/test_broker.py`.
6. Met. `test_a_missed_budget_skips_the_bar_and_logs_why` (700 ms arrival + 900 ms model), plus exactly-on-budget and slow-submit tests.
7. Met. Only synthetic fixtures; `data/` was already gitignored.
8. Met. `work-check: 1 task(s) ok`.

## How to verify

```bash
uv run pytest
uv run ruff check src tests && uv run ruff format --check src tests
uv run tradebot replay --data tests/fixtures/market --config tests/fixtures/replay.toml --log "$TMPDIR/trade-bot-5000/T-0002/replay.duckdb"
scripts/agent-git fetch origin && scripts/ci-local
```

`scripts/ci-local` on this Mac, after the round 3 fix:

```text
All checks passed!
24 files already formatted
214 passed
PASS  1 lint (default bash)
PASS  2 tests (default bash)
N/A  3 lint and tests (/bin/bash 3.x)
PASS  4 shellcheck
PASS  5 contract-diff
PASS  6 python (ruff, pytest)
ci-local: PASS
```

GitHub runs the same script; see the `work-check (ubuntu-latest)` checks on PR #3 for the head commit.

Replay over the fixtures:

```text
   10  no_decision news_unavailable:refusal
   13  no_trade    below_threshold
   12  no_trade    position_or_order_open
    5  order       up_above_threshold
    1  skipped     data_gap
    1  skipped     stale_data
  118  skipped     missing_features:* (first day has no relative volume; first 15 minutes of a day)
trades by exit: {'stop': 2, 'target': 2, 'time': 1}
```

## Founder actions

- Merge PR #3 after review. No keys, no spend: nothing here calls a real API.

## Limitations and follow-ups

**OpenRouter assumptions** (docs read 2026-12-02: <https://openrouter.ai/docs/guides/features/decisions>, <https://openrouter.ai/docs/guides/features/decisions-schema>; never checked against the live API). All are in `decision.py`:

- The served `model` is the pinned ID, optionally with `-YYYYMMDD` before `:free`. The docs show both forms; the `:free` form is a guess.
- `provider` and `probabilities` are optional in the schema but required here. If a panel model omits either, it never trades.
- `probabilities` must have exactly `up`/`down`/`flat`, sum to 1 within 0.02, and `choice` must be a largest entry.
- The request sends `provider: {"allow_fallbacks": false}`.

**Interpretations to confirm:**

- Executive ruling applied: a failed news judgment means no trade (D-0006); D-0018 says how it is represented. Because the failure is cached and not retried, it blocks the symbol for up to 60 minutes after the headline arrives, including for an ordinary refusal. The reviewer noted the founder may want to narrow this.
- One position or pending order per symbol. The entry limit is the quoted ask and lives for one bar: the first whole minute after submission, so normally the second minute after the decision. This is pessimistic (it misses immediate fills in a rising market). The time exit stays 5 minutes after the decision. So with normal submit latency and contiguous bars a position is held at most 4 minutes; an order submitted exactly on a minute boundary can be held 5, and a missing deadline bar exits at the next bar's open. The reviewer accepted this and the 60-minute news block as offline defaults; T-0001 should settle both before the pre-registered run.

**Required of a future live adapter (round 4 reviewer notes):**

- Broker-held stops, so a position stays protected when bars are rejected or the bot stops (D-0006).
- Enforce the submit deadline at the adapter boundary too; the engine's gate cannot make its check and a network call atomic.
- A deliberate way to recover from clock drift, including validating wall-clock synchronisation at start-up.

**Not done (later tasks):**

- The 250 ms clock-drift tolerance (accepted as a default) is not a founder decision. A legitimate clock correction, or drift accumulated by a long-running process, stops trading until restart; a live runner should start a new process each session. The anchor also assumes the wall clock was right at start-up.
- Risk limits, kill switch, HALT. The engine must not be wired to a real broker before them.
- One model per run; shadow mode needs all four on every bar.
- The served-model block and identity baseline last one process. `baseline=` exists but nothing loads it from the log yet; persist it before evaluating or going live.
- A call that times out is abandoned, not cancelled: its daemon thread lives until the transport's own socket timeout, which is per operation. Define cancellation before wiring the real transport.
- `HttpTransport` is exercised only up to header validation (no network in tests).
- News is judged inside the bar's budget; live code should judge on arrival.
- Fills ignore spread and fees.
- No exchange calendar (early closes, holidays); regular hours are 09:30–16:00 on weekdays.
- Features, question wording and fill rules are placeholders until T-0001.
- Replay history lookups scale linearly per bar; may need work for long windows.

## Proposals

- **Dependencies:** `duckdb` (runtime: decision log and Parquet read/write, so no pyarrow or pandas; D-0010); `pytest` (dev: tests); `ruff` (dev: lint and format); `uv_build` (build backend). HTTP uses the standard library (`http.client`, which follows no redirects, so the key cannot be forwarded). `alpaca-py` is not added until something calls Alpaca. Record under D-0007 if foundational.
- **Harness:** a contract that allows a `.github` change cannot be carried out by the worker, whose agent rules deny it. Decide who applies such changes.
- **Harness:** the shell rule `*cat *.env*` also rejects `cat >` heredocs that merely contain `os.environ`; files were written with the edit tools instead.
