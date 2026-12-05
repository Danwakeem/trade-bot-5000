---
task: T-0013
author: worker
---

## Summary

**Root cause:** the driver (`shadow.drive`) slept up to κ on one timer of up to 200 ms. Under launchd with `ProcessType` `Standard`, macOS fired such timers up to 150 ms late. A bar survived only if a stream frame happened to arrive and wake the driver; on a quiet feed the snapshot started after the κ+100 ms window and every call was `unsent_late`.

Three changes, none to a plan rule:

1. **Timers:** the driver sleeps only until 400 ms before an event, then waits in 1 ms slices.
2. **Send path (revised after the failed review):** the driver only puts each model's calls on that model's queue and touches no socket. One sender thread per model writes them, non-blocking, on connections already warm. A socket that cannot take its bytes is retried every 2 ms, without holding up the others, until κ+100 ms, then is dropped and the call is `unsent_late` (a missed deadline only). Each connection's own thread does everything that can block (TCP, TLS, reading the reply). A call with no warm connection of its model is `unsent_no_connection`; nothing connects in order to send. A request that cannot be built, or anything that raises, is `client_error:<type>` (a broken write stays `connection_error`); every call of a batch publishes one outcome and no connection stays marked in use. Eligibility is unaffected by these labels. Readiness is checked at κ−8 s and again at κ−2 s, which also rebuilds dropped connections. News and calibration use `PersistentCaller.call`, whose behaviour is unchanged.
3. **GC:** automatic collection is off during the session; a full collection runs at :30 of each minute.

The first version of change 2 had the driver write every request itself. The reviewer showed that one stalled socket then cost 79 other calls (and a reconnect race put setup on the driver). It is gone.

Per the contract's Changes note, `scripts/shadow-schedule` sets `ProcessType` `Interactive` for the session job (after-close stays `Standard`). The live jobs were **not** reinstalled or touched.

Files: `src/tradebot/shadow.py`, `src/tradebot/decision.py` (`ready`, `start`, `receive`, `Send`; the reply-reading half of `call` factored out), `scripts/shadow-schedule` and its test, `README.md`, `tests/dispatch_load.py` (load reproduction), `tests/test_dispatch_latency.py`, `tests/plan_helpers.py`, and setup changes in `tests/test_shadow.py`, `tests/test_findings_round2.py`, `tests/test_news_cutoff.py`: their fake connections are now warmed before a snapshot and the fake callers implement the new calls. Their assertions are unchanged.

## Acceptance criteria

### 1. Root cause, with evidence

**Live data (copy of 2026-12-04; counts and timings only).** 22 of 349 bars had `unsent_late` calls: 11 wholly, 11 partly.

| | bars | commit after κ, median / max ms | quotes received in [κ, κ+100 ms], median |
| --- | --- | --- | --- |
| no late call | 327 | 44 / 113 | 43 |
| any late call | 22 | 104–124 / 550 | 7.5 |

Load just before κ did not differ (median 349 against 324 quotes in the last 500 ms). Late bars had *fewer* frames after κ, so less to wake the driver.

**Isolated timer test** (temporary launchd jobs, own labels, since removed), lateness in ms, median / max:

| wait | terminal | launchd `Standard` | launchd `Interactive` |
| --- | --- | --- | --- |
| one 56 ms wait | 7 / 10 | 142 / 149 | 7.6 / 10.1 |
| 1 ms slices to a deadline | – | 4.2 / 8.4 | 0.8 / 1.4 |

`Nice` 0 with `LowPriorityIO` false added nothing to `Interactive`. A fixed CPU loop took 22–24 ms under all three. A raised thread QoS class and a process latency-QoS tier did not help.

