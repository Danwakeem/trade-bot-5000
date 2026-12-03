---
task: T-0004
author: worker
---

## Summary

Shadow mode is built: a historical downloader, a live shadow runner, an after-session job and
`scripts/shadow-session`. Nothing can place an order. M0 does not exist yet, so nothing from the
evaluation window was downloaded and no shadow snapshot was taken. The live IEX and news streams
have therefore **not** been exercised on real symbols by this code (see Limitations).

Six review rounds failed it. "Round 7" below is current, then "Round 6" back to "Round 3";
where older sections differ, the newer governs. `origin/main` (plan v1.1 and the T-0003 simulator, `4f8139e`) is merged.

Files, all under `src/tradebot/` unless noted:

- new: `gate.py` (M0 format and gate, smoke separation), `redact.py`, `alpaca_data.py` (market data, news,
  paper calendar), `store.py`, `download.py`, `runner.py` (session logic), `stream.py`,
  `shadow.py` (commands and driver), `shadowlog.py`, `afterclose.py`;
- plan §2-§4 code **appended** to `features.py`, `news.py`, `question.py`, `decision.py`;
  `PINNED_MODELS` set to the D-0021 panel;
- `scripts/shadow-session` and its test; tests `test_plan_rules.py`, `test_runner.py`,
  `test_gate_download.py`, `test_shadow.py`; `README.md`; `pyproject.toml`, `uv.lock`
  (`alpaca-py==0.45.0`, `numpy`, `pandas`, `websockets`); `clock.py` gained `SteadyClock`.

