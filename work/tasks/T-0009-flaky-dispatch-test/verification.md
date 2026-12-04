---
task: T-0009
reviewer: independent reviewer
verdict: pass-with-notes
---

## Criteria

1. **Root cause — pass.** `scripts/agent-gh run view 47239052039 --repo Danwakeem/trade-bot-5000 --log-failed` shows case `[1]` passed the news-row and eight-send-check assertions and failed at `all(why is None ...)`. At that SHA, `shadow.drive` invokes the snapshot action only once its event is overdue, the same `SteadyClock` is monotonic, and the fake caller supplies its timestamp directly to `may_send`. The only price-call refusal at or after κ is `unsent_late` (`runner.py:482–488`; `clock.py:86–95`). The old arrival thread's assertion preceded publishing the only news reply, so it could not have failed and still produced the observed row. This establishes a missed send check, not the duration or source of the stall. `result.md:27–30` marks shared-runner scheduling or a process pause as inference.
2. **Deterministic test — pass.** `LateInbox` advances simulated time on waits (`tests/test_findings_round2.py:530–537`); the new test instruments `time.sleep` for the driver and dispatch workers and checks eight requests and their overlap (`:1052–1122`). Independently ran `uv run --offline --locked --with pytest-repeat pytest -o addopts='' -q -p no:cacheprovider tests/test_findings_round2.py::test_an_expensive_headline_reply_before_kappa_delays_no_dispatch --count 200 -rs`: **200 passed in 4.92 s**. Both injected 150 ms sleeps failed it. The real-clock test is a diagnostic, not a hard timing gate: `warnings.warn` and `pytest.skip` at `:1161–1169` produced both a warning and a counted skip with reply and send offsets. This is visible in test output but can still leave CI green. Non-sleep limits are detailed below.
3. **Mac margin — pass for the measured workload, not a live guarantee.** `uv run --locked python work/tasks/T-0009-flaky-dispatch-test/measure_dispatch.py 1` measured 80 send checks per condition: maxima **23.6 / 11.2 / 16.5 ms**, no overruns, in baseline / classifier and receive load / added CPU burners order. That is consistent with the author's reported 48.5 ms baseline max (51.5 ms headroom) and 23.7 ms heavy-load max (76.3 ms headroom); baseline means no *added* synthetic load, not an idle host. The counts reconcile: 10 × 4 × 2 × 15 = 1,200 checks per condition, 3,600 total. The percentile calculations pool calls, not independent bar closes; the authors report 15 closes per condition and publish no individual offsets, so I did not independently recompute their exact percentiles. The harness observes the timestamp before `request`, not completion of the wire write (`measure_dispatch.py:90–104`; `decision.py:753–758`). It also does not send a headline reply just before κ: it preloads judgments and adds independent pool work (`measure_dispatch.py:60–88,109–116`). That distinction matters because `drive` can wait on the headline future before snapshot (`shadow.py:222–227,258–263`). See the targeted spot check below.
4. **Scope and checks — pass.** Fetched first; branch `t-0009-flaky-dispatch-test` was clean at `7d57fab`, and `git diff --check origin/main` was clean. `git diff --name-status origin/main` showed only `tests/test_findings_round2.py`, the contract, the measurement script and the result; no production changes. `uv run pytest`: **1401 passed**. `scripts/ci-local`: **PASS**, including **1401 passed** in its merge checkout. `scripts/agent-gh pr checks 17 --repo Danwakeem/trade-bot-5000`: both checks passed; logs for runs `47243405577` and `47243413131` identify head `7d57fab`, **1401 passed** each, and no overrun skips.

## Adversarial checks

I used a `git archive HEAD src tests pyproject.toml` scratch copy outside the worktree, one independent mutation at a time, and ran `python -m pytest -o addopts='' -q -p no:cacheprovider -rs tests/test_findings_round2.py -k 'delays_no_dispatch or case_on_the_real_clock'` with `PYTHONPATH` pointing to the scratch `src`.

| Scratch mutation | Simulated clock | Real clock |
| --- | --- | --- |
| `time.sleep(0.15)` before `Dispatcher.dispatch` enqueues jobs | Failed: 0/8 posted | Warned and skipped; checks 153.4–153.6 ms |
| `time.sleep(0.15)` at start of `SessionRunner.snapshot` | Failed: 0/8 posted | Warned and skipped; checks 162.6 ms |
| `time.perf_counter()` busy loop for 150 ms before dispatch enqueues jobs | Passed | Warned and skipped; checks 154.7 ms; pair exited successfully (`1 passed, 1 skipped, 1 warning`) |
| `threading.Event().wait(0.15)` at start of `PersistentCaller.call` | Passed | Passed; the real-clock test substitutes a fake caller |
| Route news items into `later` until `drive` finishes its actions, instead of processing them before the snapshot | Passed | Passed |

For the margin gap, I copied `measure_dispatch.py` to scratch and inserted a second synthetic headline (arrived at κ−3 s) and the test's expensive `A/B/C` exponent reply via `publish_reply` at κ−20 ms. Running that copy with one bar per condition produced actual reply offsets **−11.58 / −16.20 / −19.59 ms** and maximum check offsets **15.8 / 9.7 / 13.1 ms**, with **zero `price:unsent_late`** across the 240 checks. This is a spot check, not a tail estimate. The two short measurement runs together took under two minutes.

## Alignment

The exact `[κ, κ+100 ms]` window is specified by the pre-registered plan §4.1 step 1.1 (`docs/research/edge-test-plan.md:361–367`), not directly by D-0003, which sets the broader cadence and deadlines. Neither changed (D-0025). The test and benchmark use synthetic input and fake connections (local socket pairs in the benchmark); they cannot place orders or reach a live endpoint. No trading keys, paid calls, or study data were used. A missed production send is refused before the request, saved as `unsent_late`, and included in after-close outcome counts (`decision.py:735–737,753–760`; `runner.py:555–557,573–595`; `afterclose.py:223–228`). This makes the simulated-clock blind spot acceptable for this test-only contract as long as the real-clock diagnostic and the session outcome counts are actually reviewed. D-0024's checks were verified; no merge was performed.

## Blocking issues

None.

## Suggestions

- **Assert the special-case ordering directly.** The `invalid_answer` assertion reads the final table, which cannot establish that the reply was processed before snapshot (`tests/test_findings_round2.py:1115–1118`); the deferred-news mutation passed both tests. This is an inherited assertion gap, not a production regression. The adjacent `test_a_reply_at_kappa_still_precedes_the_snapshot` covers generic ordering (`:570–584`), but this fixture should assert the news result was handled by snapshot entry. The invalid answer is processed before the snapshot in the unmutated code but does not itself provide a usable judgment (`runner.py:563–572`).
- **Escalate repeated timing skips.** A single skip on a noisy runner should stay nonblocking. Surface this specific skip prominently in CI and fail or require investigation if it repeats across independent runs; the busy-loop mutation shows a persistent regression can otherwise leave a green check. Monitor `unsent_late` after the first shadow sessions, particularly since the real-clock test bypasses `PersistentCaller` (`tests/test_findings_round2.py:1137–1148`).
- **Qualify the margin claim.** Say “observed send-check headroom in the synthetic workload,” not a 2× production guarantee. For future measurements, include near-κ headlines under load, retain per-bar last-check offsets, and distinguish send-check time from completed writes. The harness does not exercise the real stream, TLS/network backpressure, or an hours-old process; the spot check above does not resolve those limits.
