---
task: T-0002
author: worker
---

## Summary

**Blocked on one step.** The harness is built and passes locally, but the GitHub check fails because the runner has no `uv`, and the workflow step that installs it is not applied: the worker's permissions deny edits under `.github/`, although the contract expects the change. No other way of installing it was used. Apply this to `.github/workflows/work-check.yml` on the PR branch:

```diff
           persist-credentials: false
 
+      # ci-local step 6 needs uv; pipx is preinstalled on the runner.
+      - name: Install uv
+        run: pipx install uv==0.13.12
+
       # All checks live in the script, so CI and local runs cannot drift.
```

(`uv 0.13.12` exists on PyPI and is the version used here. uv downloads Python 3.13 itself. The step is untested on GitHub.)

Delivered:

- `pyproject.toml`, `uv.lock`, `.python-version`: package `tradebot`.
- `src/tradebot/`: `clock`, `market` (Parquet schemas and loaders), `datasource`, `features`, `news`, `question`, `decision` (client), `broker` (fake), `engine`, `declog`, `config`, `fakes`, `cli`.
- `tests/`: 122 tests, synthetic fixtures (invented symbols `SYNA`, `SYNB`) and their generator.
- `scripts/ci-local` step 6 (ruff, format check, pytest) with tests in `scripts/ci-local.test.sh`; `scripts/doctor` now requires `uv`.
- `README.md`, `work/README.md`.

## Acceptance criteria

1. **Partly met.** `uv run pytest` passes (conftest blocks sockets and removes key variables); `scripts/ci-local` includes the Python checks and passes. The GitHub run **fails** at step 6 (`uv not found on PATH`) until the patch above is applied.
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

`scripts/ci-local` on this Mac (code commit `b60b339`):

```text
work-check: 1 task(s) ok
agent-identity tests: 203 checks passed, 0 failed
ci-local tests: 114 checks passed, 0 failed
doctor tests: 57 checks passed, 0 failed
work-check tests: 168 checks passed, 0 failed
All checks passed!
23 files already formatted
122 passed in 3.09s
PASS  1 lint (default bash)
PASS  2 tests (default bash)
N/A  3 lint and tests (/bin/bash 3.x)
PASS  4 shellcheck
PASS  5 contract-diff
PASS  6 python (ruff, pytest)
ci-local: PASS
```

GitHub, PR #3, same commit: steps 1, 2, 4, 5 PASS; `uv not found on PATH` / `FAIL 6 python (ruff, pytest)`.

Replay over the fixtures:

```text
   16  no_trade    below_threshold
   16  no_trade    position_or_order_open
    8  order       up_above_threshold
    1  skipped     data_gap
    1  skipped     stale_data
  118  skipped     missing_features:* (first day has no relative volume; first 15 minutes of a day)
trades by exit: {'stop': 4, 'target': 4}
```

## Founder actions

- Apply (or have applied) the workflow patch above, then merge once green. No keys, no spend: nothing here calls a real API.

## Limitations and follow-ups

**OpenRouter assumptions** (docs read 2026-12-02: <https://openrouter.ai/docs/guides/features/decisions>, <https://openrouter.ai/docs/guides/features/decisions-schema>; never checked against the live API). All are in `decision.py`:

- The served `model` is the pinned ID, optionally with `-YYYYMMDD` before `:free`. The docs show both forms; the `:free` form is a guess.
- `provider` and `probabilities` are optional in the schema but required here. If a panel model omits either, it never trades.
- `probabilities` must have exactly `up`/`down`/`flat`, sum to 1 within 0.02, and `choice` must be a largest entry.
- The request sends `provider: {"allow_fallbacks": false}`.

**Interpretations to confirm:**

- A failed or refused **news** judgment removes the news features for that symbol while the headline is within 60 minutes, but the price question is still asked and can lead to a trade (criterion 4, D-0018 "no news feature"). D-0006 could be read as "no new trades" after any model error.
- A failed judgment is not retried.
- One position or pending order per symbol. The entry limit is the quoted ask and lives for one bar.

**Not done (later tasks):**

- Risk limits, kill switch, HALT. The engine must not be wired to a real broker before them.
- One model per run; shadow mode needs all four on every bar.
- The served-model block lasts one process. `baseline=` exists but nothing loads it from the log yet.
- `HttpTransport` is exercised only up to header validation (no network in tests).
- News is judged inside the bar's budget; live code should judge on arrival.
- Fills ignore spread and fees, and the entry bar includes the moments before the order was submitted.
- No exchange calendar (early closes, holidays); regular hours are 09:30–16:00 on weekdays.
- Features, question wording and fill rules are placeholders until T-0001.
- Replay history lookups scale linearly per bar; may need work for long windows.

## Proposals

- **Dependencies:** `duckdb` (runtime: decision log and Parquet read/write, so no pyarrow or pandas; D-0010); `pytest` (dev: tests); `ruff` (dev: lint and format); `uv_build` (build backend). HTTP uses the standard library (`http.client`, which follows no redirects, so the key cannot be forwarded). `alpaca-py` is not added until something calls Alpaca. Record under D-0007 if foundational.
- **Harness:** a contract that allows a `.github` change cannot be carried out by the worker, whose agent rules deny it. Decide who applies such changes.
- **Harness:** the shell rule `*cat *.env*` also rejects `cat >` heredocs that merely contain `os.environ`; files were written with the edit tools instead.
- **CODEOWNERS** (D-0015): consider adding `src/tradebot/decision.py` (key handling), `broker.py` and `engine.py` (orders).
