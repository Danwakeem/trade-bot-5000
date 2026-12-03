---
task: T-0004
author: worker
---

## Summary

Shadow mode is built: a historical downloader, a live shadow runner, an after-session job and
`scripts/shadow-session`. Nothing can place an order. M0 does not exist yet, so nothing from the
evaluation window was downloaded and no shadow snapshot was taken. The live IEX and news streams
have therefore **not** been exercised on real symbols by this code (see Limitations).

Files, all under `src/tradebot/` unless noted:

- new: `gate.py` (M0 format and gate, smoke separation), `alpaca_data.py` (market data, news,
  paper calendar), `store.py`, `download.py`, `runner.py` (session logic), `stream.py`,
  `shadow.py` (commands and driver), `shadowlog.py`, `afterclose.py`;
- plan §2-§4 code **appended** to `features.py`, `news.py`, `question.py`, `decision.py`;
  `PINNED_MODELS` set to the D-0021 panel;
- `scripts/shadow-session` and its test; tests `test_plan_rules.py`, `test_runner.py`,
  `test_gate_download.py`, `test_shadow.py`; `README.md`; `pyproject.toml`, `uv.lock`
  (`alpaca-py==0.45.0`, `numpy`, `pandas`, `msgpack`).

`broker.py`, `engine.py`, `config.py` and `cli.py` are unchanged. The T-0002 functions in the four
shared modules are kept above the new code because `engine.py` (T-0003's) still imports them.
T-0003 also changes the panel line, `pyproject.toml`, `uv.lock` and `README.md`, so whichever PR
merges second has small conflicts.

## Acceptance criteria

1. **Tests and CI, no network or keys.** `uv run pytest`: 317 passed. `tests/conftest.py` blocks
   sockets and removes keys. `scripts/ci-local` and the GitHub check: see the PR.
2. **M0 gate and smoke separation.** `gate.require_dates` runs before any source is built.
   `test_window_dates_need_a_valid_m0`, `test_an_incomplete_m0_is_refused`,
   `test_a_tampered_m0_is_refused`, `test_the_commands_refuse_without_m0` (run, after-close,
   download, smoke), `test_smoke_never_downloads_window_data_even_with_m0`,
   `test_smoke_cannot_write_into_the_evaluation_log_through_a_link` (symlinks, hard link),
   `test_the_after_close_job_never_gets_window_data_without_m0`.
3. **Snapshot cutoff, eligibility, identity, news.** `tests/test_runner.py`: bar and quote receipt
   cutoff at κ (fixtures 12 and 14), late/unsent/after-σ/over-1000 ms never decide, eligible
   mismatch freezes at receipt, ineligible mismatch at the next κ, mismatch before the first
   snapshot means "not tested", failed headline judgments leave no feature, news disconnect
   (fixture 13). `test_one_session_end_to_end_with_real_threads` runs a whole session with real threads
   (its send window is widened to 600 ms so that shared CI machines cannot flake it; the 100 ms
   boundary itself is tested on a simulated clock, and the smoke test measured 8-19 ms).
4. **Request bodies.** `test_price_request_is_the_plans_body` and
   `test_news_request_is_the_plans_body` parse the JSON blocks from the plan file and compare
   values and key order. The headline appears only in `state.third_party_text_untrusted`.
5. **Live smoke test:** below.
6. **Nothing sensitive committed.** `data/` is gitignored; tests use synthetic values.
7. `scripts/work-check lint`: see How to verify.

## Live smoke test (2026-12-03, `scripts/shadow-session smoke --smoke`)

AAPL, bars 60-62 of the **pre-window** session 2026-10-15, receipt times assumed, replayed in real
time through the live runner, with real endpoint listings, key check and model calls. Plus 65 s of
the real stream code against Alpaca's test stream (invented symbol). Final run:

- test stream: 1 subscription acknowledgement, 1 bar, 13 quotes;
- history: 25 earlier sessions of IEX bars, then the day's bars, IEX quotes and news;
- endpoint pins: HTTP 200 for all four; tags `typesafe`, `cloudflare`, `liquid`, `perplexity`;
- snapshots: 3 of 3 decidable, news-covered, in support;
- price calls: 24 sent, 8-19 ms after κ; 23 replies, latency min 155 / median 243 / max 862 ms;
  1 timeout (`cloudflare/clef-flash`), logged as a failure with no score;
- news calls: 8 of 8 used, latency min 174 / median 226 / max 361 ms;
- served identities (model, provider):
  `typesafe/jev-1.14-20261014`, TypeSafe;
  `cloudflare/clef-flash`, Cloudflare;
  `liquid/d1.2-20261116`, Liquid;
  `perplexity/pplx-decider-v1.2-20261016`, Perplexity;
- decisions: 12 with-news and 11 no-news scores, 1 no-news `timeout`.

Two earlier runs had 2 and 1 timeouts (`clef-flash` with-news twice, `liquid` once). **Spend
reported by `usage.cost` over all three runs: $0.00085** (timed-out calls report none). Mean input
tokens per call by model (first run): price 283-557 (plan §8.4 assumes 600), news 257-535 (plan
assumes 300; `jev` and `clef-flash` were above it).

Also checked, free: a pre-window SIP quote download for AAPL 2026-10-15 (922,970 rows, 40 s, peak
memory 360 MB) and its coverage computation (349 of 349 eligible τ fresh).

An offline timing check (10 symbols, 12,000 quotes in the window) built the 80 calls of one
snapshot in about 3.5 ms; logging 80 results took 43 ms.

## How to verify

    uv run pytest
    bash scripts/shadow-session.test.sh
    scripts/work-check lint
    scripts/agent-git fetch origin && scripts/ci-local
    scripts/shadow-session smoke --smoke      # keys; about 5 minutes; under $0.001

## Founder actions

none

## How to run a session (for the executive)

Needs `data/manifest/M0.json` (T-0006) in the checkout's `data/`. Start before 08:55 ET (the
handoff's 08:50 is fine): `scripts/shadow-session`. It exits shortly after the close. Then, at
least 16 minutes after the close: `scripts/shadow-session after-close`. Its exit code is 1 if a
download is incomplete; its summary (counts only) is `data/shadow/coverage/DATE.json`, which is
what the D-0028 check can read. No schedule was installed.

The first start downloads 25 earlier sessions of bars (250 requests, a few minutes), so start the
first one earlier.

### M0 format expected from T-0006

Documented at the top of `src/tradebot/gate.py`; `gate.manifest_hash(body)` computes the hash.
`decision.pin_endpoint`, `decision.classify`, `question.price_request`/`news_request`,
`features.plan_features`, `news.plan_news_features` and `download` are meant for calibration to
reuse.

## Limitations and follow-ups

- **Not exercised live:** the IEX bar/quote stream and news stream with real symbols, and 80
  concurrent calls to OpenRouter. Doing so before M0 would be window data or exceed the smoke
  scope. The first real session is the first full test; check its counts the same day.
- Alpaca streams use `alpaca-py` classes with two private methods overridden (receipt stamps,
  acknowledgements, disconnects, nanoseconds), hence the exact version pin.
- A stream that cannot authenticate (for example, a second connection to the account) is retried
  by `alpaca-py` and shows up as warnings and as undecidable cases, not as a startup refusal.
- `caffeinate -s` only holds on AC power; a closed lid or empty battery still stops the session.
- A mid-session restart does not backfill: bars the bot did not receive count as missing (§2), so
  `vwap_dist_bps` and returns near the gap differ from history, and cases are news-uncovered for
  60 minutes.
- Follow-up: remove the T-0002 harness functions once nothing imports them.
- `README.md` still says the OpenRouter cap is $15; D-0027 (merged to `main` during this task)
  raised it to $20. Not changed here.

## Proposals

Questions where the plan is silent or ambiguous. Code has to do something, so each row states what
it does now; **none of these is a decision**. They should be settled (for example in T-0005's plan
v1.1) before the first shadow snapshot, because data collected under one reading cannot always be
recomputed under another (rows 1, 3, 4 and 6 change what is sent to the models; row 5 changes
support).

| # | Question | What the code does now |
| --- | --- | --- |
| 1 | §2.2: `news_minutes_since_material` when there has never been a material judgment (a news bar can have only immaterial ones). | 60, the cap. |
| 2 | §4.1 step 6 "panel order, then symbol": which symbol order? | Alphabetical. |
| 3 | §3.2 "strip control characters": only Cc, or also format, surrogate and unassigned characters? | All Unicode category C; whitespace controls become a space; tags are removed first; HTML entities are left as they are. |
| 4 | §1.1/§2: do late `updatedBars` corrections replace earlier bars? | Not subscribed; the first receipt of each bar is kept. |
| 5 | §1.7 (b): how late may the snapshot record be written and still be "at κ"? | Counts if written before σ (the time is stored); later is an outage. |
| 6 | §2.1: do news calls continue for a frozen model? | No: its judgments can no longer be used for a trade. |
| 7 | §1.5/§2.1: "dropped 10 minutes after r" at exactly 10 minutes. | Dropped. |
| 8 | §3.3: a body with duplicate JSON keys. | Unparsable, so a failure. |
| 9 | §3.3/§4.1: the connection is shut at 1,000 ms, so a slower body is never received and gives no late identity telemetry. | As stated. |
| 10 | The contract allows the smoke test to use "a few bars of the current session", but plan §6.2 forbids any window download or shadow snapshot before M0. | Followed the plan: `--smoke` refuses every window date, even with M0. |
