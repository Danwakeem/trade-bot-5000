---
task: T-0013
author: worker
---

## Summary

**Root cause:** the driver (`shadow.drive`) slept up to κ on one timer of up to 200 ms. Under launchd with `ProcessType` `Standard`, macOS fired such timers up to 150 ms late. A bar survived only if a stream frame happened to arrive and wake the driver; on a quiet feed the snapshot started after the κ+100 ms window and every call was `unsent_late`.

Three changes, none to a plan rule:

1. **Timers:** the driver sleeps only until 400 ms before an event, then waits in 1 ms slices.
2. **Send path:** the driver writes every price request itself, in plan order, on the connections `warm` opened; worker threads only wait for answers. The per-call watchdog thread now starts after the write. A caller that is busy or not connected still goes to its worker, so a handshake cannot hold up other sends.
3. **GC:** automatic collection is off during the session; a full collection runs at :30 of each minute.

Added at the executive's direction during the task: `scripts/shadow-schedule` now sets `ProcessType` `Interactive` for the session job (after-close stays `Standard`). The live jobs were **not** reinstalled or touched.

Files: `src/tradebot/shadow.py`, `src/tradebot/decision.py` (`ready`, `begin`; `call` = `begin` then wait), `scripts/shadow-schedule` and its test, `README.md`, `tests/dispatch_load.py` (new, load reproduction), `tests/test_dispatch_latency.py` (new), `tests/test_shadow.py` and `tests/test_findings_round2.py` (fake callers gained `ready`; one test's injected delay moved from the watchdog start, which no longer precedes the send check, to connection setup).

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

Offsets after κ in ms; every bar made a news bar (80 calls, the peak); all runs as launchd jobs.

| run | code / `ProcessType` | bars | unsent | p99 | max |
| --- | --- | --- | --- | --- | --- |
| 1× | old / Standard | 8 | 80 | 91 | 94 (of those sent) |
| 1× | new / Standard | 10 | 0 | 26.6 | 27.0 |
| 1× | new / Standard | 22 | 0 | 40.3 | 41.3 |
| 2× | new / Standard | 22 | **80 (one bar)** | 48.9 | 50.0 (of those sent) |
| 2× | new / Standard | 22 | 0 | 45.9 | 46.5 |
| 2× | new / Standard | 45 | 0 | 53.4 | 55.5 |
| 2× | new / Interactive | 45 | 0 | 43.1 | 45.2 |

**One unexplained miss.** In the first 2× run one snapshot took 97 ms, of which 20 ms was CPU, with no GC: the main thread was off the processor. It did not recur in 112 further 2× bars, so it is not diagnosed. Under `Standard` that is 1 of 89 bars at twice today's load; under `Interactive` 0 of 45, which is too few bars to show that the setting prevents it. At 1× no miss was seen with the new code (32 bars).

2× means every recorded quote delivered twice within its frame.

### 3. Checks

`pytest`: 1804 passed. `scripts/ci-local` output and GitHub checks: see the PR.

The new driver-timing test fails on the old wait logic (6 of 6 cases). `test_snapshot_to_last_send_under_recorded_rate_load` is the in-CI benchmark: one real-time bar at 1,150 quotes/s with 80 calls, budget 50 ms from snapshot done to last send, all written by the driver (observed 5 ms). It does not include driver wake-up lateness, which the deterministic test covers.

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

- The unexplained off-processor stall above. Check `unsent_late` counts after Monday's session.
- The reproduction answers locally; nothing was sent to OpenRouter. One TLS handshake to `openrouter.ai` with no request or key showed TLS 1.2 and an idle connection not readable after 8 s, so `ready()` should hold in live use. If it does not, calls take the old per-worker path.
- Writes are now sequential: a write that blocked would delay those behind it, bounded by the 1 s socket timeout.
- A collection at :30 stops all threads for 60–170 ms; anything received then (a headline or its judgment) is stamped that much later. No snapshot or price call is near :30.
- The driver wakes about 200–1,000 times a second for the 400 ms before each event.

## Proposals

- The after-close counts could report the largest send offset and snapshot entry delay per session in the after-close counts, so a shrinking margin is seen before bars are lost.
