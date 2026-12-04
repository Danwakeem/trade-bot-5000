---
task: T-0009
author: worker
---

## Summary

The CI failure was a price call reaching its send check after κ+100 ms on the GitHub runner: a
real-clock budget in a test, on a machine whose speed it did not control. On this Mac the margin
is about 2x (worst of 3,600 sends: 48.5 ms), so no production code changed.

Files changed:
- `tests/test_findings_round2.py`: the one test (5 real-clock repetitions) is replaced by a
  deterministic test on simulated time and one real-clock test that skips loudly on overrun.
- `work/tasks/T-0009-flaky-dispatch-test/measure_dispatch.py`: the margin measurement.

## Acceptance criteria

### 1. Root cause

Run 47239052039, case `[1]`, failed at `assert all(why is None for _, why in sent)`. The two
asserts before it passed: the headline reply was processed before the snapshot and all 8 calls
reached the send check. So setup did not overrun the 2 s lead and the arrival thread did not
fail. At least one call was refused. For a price call dispatched after κ the only refusal is
`unsent_late` (`runner.py`, `may_send`): the send check ran more than 100 ms after κ.

**Not established:** how late it was, or what stalled. The assert discarded the offsets and I did
not reproduce it on Linux. The same path takes about 10-50 ms here, so a stall on the shared
runner (scheduling, or a pause in the long-running pytest process) is the likely explanation,
but that is inference.

### 2. Deterministic test

`test_an_expensive_headline_reply_before_kappa_delays_no_dispatch` now uses a `SimulatedClock`,
the real `drive`, `Dispatcher`, `PersistentCaller` and classifier pool, and a fake connection.
Time passes only while the loop waits for input, or when the loop or a dispatch worker calls
`time.sleep`. It checks: reply before κ, classification submitted to the pool, news call
processed before the snapshot, 8 sends within [κ, κ+100 ms], and all 8 in flight together.

`test_the_expensive_headline_case_on_the_real_clock` keeps one real-clock run. An overrun
(reply not before κ, fewer than 8 send checks, or any after κ+100 ms) raises a warning and a
skip with the offsets, so it appears in pytest's skip count and warnings summary. It never
fails for lateness.

200 repetitions of both (400 runs), no skips:

```
$ uv run --locked --with pytest-repeat pytest -q -p no:cacheprovider tests/test_findings_round2.py \
    -k "delays_no_dispatch or case_on_the_real_clock" --count 200 -rs
........................................                                 [100%]
```
(400 dots, 5 lines of 72 and one of 40, no F or s; 6 min 50 s wall time. The repository's `-q` plus this one suppresses the count line.)

Deliberate regressions, each applied to `src/` alone and then reverted:

| Mutation | Deterministic test | Real-clock test |
| --- | --- | --- |
| `time.sleep(0.15)` in `Dispatcher.dispatch` | FAIL (0 of 8 sent) | loud skip, 166 ms |
| `time.sleep(0.15)` in the price worker | FAIL (0 of 8 sent) | loud skip, 161 ms |
| `time.sleep(0.15)` in `SessionRunner.snapshot` | FAIL (0 of 8 sent) | loud skip, 166 ms |
| every job queued on one worker | FAIL (1 of 8 sent) | not shown |
| classification never submitted to the pool | FAIL (`pooled[0] is None`) | not shown |

### 3. Real-clock margin on this Mac

14 cores, 15 bar closes per condition, 80 price calls each (10 symbols, 4 models, both
variants), 80 workers. Only the network is fake (a local socket pair). Offsets are the time of
the send check after κ, in ms. Study 1's calibration jobs were running; load average was
6.5 at the start and 9.9 at the end.

| Condition | p50 | p90 | p99 | max | over 100 ms |
| --- | --- | --- | --- | --- | --- |
| host as it was | 19.5 | 22.9 | 48.1 | 48.5 | 0 / 1200 |
| classifier pool and a receive thread busy | 14.1 | 18.5 | 20.2 | 20.5 | 0 / 1200 |
| same, plus 14 CPU-burning processes | 12.8 | 20.6 | 22.9 | 23.7 | 0 / 1200 |

The worst case uses under half the budget. The added load did not make it worse; with 15 bars
per condition the differences between rows are noise, not an effect of load.

### 4. Checks

See the PR: `scripts/ci-local` output is in a PR comment, and GitHub checks run on the head.

## How to verify

```bash
uv run --locked pytest -q tests/test_findings_round2.py -k "delays_no_dispatch or case_on_the_real_clock" -rs
uv run --locked --with pytest-repeat pytest -q tests/test_findings_round2.py \
  -k "delays_no_dispatch or case_on_the_real_clock" --count 200 -rs
uv run --locked python work/tasks/T-0009-flaky-dispatch-test/measure_dispatch.py 15  # ~5 min, loads every core
scripts/ci-local
```
For a mutation, add `time.sleep(0.15)` at the top of `Dispatcher.dispatch` in
`src/tradebot/shadow.py`, run the first command, and revert.

## Founder actions

none

## Limitations and follow-ups

- The deterministic test sees delays expressed as `time.sleep` on the loop or worker threads,
  plus serialisation and in-process classification. It does not see a delay by another means
  (busy CPU, `Event.wait`, a blocking lock or I/O). The real-clock test reports those only as a
  skip, so **a repeated REAL-CLOCK DISPATCH OVERRUN warning needs a look**.
- The measurement does not cover: real TLS and network writes, the real stream thread (a
  stand-in parses frames at about 2,000/s), a garbage-collection pause in a process that has
  recorded for hours (each measured bar ran on a young process with a small heap),
  or macOS sleep and power throttling. Shadow sessions record `unsent_late` per call,
  so the first sessions measure the real thing; check that count after Monday 2026-12-07.
- CI can stay green when the real-clock check skips, so a persistent delay that the
  deterministic test cannot see may merge. Production `unsent_late` counts are the real
  safeguard.
- Other real-time budgets remain in this test file (for example
  `test_classifying_any_reply_is_cheap`, under 10 ms). They were not part of this task.

## Proposals

none