**Reproduction** (today's recorded quotes at their recorded receipt times, real `run_session`, alpaca-py stream and `PersistentCaller` over TLS, as a launchd `Standard` job). Old code, 8 bars: one bar wholly unsent (80 calls); that bar, 67, was also missed live. Its snapshot was entered 145 ms after κ; a `drain` asked to wait about 56 ms returned after 200 ms with no CPU used and no frames. From a terminal the same old code missed nothing (16 bars, max 51 ms), which is why T-0009's measurement did not show it.

**Other candidates:**

- Quote backlog: not the cause (load above).
- GC: not the cause of the reproduced miss (at most 7 ms in any window), but a full collection took 50–77 ms under launchd at 1×, enough to break the window if it landed there.
- Commit / WAL: the late commit follows the late snapshot entry (replayed late bar: snapshot itself 11–21 ms).
- Send path: with only the timer fix, the 1× maximum was still 94 ms (80 threads contending for the interpreter lock); with change 2 it was 27 ms.
- Previous after-close job and dashboard: no after-close job was running during the session hours; the dashboard ran during all reproductions and was not isolated.

**What this does not prove.** 18 of the 22 live bars (11 wholly late, 7 whose first send was already 79 ms or more) fit a late wake-up. The other 4 (i = 77, 145, 173, 368) sent their first calls at 26–57 ms and then stalled mid-dispatch. A GC pause or the old thread contention would explain that; changes 2 and 3 remove both, but the live cause of those 4 is not established.

### 2. Send offsets at 1× and 2×

**The candidate** (as launchd `Interactive` jobs, today's recorded quotes, bars 66–110, every symbol a news bar):

| load | bars | calls expected / sent | unsent | median | p99 | max ms after κ |
| --- | --- | --- | --- | --- | --- | --- |
| 1× | 45 | 3,528 / 3,528 | 0 | 35.3 | 45.8 | **49.7** |
| 2× | 45 | 3,528 / 3,528 | 0 | 38.4 | 50.1 | **52.6** |

3,528 is 8 calls × 441 decidable cases of 450; the live record of the same bars also has 441. The benchmark printed `FAIL` on these two runs only because its new completeness check then assumed 80 calls on every bar; it now counts from decidable cases. No GC fell in a send window.

2× means every recorded quote delivered twice within its frame.

**Earlier code, for context** (not the candidate): old code at 1× under `Standard` lost 1 of 8 bars (max of those sent 94 ms). The first version of this PR missed one whole bar in 89 at 2× under `Standard` (a 97 ms snapshot, 20 ms of it CPU, no GC; main thread off the processor) and none in 45 under `Interactive`. That stall is **not diagnosed**. The candidate was run for 90 bars under `Interactive` without it, which does not show it cannot happen; it concerns the snapshot, which this revision did not change.

**Fault isolation** (`tests/test_dispatch_latency.py`, 80 calls, real local sockets, the plan's κ+100 ms send rule on a simulated clock **held at κ**, so runner speed does not matter). A sender's sleep, other than its 2 ms retry pause, spends that clock; the fake server holds its answers until every call is stamped or has an outcome. For a stalled socket the other 79 are sent and answered while the faulty call is still pending and nothing has connected; only then does the clock pass κ+100 ms and that call alone becomes `unsent_late`. The peak-bar test checks that all 80 are stamped within 100 ms on the same clock.

| fault in one connection | result |
| --- | --- |
| prewarmed socket full, never drains (the reviewer's case; connection 0, 1 and 19) | that call `unsent_late`, 79 sent |
| closed by the server after the last check | that call `unsent_no_connection`, 79 sent, no connect |
| setup that does not finish | that call `unsent_no_connection`, 79 sent, no connect |
| TLS socket full | `push` reports not written, without blocking |

A raise in `may_send`, the write or the pause during a retry, or while building a request, gives that call `client_error`, publishes all 80 and leaves every connection usable on the next bar.

**Mutations** (`Send.push` replaced by a scratch pytest plugin; `shadow.py` untouched), `-k stalled_warm`:

| mutation | result |
| --- | --- |
| holds its sender 200 ms when the socket is full | 3 of 3 fail (slot 0, 1: the faulty call is given up at κ; slot 19: calls besides the faulty one are lost) |
| 1 s blocking write | 3 of 3 fail (slot 0, 1: given up while the clock stood at κ; slot 19: `timeout` instead of `unsent_late`) |

The isolation tests, 200 repetitions each: 2,000 of 2,000 passed. Earlier versions used wall-clock budgets (60 ms, then 100 ms, then a 500 ms rule that let the 200 ms hold pass) and failed or proved nothing on shared CI runners. Wall-clock margin is covered by the in-CI benchmark and the launchd gate.

In the first three the peak bar leaves no spare connection in that model. With fewer calls, a spare warm connection of the model takes the call instead.

### 3. Checks

`pytest` passes. `scripts/ci-local` output and GitHub checks: see the PR.

The driver-timing test fails on the old wait logic (6 of 6 cases). `test_snapshot_to_last_send_under_recorded_rate_load` is the in-CI benchmark: one real-time bar at 1,150 quotes/s with 80 calls, budget 50 ms from snapshot done to last send. It does not include driver wake-up lateness, which the deterministic test covers. Under load at launchd the same span is 14–15 ms median, 20 ms max (5.5 ms median in the rejected single-writer version: the price of the isolation).

### 4. Merge deadline

Due before 2026-12-07 08:00 ET; follows review.

## How to verify

```bash
uv run --locked pytest
bash scripts/shadow-schedule.test.sh
# benchmark on synthetic load; exit 1 if anything is unsent or sent over 60 ms after kappa
uv run --locked python tests/dispatch_load.py --bars 3 --rate 1150
# on a COPY of a recorded day (run as a launchd job to see launchd timing)
uv run --locked python tests/dispatch_load.py --recorded COPY/recorded/date=2026-12-04 --first-bar 66 --bars 22 --scale 2
```

## Founder actions

None. After the merge, for the executive: update the main checkout, then run `scripts/shadow-schedule install` to load the `Interactive` session job, before 2026-12-07 08:25 ET. Changes 1–3 take effect from the updated checkout alone.

## Limitations and follow-ups

- **Follow-up:** the held-clock helper in `tests/test_dispatch_latency.py` counts only a sender's `time.sleep` against the clock. A 200 ms hold made with `select.select(..., 0.2)` still passes. The helper should also count `select` timeouts and check that the sockets a sender writes to are non-blocking.
- The real-clock 35 ms test now reads κ after building the `Dispatcher` and, when a few sends overrun κ+100 ms, skips with a counted warning; it fails on any reply after σ or when most runs overrun.
- The unexplained off-processor stall above. After each session check `unsent_late` and `unsent_no_connection`, distinguishing whole from partial bars.
- The reproduction answers locally; nothing was sent to OpenRouter. One TLS handshake to `openrouter.ai` with no request or key showed TLS 1.2 and an idle connection not readable after 8 s. If OpenRouter's connections did read as closed, those calls would now be `unsent_no_connection`, not slow: **check Monday's first bar**.
- `sent_at` is stamped at the send-rule check, immediately before the first write, as before. The rule is checked again before every retry, so no byte is offered to a socket after κ+100 ms; the kernel's own transmission time is not observed.
- "Written" means accepted by the socket. A connection whose peer vanished silently accepts the write and that one call times out.
- A deadline expiry may be recorded up to a timer's lateness after κ+100 ms; nothing is written then.
- A collection at :30 stops all threads for 60–160 ms; anything received then is stamped that much later. No snapshot or price call is near :30.
- The driver wakes about 200–1,000 times a second for the 400 ms before each event.

## Proposals

- The after-close counts could report the largest send offset and snapshot entry delay per session in the after-close counts, so a shrinking margin is seen before bars are lost.