`broker.py`, `engine.py`, `config.py` and `cli.py` are unchanged. The T-0002 functions in the four
shared modules are kept above the new code because `engine.py` (T-0003's) still imports them.
T-0003 also changes the panel line, `pyproject.toml`, `uv.lock` and `README.md`, so whichever PR
merges second has small conflicts.

## Round 7: fixes for the sixth verdict

**1. Classification cost is bounded, so a reply that must be handled before κ is quick.**

- **Fail-closed guard on untrusted model output** (D-0006 / D-0018: an unknown answer means no
  trade): any number in the answer object (probability, `confidence`, `noul`) written with more
  than 64 characters makes the answer malformed: no score, and for a headline no news feature. The
  length is checked before any conversion. Real replies use a handful of digits. Market-data sizes
  are unchanged.
- The length cap alone did not bound the cost: short tokens with huge exponents (`3e-262144`) were
  what made the rational sum slow. The `Fraction` sum is replaced by two directed-rounding Decimal
  sums (rounded down against 0.99, up against 1.01, largest term added last), which give the same
  exact verdict at constant cost; a test compares them with `Fraction` arithmetic. The earlier
  300,000-place bound remains.
- Measured: 0.05 ms for the worst number case, 1.5 ms for a 64 KB body (was about 260 ms).
- The process pool stays.

**2. Workers hold no keys.** Each worker's initializer drops its whole inherited environment except
`PATH`, `HOME`, `TMPDIR` and locale/time-zone names, before any work.

Tests: the reviewer's case on the real clock, five runs (all four models sent by κ+100 ms); numbers
of 64 and 65 characters in each position; a worker's `os.environ` with dummy keys set in the parent.
Both new behaviour tests fail with the old code. Smoke: 32 of 32 scored, sent 6-16 ms after κ,
$0.00038; total reported spend $0.0033.

## Round 6: fix for the fifth verdict (head-of-line)

Classifying one expensive reply delayed another past σ. The cause was the interpreter lock: one
long big-integer operation on the main thread stopped other network threads from reading and
stamping. A thread pool would not have helped.

- **Stamp.** The network thread takes the receipt stamp as soon as the body is read, before any
  parsing (and before closing a finished connection). Eligibility uses only that and the send stamp.
- **Classification** runs in 4 worker processes (`shadow.Classifier`, spawned before the session
  starts; the OpenRouter key is not sent to them). A reply counts by its stamp even if its class
  arrives after σ.
- **Order.** The loop keeps receipt order: while a reply is still being classified, later items wait
  but nothing blocks; only a scheduled action that is already due waits for it (§4.1 step order).
  Round 7 removes the expensive case, so this wait is now milliseconds at most.
- If a worker dies, the reply is classified on the main thread and `classifier_failed` is logged.
- Tests: 25 runs of an expensive reply plus an ordinary one ready 35 ms before σ, real caller,
  threads and processes (always eligible; the same test fails with classification on the main
  thread); order kept while a classification is pending.

Smoke on this code: 32 calls, 30 scored, 2 price calls timed out (earlier runs had 0 to 2), no
classifier errors, sent 9-18 ms after κ, $0.00036; total reported spend $0.0029.

## Round 5: fix for the fourth verdict

The fixed-precision Decimal sum rejected `(0.6, 0.4, 1e-262144)`, whose exact sum is in range.
Each probability is now converted from its JSON text (via Decimal) to `fractions.Fraction`, and
the rational sum is compared with 99/100 and 101/100. Resource bound: a probability or `noul`
with more than 300,000 decimal places is not used (huge positive values are already outside
[0, 1]); at about 262,000 places the check took 16 ms, 260 ms in the worst case measured.
Tests: the reviewer's case, sums exactly at each bound, a tiny value deciding either side of a
bound, and tiny and huge exponents. This round did not rerun the paid smoke: only the sum and
the range check changed.

## Round 4: fixes for the third verdict

| Blocker | Fix | Tests (`test_findings_round2.py`) |
| --- | --- | --- |
| 1. Classification | The envelope allowlist is gone: unknown top-level fields are ignored. The answer object stays strict, and an `error`, `errors` or `refusal` field still means no answer. The probability sum is exact: Decimals from the JSON text, in a context that traps `Inexact`. | unknown top-level field still scores (price and news); unknown answer field does not; totals one unit inside and outside 0.99 and 1.01 at 2 to 20,000 places |
| 2. Ordering | `drive` merges receipts and scheduled actions by timestamp: nothing received after the next action's time is handled before that action; items received at it come first. | overdue warm and snapshot with an identity mismatch at κ+1 µs to κ+999 µs: the snapshot dispatches, then the freeze |
| 3. Sizes | The 1,000-digit guard is gone. | `125` = `125.0` = `1.25e2`; large values the same as integer, `.0` and exponent literals |
| 4. Seals | Any unreadable seal of a session that never completed (seal and full download) is a failed attempt, with or without a recorded hash, and is terminally `unsealable` after the fifth retry. A completed session whose seal breaks later is left to the readiness and run checks. | interrupted before download, then truncated, edited, deleted or replaced by a directory; completed-then-broken |

**One parser limit remains, to decide if you disagree.** A raw length limit alone cannot stop
`1e999999999` (short text, 400 MB integer). So `parse_json` refuses a number of 10^4300 or more in
any notation, which is Python's own limit for integer literals and for turning an int back into
text. The whole document fails (a reported bad frame or failed download unit); no single quote is
silently dropped.

Smoke on this code: 32 of 32 calls scored, price calls sent 6-14 ms after κ, $0.00038. Total
reported spend $0.0025. Tests: 1,338 passed, none skipped.

## Round 3: fixes for the second verdict

| Finding | Structural fix | Generated tests (`test_findings_round2.py`) |
| --- | --- | --- |
| 1. Branch did not merge | Merged `origin/main`; conflicts in `README.md`, `pyproject.toml`, `uv.lock`, `decision.py` resolved. | `ci-local` on the merge |
| 2. Writes before M0 | Only `store.py`, `shadowlog.py` and `gate.py` open anything for writing, each through a `Permit`. The evaluation log cannot be opened without a valid M0. `ShadowLog.rows` accepts one SELECT only. A symlinked data root is refused. M0 field sets are exact and contradictions are refused (rules in `gate.py`). | AST scan of every non-harness module for write constructs, with the scan itself tested; 11 write statements against `rows`; every M0 field mutated and removed; contradiction cases |
| 3. Key in a parse error | Parsing happens inside the scrubber; an argument containing a key is refused before parsing; a parse error never repeats what was typed; no abbreviations. | every subcommand, the key (and a fragment) in every position, output, file names and file bytes scanned |
| 4a. Same-instant order across drains | `Inbox.drain` releases a receipt instant only once it is over, so all its items are handled together, by dispatch order. | every publish order x drain split |
| 4b. Second implementation of rules | `simulator.ineligibility` and `simulator.commit_outage` (extracted from T-0003's methods) are the only eligibility and outage rules; the recorder, after-close job and simulator call them. | no other definition exists; recorder swept at κ, κ+100 ms, σ, 1,000 ms ±1 µs |
| 4c. Classification | Probabilities are summed as exact decimals (`1 ± 0.01` means that); any field outside the documented envelope means no answer. | totals around 0.99 and 1.01; unknown fields |
| 4d. Deadlines | The bot clock is never re-anchored, so latency and cutoffs are one monotonic timeline (wall offset is only logged). The watchdog starts before the send check, nothing runs between check and write, and a news send holds a lock that any status change needs. | clock steps; time passing in the old gap; freeze during a write |
| 5. Sizes above int64 | Python `int` of any size, stored as exact text. One resource guard: a value of more than 1,000 digits is invalid. | 2^63−1, 2^63, 2^64+1, 2^70, through disk |
| 6. Unreadable seal | A seal file must be fully readable and well-formed to be recorded; no execution download without a seal just read; each failure is a retry; `unsealable` after the fifth. `sample_day` also needs a complete download. | 12 unusable seals |

**For the simulator:** `afterclose.sealed_written_at(log, paths, day)` returns `{(symbol, i):
epoch ns | None}` from the sealed log only, and raises `SealError` without a matching seal.
**A2** is implemented in `tests/test_sim_appendix.py` (no longer skipped).

§3.3 has no second implementation to import: main's simulator takes already-classified answers.
`decision.classify` is the only one, and calibration and replay should call it.

Smoke on this code: 32 of 32 calls scored, price calls sent 4-13 ms after κ, $0.00038. A key-name
probe cost $0.000087. Total reported spend: $0.0021. Tests: 1,277 passed, none skipped.

## Changes after review (round 2)

Plan v1.1 was read from `origin/t-0005-plan-clarifications` (still in review).

| Finding | Fix | Tests |
| --- | --- | --- |
| 1. M0 bypasses | One gate: `gate.Permit`, issued only by `authorize`. `store.write_table`, `store.write_json` and `ShadowLog` take it and check every path, row timestamp, session and snapshot; `run_session`, `SessionRunner`, `download` and `after_close` take it too. Pins, feed and entitlement come from M0, not the caller. M0 must be a regular, unlinked file at `data/manifest/M0.json`; format checks are much stricter (below). | `test_findings_gate.py`: 34 bad manifests x every library entry point and every command; smoke with a valid M0; permit cannot be hand-made; structure test for writers |
| 1b. Rows outside the request (reviewer 2) | Market rows outside the requested interval fail the unit; the writer also refuses window timestamps without M0. | boundary sweep, with and without M0 |
| 2. Credential leak | `redact.py`: one scrubber for stdout, stderr, log records, uncaught exceptions and every stored string; feed text is scrubbed on arrival, before any model sees it. SDK and websocket loggers are silenced; the stream's connect and auth are overridden so server text never enters an exception. | `test_findings_leaks.py`: the real `alpaca-py` run loop against 8 echoing server failures; REST errors; guard; planted keys followed into Parquet, DuckDB and JSON bytes and values |
| Redirects (reviewer 7) | The websocket never follows a redirect. | all six redirect codes |
| 3. Refusal became a score | Any `error`, `errors` or `refusal` field, an undocumented answer field, or an unexpected question means no answer. | 26 body classes through classifier and runner; statuses |
| 4. Cutoff, ordering, identity | `SteadyClock` (monotonic, never backwards; wall corrections taken in only between snapshots). Receipt time is read and published under one lock; processing is by receipt, then dispatch order. Step 1.1 eligibility (written case, dispatched call, `[κ, κ+100ms]`, `(κ, σ]`, `e ≤ r ≤ e+1000ms`). C3: the freeze time comes from the calendar at receipt, independent of uptime. | microsecond sweeps with an integer oracle (eligibility, cutoff, next κ); wall-step; reordering; fixture-26 style outage |
| 5. C5 decimals | JSON text → `Decimal` by one parser for REST (a response hook on `alpaca-py`) and for the streams, which now use JSON frames instead of msgpack. Stored as exact text (`VARCHAR`), with an exact `valid` flag on quotes. Floats are refused by the writer. Only feature arithmetic converts to float. | `…345678` vs `…345679` and 2^53+1 through the real REST client path and live frames to disk; non-finite and non-numeric values |
| 6. C8.5 completion | The record is written, then stamped; completed at or after σ it is removed, no calls or decisions. | σ−1ms … σ+1ms |
| 6. C8.6 frozen queue | Queued pairs are dropped at the freeze, none are added, and the send check refuses. | yes |
| 6. C8.7 expiry | Checked at the send instant (`may_send`), strictly before r+10 min. | ±1 µs |
| 6. C8.9 timeout | The receipt time is re-checked after the read; over 1,000 ms is a timeout with the body discarded. | 999, 1000, 1001, 5000 ms |
| README cap | $20 (D-0027). | |

Not changed: reviewer finding 8 (`>` inside a quoted HTML attribute). The code follows plan v1.1
C8.3 exactly, which the verdict says is not a conformance blocker if v1.1 is approved. If v1.1 is
dropped, this needs a decision.

Mutation check: switching off the gate, the scrubber, the error-field rule, receipt ordering, the
steady clock, exact parsing, the completion check, the κ bound and the late-body check each makes
the matching tests fail.

### M0 format expected from T-0006 (stricter than round 1)

Documented at the top of `src/tradebot/gate.py`. It now requires per-model `endpoint_listing` with
the pin following §3.4, an identity naming the pinned provider, probe lines containing
`outcome: EXEC_FEED = <feed>`, thresholds keyed `<model>|no_news`, `<model>|news` and `b3`, and a
`b4_no_news` record. These field names are this task's choice of encoding for plan §6.2, not a
decision; T-0006 should follow them or change both. **A checksum cannot prove who wrote M0**; the
checks refuse incomplete or self-contradicting manifests, not a careful forgery.

### Rules settled after round 2 (applied before re-review)

From PR #11 at `ff28214` and the executive's later rulings, which supersede the table above where
they differ (C8.5, C8.6 completion, C5 sizes):

- **C8.5 / step 1.1(a) / step 6.** The snapshot is computed and support decided at κ; the record is
  written on its own thread and DuckDB cursor, and dispatch does not wait. A stamp is taken from
  the steady clock when the commit returns and appended as a completion entry
  (`snapshot_commits`; DuckDB syncs its log on commit). A late record is kept. Eligibility (a) is
  now "snapshot computed at κ". The bot's view at σ is only logged.
- **Outages** are decided only from persisted completion entries: a missing or unreadable entry,
  or a stamp not before σ, is an outage (`afterclose.case_status`).
- **Seal.** After the close and before that session's execution download, the entries are written
  once to `shadow/seals/DATE.completions.json` (fsynced, never replaced) and its SHA-256 recorded
  in the coverage record. `afterclose.sealed_completions` reads only that file and checks the hash;
  later entries are ignored. A session that cannot be sealed (no download) or does not match is
  not a sample day and follows the five-retry rule. **Readiness evaluations and the run must read
  outages through `sealed_completions` + `case_status`.**
- **Unsealable (round 7, `4c2d729`).** A session still without a seal after the fifth retry gets
  `"unsealable": true` in its coverage record: terminal, not a sample day, never retried or
  re-sealed, even if the job is run again for that day.
- **Follow-up for the readiness and run tasks:** read outages only through
  `sealed_completions` + `case_status`; skip `unsealable` sessions without waiting (they still
  count toward D60); at a readiness evaluation a hash mismatch excludes the session, but **at the
  final run it is an integrity failure that stops the run** (`4c2d729` §7.6). The last is not
  implemented here.
- **Sizes** are read by value (`alpaca_data.size_field`, the one place): a finite integer >= 0 that
  fits int64 (`125`, `125.0`, `1.25e2`) is an int; anything else, or missing, invalidates that record
  only. It is dropped and counted (`invalid_record` events; `invalid_records` in download
  sidecars), not stored.
- Tests: commit stamp at σ−1ms … σ+200ms; commit before σ with the entry written after; late
  commit; failed commit; lost or altered entry; process killed before and after the entry; entry
  after the seal; tampered, deleted and unsealable logs; good and bad size values.
- 765 tests pass. Smoke after the C8.5 and size changes (before the seal, which the smoke run does
  not touch): 32 calls, 31 scored, 1 timeout, 3 cases with no outage, 1,089,827 IEX quotes with no
  invalid record, $0.00038 (total reported over five runs $0.00161).

## Acceptance criteria

1. **Tests and CI, no network or keys.** `uv run pytest`: 1,404 passed. `tests/conftest.py` blocks
   sockets and removes keys. `scripts/ci-local` and the GitHub check: see the PR.
2. **M0 gate and smoke separation:** `test_findings_gate.py`, `test_gate_download.py`.
3. **Snapshot cutoff, eligibility, identity, news:** `test_runner.py`,
   `test_findings_decisions.py`; `test_one_session_end_to_end_with_real_threads` runs a whole
   evaluation session with real threads (send window widened to 600 ms there so shared CI cannot
   flake it).
4. **Request bodies:** `test_price_request_is_the_plans_body` and
   `test_news_request_is_the_plans_body` compare with the plan's JSON blocks, values and key order.
5. **Live smoke test:** below.
6. **Nothing sensitive committed.** `data/` is gitignored; tests use synthetic values and keys.
7. `scripts/work-check lint`: see How to verify.

## Live smoke test (2026-12-03, `scripts/shadow-session smoke --smoke`, round-2 code)

AAPL, bars 60-62 of the **pre-window** session 2026-10-15, receipt times assumed, replayed in real
time through the live runner, with real endpoint listings, key check and model calls, plus 65 s of
the real stream code (now JSON) against Alpaca's test stream:

- test stream: 1 subscription acknowledgement, 1 bar, 13 quotes;
- history downloaded through the exact parser: 25 earlier sessions, then the day's bars, quotes, news;
- endpoint pins HTTP 200 for all four (`typesafe`, `cloudflare`, `liquid`, `perplexity`);
- snapshots: 3 of 3 decidable, news-covered, in support;
- price calls: 24 sent 10-17 ms after κ; all 24 scored; latency min 183 / median 247 / max 502 ms;
- news calls: 8 of 8 used; latency min 180 / median 288 / max 565 ms;
- served identities (model, provider): `typesafe/jev-1.14-20261014`, TypeSafe;
  `cloudflare/clef-flash`, Cloudflare; `liquid/d1.2-20261116`, Liquid;
  `perplexity/pplx-decider-v1.2-20261016`, Perplexity;
- spend: $0.00038 this run; **$0.00123 reported over all four runs** (timed-out calls, which the
  first three runs had, report none).

All real answers passed the stricter classification. Also checked, free: the pre-window SIP quote
download for AAPL 2026-10-15 (923,334 rows, 41 s, peak 433 MB) and its coverage (349 of 349 fresh).
An offline timing check from round 1 (10 symbols) built 80 calls in about 3.5 ms.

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

`gate.manifest_hash(body)` computes M0's hash. `decision.choose_pin`, `decision.classify`,
`question.price_request`/`news_request`, `features.plan_features`, `news.plan_news_features` and
`download` are meant for calibration to reuse.

## Limitations and follow-ups

- **Not exercised live:** the IEX bar/quote stream and news stream with real symbols, and 80
  concurrent calls to OpenRouter. Doing so before M0 would be window data or exceed the smoke
  scope. The first real session is the first full test; check its counts the same day.
- `alpaca-py` internals are used (stream connect, auth, subscribe, consume; the REST session's
  response hook), hence the exact version pin.
- Real IEX/news JSON frames have not been seen by this code; only the test stream has.
- Price calls are handed to 80 workers in the plan's order, but wire order between threads is not
  guaranteed.
- Redaction knows the keys in the environment or registered at start-up, and their 8-character
  fragments; it cannot recognise an encoded form of a key.
- A stream that cannot authenticate (for example, a second connection to the account) is retried
  by `alpaca-py` and shows up as warnings and as undecidable cases, not as a startup refusal.
- `caffeinate -s` only holds on AC power; a closed lid or empty battery still stops the session.
- A mid-session restart does not backfill: bars the bot did not receive count as missing (§2), so
  `vwap_dist_bps` and returns near the gap differ from history, and cases are news-uncovered for
  60 minutes.
- Follow-up: remove the T-0002 harness functions once nothing imports them.

## Proposals

The ten questions found in round 1 are answered by plan v1.1 rule C8 (PR #11, in review); the code
now follows C8, C3, C5 and step 1.1 as written there. If PR #11 changes a rule before it merges,
the code must follow. The round-1 list, for reference:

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
