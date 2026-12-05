---
task: T-0013
reviewer: independent reviewer (rounds 2–4 by Claude Opus 5.5; earlier rounds kept below)
verdict: pass-with-notes
---

# Round 4 — head `2f02b66` (current verdict: **pass-with-notes**)

Scope: `git diff a741e1f 2f02b66` (`bc8b389`, `2f02b66`): `tests/test_dispatch_latency.py`, `tests/test_findings_round2.py` (one line) and `result.md`. Scratch work went under `$TMPDIR/trade-bot-5000/T-0013-review/`, with mutations applied in-process through a `-p` plugin, so the repository was not edited. No keys; nothing in the main checkout or launchd was touched.

## Criteria

1. **`shadow.py` (and all of `src/`) unchanged since `a741e1f`:** `git diff --quiet a741e1f HEAD -- src/` exits 0. Round 3's code findings and terminal smoke run (32.8 / 39.7 ms) therefore still apply, and the launchd gate does not need re-running.
2. **Round 3 blocker resolved.** `REQUEST_BUDGET` is back to the plan's 100 ms (`tests/test_dispatch_latency.py:78`). `fan_out` runs the send rule on a `SimulatedClock` held at κ. A sender's own sleeps, other than `RETRY_S`, are charged to that clock. Servers answer only after every call is stamped. The fixture asserts the `pending` (faulty) call has no outcome while the clock stands, and only then advances 101 ms (`:152–231`). The peak-bar test checks timing again (`max(rules.sent) <= 100`, `:238–241`), and the stalled case requires `{slot: "unsent_late"}` with `sent_at=None` (`:245–251`). The guards (`until`, 30 s) are hang guards only. **Mutations, run by me:**

   | Mutation of the production send path | peak | stalled[0] | stalled[1] | stalled[19] | stale | never connects |
   | --- | --- | --- | --- | --- | --- | --- |
   | none | pass | pass | pass | pass | pass | pass |
   | `Send.push` holds 200 ms with `time.sleep` when the socket is full (my round 3 mutant) | pass | **FAIL** | **FAIL** | **FAIL** | pass | pass |
   | Blocking write: `Send` leaves the 1 s socket timeout (the round 1 defect) | pass | **FAIL** | **FAIL** | **FAIL** | pass | pass |
   | Same 200 ms hold via `select.select([], [sock], [], 0.2)` instead of `sleep` | pass | pass | pass | pass | pass | pass |

   The two requested mutations fail all three stalled-socket cases. The other three tests have no full socket, so the mutations don't trigger there. The last row is a **gap, not a blocker**; see note 1.
3. **Leak fix correct.** `test_an_ordinary_reply_ready_35ms_before_sigma_is_always_eligible` builds `Dispatcher(None, …, workers=0)` in each of its 25 runs (`tests/test_findings_round2.py:1230`). Since this PR, that means 0 connection slots but 4 sender threads each (`shadow.py:138–150`). `stop()` puts `None` on every outbox and joins the senders; there are no slot or news threads to join (`shadow.py:345`). It is now called once per run, after the caller threads join (`:1258`). On main, `workers=0` started no threads, so the leak was this PR's, and the fix matches it.
4. **Repeats and checks.** 100× the isolation set (stalled ×3, stale, never connects, peak, raise ×3, cannot-be-built), run concurrently with `scripts/ci-local` to load the machine: **1,000/1,000 passed**. `scripts/ci-local` on `2f02b66`: `ci-local: PASS`, `1816 passed in 102.55s`. GitHub PR #25 on `2f02b66`: both `work-check (ubuntu-latest)` runs pass (runs 47488409809, 47488415113).

## The 35 ms real-clock test: a flake risk, introduced by this PR

- **Evidence.** It failed on CI at `f16d9be` (run 47480679310) and at `bc8b389` (run 47487364752). Both times it was **run 12 of 25**, with verdict `sent_late` (send more than 100 ms after κ), while the reply was 34.9 and 28.9 ms *before* σ. The receipt side the test is about was fine; the send side overran. Main's last 15 CI runs are all green.
- **Cause (inferred from code, not measured on CI).** The test takes `kappa = clock.now()` *before* constructing the `Dispatcher` (`:1225–1230`). Since this PR, construction starts 4 threads, so the timed κ→send window now includes thread spawns. The same run index failing twice suggests something deterministic, such as a cyclic-GC collection triggered by allocation count. The leaked threads (fixed) and objects made that worse. Two green runs since the fix are not evidence the risk is gone.
- **Recommendation (test-only; no `shadow.py` change, no gate re-run).** (a) Take κ after the `Dispatcher` is built: in production it exists long before κ, so its construction is setup, not dispatch. (b) As in the T-0009 sibling (`tests/test_findings_round2.py:1171–1209`), turn a **send-side overrun** into a counted skip: `warnings.warn` with the per-run offsets, then `pytest.skip`. Keep a hard failure for any `after_sigma` verdict, and for a majority of late runs, because a structural regression (classification blocking the loop) would make every run late. Do this before merging if time allows, so a CI flake cannot hold up Monday's merge.

## Notes (non-blocking)

1. **The held clock sees only holds that go through `time.sleep`.** A 200 ms wait done with `select` (or a short socket timeout, `Event.wait`, or CPU work) on a full socket in the first pass delays the model's other calls in real time but not on the held clock. It passes all six tests (row 4 above). The production code has no such wait: the retry loop runs only after the first pass and pauses with `time.sleep(RETRY_S)`, as reviewed in rounds 2–3. Wall-clock margin stays with the in-CI 50 ms benchmark and the launchd gate. A cheap follow-up: in `fan_out`, also charge `select.select` timeouts in sender threads to the clock, and assert `send.sock.gettimeout() == 0` at the first push.
2. Carried over: the D-0025 / plan §10 question about the live-session aggregates quoted in `contract.md` and `result.md` is for the executive.

## Before Monday 2026-12-07 08:25 ET

- Optional but recommended: the 35 ms test change above, which is test-only. Then green CI, merge before 08:00 ET, and `scripts/shadow-schedule install`. Confirm the session job loads with `ProcessType` `Interactive`.
- No launchd gate re-run is needed: `src/` is unchanged since round 3.
- On the first bars, watch per model and per bar for `unsent_late`, `unsent_no_connection` (all 20 of one model at once points to stale OpenRouter connections) and `client_error:*`, plus `price … error` lines on stderr. The worst send offset per bar should stay under about 60 ms.

---

# Round 3 — head `a741e1f` (superseded by round 4; its blocker is resolved)

Scope: only `git diff 1442829 a741e1f` (`f16d9be`, `2fbb15a`, `c858a46`, `a741e1f`): `src/tradebot/shadow.py`, `tests/test_dispatch_latency.py`, `README.md` and `result.md`. Fixtures were scratch-only, under `$TMPDIR/trade-bot-5000/T-0013-review/`, on local socketpairs and loopback, with no keys. Nothing in the main checkout or launchd was touched.

## Criteria

1. **The two round 2 notes: fixed correctly.**
   - **Every call gets one outcome.** `_write` (`shadow.py:232–283`) tracks `unsent`, `held` and `done` by job index. Its `finally` publishes exactly one outcome for every job not in `done`, and drops every connection still held. `_push` (`shadow.py:285–305`) moves a job to `done` only after the connection's thread owns it (`work.put`) or after `caller.failed` has published. I found no path that publishes twice: if a publish inside `failed` raises, `inbox.put` is the last step, so nothing was emitted, and `finally` publishes once. `_sender` can no longer die from an `Exception`, because `_write` catches everything in its body and in its `finally`.
   - **Labels.** `unsent_no_connection` is used when `_take` finds no warm connection (stale ones are dropped first). `client_error:<type>` is used when building the request raises, or when anything raises mid-batch. `unsent_late` now comes only from `runner.may_send`, either at `start` or at a retry past κ+100 ms. A broken write remains `connection_error` via `caller.failed`. All of these have `body=None`, so eligibility is unchanged (`runner.py:537`). The new tests cover a raise in `may_send`, in `push` and in the pause, and a request that cannot be built: all 80 calls published, and all 80 connections warm again afterwards (`tests/test_dispatch_latency.py:254–305`). Minor: "every slot busy" is also labelled `unsent_no_connection`, which is accurate enough.
2. **`select` → fixed 2 ms pause (unrequested): acceptable, and slightly better.** The pause runs only on the faulty model's sender, after that model's first pass has written every other job (`shadow.py:260–264`). `time.sleep` releases the GIL, so it cannot delay another model. CPU: at most about 50 wake-ups per full socket per bar (100 ms / 2 ms). The old `select` could spin with the GIL held whenever a socket read writable but took nothing (TLS `SSLWantReadError`); the pause removes that. The cost: a socket that drains is retried up to about 2 ms, plus timer lateness (about 1 ms under `Interactive`), later than with `select`, and only for that call. In the stalled and stale cases on this Mac, the other models' worst send offset was the same as in healthy runs (table below).
3. **The 500 ms test bound: does not guard the requirement. BLOCKING.** `REQUEST_BUDGET = ms(500)` is the send rule the isolation tests run (`tests/test_dispatch_latency.py:78–83 (`REQUEST_BUDGET` at line 80)`). The `max(...) < 60` assertions were removed, including from `test_every_call_of_the_peak_bar_leaves_on_time`, which no longer checks on-time at all. **Mutation test** (`mut.py`): `Send.push` patched to block the model's sender for 200 ms whenever the socket is full, a short-blocking-write regression. `fan_out("stalled", 1)` with the shipped 500 ms rule: the faulty call is the only failure, other calls go out up to **212.9 ms** after κ, and the shipped assertions **PASS**. The same mutant under the plan's 100 ms rule: **19 failures** (18 healthy calls lost). The round 1 reconnect race (160 ms of inline setup) is the same class, and it is caught only by the separate `during == []` check. In short, the test now catches only stalls longer than 500 ms, while the requirement is 100 ms.
4. **Flakes: test timing, not an isolation defect.**
   - **200× locally.** A pytest plugin repeated `stalled_warm[0,1,19]`, `stale_connection`, `never_comes_up`, `peak_bar`, `raise_while[3]` and `cannot_be_built` 200 times each: **2,000/2,000 passed**, `exit=0`.
   - **Isolation on the plan's 100 ms rule** (`iso.py`, the shipped `fan_out` with a 100 ms `Rules`; "extra losses" means failures beyond the faulty call):

     | Condition | Scenario | Runs | Extra losses | Other models' worst send, p50 / p99 / max (ms) |
     | --- | --- | --- | --- | --- |
     | idle | healthy | 70 | 0 | 8.1 / 9.1 / 9.1 |
     | idle | stalled[1] | 70 | 0 | 8.1 / 9.0 / 9.2 |
     | idle | stale[3] | 70 | 0 | 8.2 / 9.2 / 9.5 |
     | 14 × `yes` on 14 cores | healthy | 60 | 0 | 9.3 / 48.3 / **54.4** |
     | 14 × `yes` on 14 cores | stalled[1] | 60 | 0 | 9.3 / 35.5 / 36.1 |
     | 14 × `yes` on 14 cores | stale[3] | 60 | 0 | 9.3 / 39.5 / 40.8 |

     Under saturation the tail grows the same with or without a fault; the healthy run had the worst maximum. The fault adds nothing measurable.
   - **CI logs.** `47481107609`: `stalled[1]` failed with others' max **85.6 ms** under the old `< 60` bound. `47481873030` (`c858a46`, 100 ms rule): **35 calls** past 100 ms. `47480679310`: the unchanged real-clock headline test, `sent_late` at 34.91 ms. All three are wall-clock assertions on shared 2-vCPU runners, with about 165 threads (80 connection threads, 4 senders and 80 fake-server threads). The third failure is in a test this round did not touch. Together with the local data, the flakes point to runner scheduling, not cross-model blocking. The live-session equivalent of runner starvation is the launchd gate, not these tests.
5. **Load, terminal smoke on `a741e1f`.** `dispatch_load.run(bars=2, rate=1150, preroll_s=4)`. 1×: 160/160 calls, 0 unsent, median 25.2 / max **32.8 ms**. 2×: 160/160, 0 unsent, median 29.3 / max **39.7 ms**. In line with round 2 on `1442829` (29.0 / 37.1 ms).

## Blocking issues (round 3)

1. **The isolation tests must check the 100 ms requirement deterministically, not with a looser wall-clock bound.** A suggested shape: run `may_send` on a `SimulatedClock` held at κ. Wait, with a hang guard only, until the 79 healthy calls have been stamped. Then assert the faulty call has **no outcome yet** and that nothing connected. Only then advance the clock past κ+100 ms, and assert the faulty call becomes `unsent_late` with `sent_at=None`. That checks the structure (others never wait for the faulty socket) independently of runner speed. Acceptance: the 200 ms blocking-push mutant above, and a 1 s blocking write, must fail the new test. `test_every_call_of_the_peak_bar_leaves_on_time` should either get its on-time check back the same way or be renamed. Wall-clock margin stays with the in-CI 50 ms benchmark and the launchd gate.

## Before Monday 2026-12-07 08:25 ET

- Fix blocker 1 (test only; no production code change is needed). Then do a narrow round 4 review of that diff, get green CI, and merge before 08:00 ET. If that can't happen, escalate by Sunday 18:00 ET per the contract. On the code alone, `a741e1f` is in my view safe to run; the blocker is about the regression guard, not the behaviour.
- **The launchd 1×/2× gate does not need re-running for the `select` change.** The retry loop runs only when a socket is full, which never happens on the gate's loopback servers. The happy path differs from `1442829` only by dict bookkeeping and `try`/`finally`, and the terminal smoke run is unchanged (32.8 / 39.7 ms). Re-run it only if the round 4 fix touches `shadow.py`.
- After install, confirm the session job is `ProcessType` `Interactive`. On the first bars, watch per model and per bar for `unsent_late` (timing), `unsent_no_connection` (stale OpenRouter connections, all 20 of a model at once) and `client_error:*` / `price … error` on stderr. The worst send offset per bar should stay under about 60 ms.

---

# Round 2 — head `1442829` (superseded by round 3)

Scope: the round 1 blocker (one connection could cost a whole bar) and the rework that answers it. Diffed against `origin/main` (`e993a98`) after `git fetch`. Fixtures were scratch-only, under `$TMPDIR/trade-bot-5000/T-0013-review/` (`adv.py`, `load.py`), using local socketpairs and loopback; no keys, no main-checkout `data/`, no launchd jobs.

## Criteria

1. **Round 1 blocker 1 (one connection blocks the bar): fixed.** `Dispatcher.dispatch` only puts each model's jobs on that model's outbox (`src/tradebot/shadow.py:165–170`). Per-model senders write with `Send.push` on `settimeout(0)` sockets (`decision.py:860–880`) and retry full sockets in one `select` loop. Before every retry they call `may_send`, so nothing is offered after κ+100 ms (`shadow.py:247–258`). Setup and TLS run only in `_prepare` on each connection's own thread (`shadow.py:174–201`). `_take` never connects; a slot found stale is dropped and the next warm slot of the same model is tried (`shadow.py:210–225`). Adversarial results are below. In every case the driver's `dispatch` took 0.01–0.02 ms, and no fault in one model delayed another beyond normal jitter (max 10.8 ms).
2. **Plan v1.3 §4.1 step 1.1 rules: unchanged.** `git diff --stat origin/main...HEAD` touches neither `runner.py` nor `simulator.py`. `may_send` (`runner.py:482–495`), `ineligibility` (`simulator.py`), the 1,000 ms check in `_read` (`decision.py:828–842`, moved verbatim from `call`) and the identity/`dispatched` inputs to `on_result` (`runner.py:521–536`) are main's. `PersistentCaller.start` stamps `sent_at` immediately before `may_send`, exactly as `call` does; retries re-check the rule against the clock. `unsent_late` outcomes carry `sent_at=None`, so they stay ineligible and model-local (plan §4.1). **Labelling note (non-blocking):** when a model has no warm connection, or building the request raises, the call is also labelled `unsent_late` (`shadow.py:232,239`); on main these were `unsent_no_connection` and `client_error:*`. Such a call is never sent, so "not sent by κ+100 ms" is literally true and eligibility is unaffected, but transport and timing losses become indistinguishable in the counts (see Suggestions).
3. **News and calibration paths: unchanged.** News workers still use `Dispatcher._call` → `PersistentCaller.call` (`shadow.py:280–311`), with `send_lock` only for news (`runner.py:310–311`). Calibration uses `self._caller.call(...)` (`calibrate.py:233`). `call` is main's code, with the reply read and failure handling extracted into `_read`/`_failed` without semantic change (diff `decision.py:743–770`).
4. **Edited existing tests: assertions kept.** `git diff origin/main...HEAD -- tests/test_shadow.py tests/test_findings_round2.py tests/test_news_cutoff.py` changes only fakes (`start`/`receive`/`ready` added via `plan_helpers.Warm`) and adds `warm_up(...)` setup; no `assert` line is removed or changed. Round 1's watchdog-placement concern is resolved: `test_findings_round2.py:740–759` is now identical to main.
5. **Resources: clean.** In each adversarial scenario, `threading.active_count()` went back to its pre-dispatcher value (1→1) and the `/dev/fd` count went back to baseline (4→4) after `Dispatcher.stop()`. Every client-side socket had `fileno() == -1`, including dropped and stalled ones. `stop()` drains senders first, then sends `None` to each connection thread, and each thread closes its caller (`shadow.py:178–184,314–324`).
6. **Checks: pass.** `scripts/ci-local` on head `1442829`: `ci-local: PASS`, `1812 passed in 105.38s`, 7 of 7 steps PASS or N/A, 2:37 total. GitHub PR #25: both `work-check (ubuntu-latest)` runs `pass` (jobs 145541506105, 145541537351); `headRefOid` `1442829…`, `MERGEABLE`.
7. **Load (terminal smoke only, < 3 min each).** `dispatch_load.run(bars=3, rate=1150, scale=1, preroll_s=4)`: 240/240 calls, 0 unsent, send offset median 23.1 / p99 28.8 / max **29.0 ms**. `scale=2, bars=2`: 160/160, 0 unsent, median 28.2 / max **37.1 ms**. I did not rerun the launchd `Interactive` gate, which the brief kept off-limits; the author's 49.7 / 52.6 ms launchd maxima (`result.md:58–65`) are unverified by me. The isolation costs about 15–20 ms per send compared with round 1's single writer (7 ms). Margin to 100 ms remains about 47 ms on the author's launchd figures.

## Adversarial checks (round 2)

All use the real `Dispatcher` and `PersistentCaller` with 20 slots per model on real socketpairs, the plan's send rule on `SteadyClock`, and 8 KB request bodies. Peers answer after 200 ms.

| Scenario | Driver | Published | Failures | Max send offset per model (ms) |
| --- | --- | --- | --- | --- |
| Partial write then stall (m0 slot 0; observed push 8176→5176 bytes left, then blocked) | 0.02 ms | 80/80 | that call `unsent_late`; slot dropped (`cold`) | 3.4 / 3.6 / 5.5 / 5.9 |
| Two models stalled at once (m0 s0, m1 s20) | 0.02 ms | 80/80 | 2 × `unsent_late` | 8.4 / 6.0 / 7.3 / 8.7 |
| Three senders spinning: `select` writable but every write raises `SSLWantReadError` (s0, s20, s40) | 0.02 ms | 80/80 | 3 × `unsent_late` | 9.9 / 8.5 / 6.6 / 10.8 |
| Every m0 connection stalled (20 slots) | 0.02 ms | 80/80 | 20 × `unsent_late` (m0 only) | m0 n/a / 8.0 / 7.3 / 6.0 |
| `may_send` raises on first check (job 0) | 0.02 ms | 80/80 | `unsent_late` (sender survives) | 9.1 / 5.4 / 7.6 / 10.1 |
| Stalled m0 s0 **and** `may_send` raises on the retry | 0.02 ms | **79/80** | one outcome never published | 5.0 / 9.3 / 8.6 / 8.9 |
| Fallback is itself stale (1 call per model; m0 slots 0 and 1 closed by peer after warm) | 0.01 ms | 4/4 | none; slot 2 used, 0 and 1 dropped | ≤ 0.3 |
| All m0 slots stale (2 calls per model) | 0.02 ms | 8/8 | m0's 2 × `unsent_late`; nothing connected on the send path | — |
| Peak bar with m0 s0 and m1 s20, s21 stale | 0.02 ms | 80/80 | 3 × `unsent_late` (no spare left in peak bar) | 5.4 / 8.7 / 8.3 / 9.7 |

Command: `uv run --locked python $TMPDIR/trade-bot-5000/T-0013-review/adv.py` (from the worktree). Sender exceptions printed only `price request error: RuntimeError` / `price sender error: RuntimeError` (class names, no messages).

**Only defect found: an exception in the retry loop.** `shadow.py:247–258` calls `runner.may_send` and `_push` outside any per-job `try`. If one raises, `_sender` catches it (`shadow.py:203–208`). But that batch's pending jobs, and the unsent jobs collected so far, are never published, and their slots stay `taken` for the rest of the session. Reproduced: 79/80 published, and one slot was still `taken` after all answers. Consequences: `finalize` records `no_answer` for that model and symbol (fail closed, no trade, `runner.py:631–655`); that model has one fewer connection for every later peak bar (one extra `unsent_late` per peak bar); and part of a request stays buffered on an open socket until session end. On main, the same exception was published as `client_error:*`. `may_send` is pure arithmetic on the price path, so I rate this low likelihood, and it is not a timing or isolation regression. **Not blocking**; fix in a follow-up.

## Alignment (round 2)

- D-0003 / plan §4.1: no rule change (criterion 2). D-0006: shadow mode still has no order path (`shadow.py:1–5` unchanged; `test_nothing_in_the_shadow_code_can_place_an_order` passes). Failures stay fail-closed: every failure mode I injected produced an unsent or no-answer outcome, never a fabricated answer.
- Contract Changes note: only the session job becomes `Interactive`; after-close stays `Standard` (`scripts/shadow-schedule:90–91`).
- README documents the new send path and benchmark (`README.md:103–110`), which addresses my round 1 doc suggestion. No keys, account data, tunnel URLs or raw market rows in the diff (grep of the diff found none).
- Carried over from round 1, still open for the executive: whether the live-session operational aggregates in `contract.md:13–17` and `result.md:26–33` fall under the D-0025 / plan §10 publication gate. That is not a code issue.

## Blocking issues (round 2)

None. Round 1 blocker 1 is fixed and independently re-tested. Round 1 blocker 2: the launchd 2× evidence is now 0 unsent in 45 bars under `Interactive` (author's run, not re-run by me; my terminal 2× smoke run was clean, max 37.1 ms). The undiagnosed snapshot stall the author reports (`result.md:69`) remains an accepted residual risk to be monitored, not a blocker.

## Suggestions (round 2)

1. Wrap the per-job work in `_write`'s retry loop (and the final publish loop) so that any exception drops that slot and publishes an outcome for every job. Add a regression test with `may_send` raising on a retry.
2. Use distinct reasons for "no warm connection" (for example main's `unsent_no_connection`) and for request-build errors, instead of `unsent_late`. Then a Monday post-mortem can separate transport loss from timing loss; eligibility is unchanged either way.
3. Log `ready_connections()` per model at κ−2 s (count only), so a whole-model loss to stale connections shows up directly.
4. The benchmark leaves `resource_tracker` "leaked semaphore" warnings at exit (benchmark process only; cosmetic).
5. A stalled (full) socket waits out the window rather than moving to a spare warm connection. That is acceptable, but on non-peak bars a retry on a spare could save the call.

## Monday 2026-12-07 recommendation

Safe to merge and run, from the code side, after the executive reinstalls the session job as `Interactive` (`scripts/shadow-schedule install`). Watch on the first bar and the first few minutes:

- Count `price:unsent_late` per bar and per model. A whole model's 20 calls lost at once points to stale or never-warmed connections to OpenRouter (the author's TLS-idle concern, `result.md:110`), not timing. A whole bar across all models points to the driver or snapshot (the undiagnosed stall).
- The worst send offset per bar should stay well under 60 ms (launchd median about 35 ms, max 53 ms in the reproduction).
- Watch stderr for `price sender error` / `price request error` / `price connection error`. Any occurrence warrants a look (see suggestion 1).
- Confirm in the plist or `launchctl print` that the loaded session job has `ProcessType` `Interactive`.

---

# Round 1 — head before `1442829` (superseded; kept for the record)

## Criteria

1. **Root cause — supported for the reproduced miss, not proved for all live misses.** `git show origin/main:src/tradebot/shadow.py` (lines 249–262) confirms that the last wait could run right up to κ on a single timer; an inbox notification could wake the condition early (`src/tradebot/stream.py:58–69`). The reported isolated timer measurements and the old-code replay of a live-missed bar agree: on an empty wait, the snapshot was already late before compute, commit or send (`result.md:24–52`). The live classification is consistent with late wake-up for 18 of 22 affected bars, and leaves the four mid-send stalls unresolved. The contract's wording that all 22 were wholly missed conflicts with `result.md:24,52` (11 wholly, 11 partly). Fewer received frames support the wake-up explanation but do not rule out all backlog, commit or dashboard effects across the session. I independently reproduced the mechanism with an injected timer delay (below), not the actual launchd timings or live-session aggregates; I did not access the main checkout's data or jobs.
2. **Timing margin and isolation — fail.** `result.md:58–68` reports clean 1× runs, one entire missed bar in 89 at 2× under `Standard`, and 0 of 45 misses at 2× under the approved `Interactive` setting (45.2 ms worst observed send). `1/89` is 1.12%; `1−0.05^(1/45)` is 6.44%, the illustrative one-sided 95% upper bound on a constant independent miss rate after 0/45; correlated stalls need not fit that model. The unexplained stall's wall-versus-thread-CPU gap does not establish why the thread stopped making progress. The local terminal tests below establish clean load performance, not launchd scheduling or fault isolation. See the blocking counterexamples.
3. **Checks.** `uv run pytest`: 1,804 passed in 94.01 s. `bash scripts/shadow-schedule.test.sh`: 32 passed, zero failed. `git diff --check origin/main...HEAD`: clean; reviewed `22da988` against `e993a98`. `scripts/ci-local`: `ci-local: PASS` on the temporary merge, including 1,804 pytest passes. GitHub: `scripts/agent-gh pr checks 25 --repo Danwakeem/trade-bot-5000` reported one Ubuntu `work-check` pass (job 145507033297) and one pending (job 145507050160) at review time.
4. **Deadline — not cleared for merge.** Reported for executive decision before the contract's Sunday escalation deadline. No merge, job installation or launchd changes by the reviewer.

## Adversarial checks

- **Quiet feed.** Loaded `drive` from `git show origin/main:src/tradebot/shadow.py` alongside the candidate in a scratch Python fixture. `SimulatedClock` plus an empty inbox returning 150 ms late for waits over 10 ms and 7 ms late for short waits, event initially 56 ms away: old dispatch **+150.01 ms**, new **+8.01 ms**. This tests the old/new mechanism independently with the measured-lateness assumption, not the measurement itself.
- **Peak fan-out, one stuck warm write.** Scratch Python fixture: actual `Dispatcher` (80 calls across four model labels), `PersistentCaller`, `SessionRunner.may_send`, and `http.client.HTTPConnection` on a local `socket.socketpair()`. Filled just one socket's send buffer with nonblocking writes until `BlockingIOError`, kept the peer open without reads, then set the production 1 s timeout. Other connections used immediate fake writes/reads; no external sockets or credentials. Stuck slot 0 reported `ready=True`, dispatch took **1002.9 ms**, and outcomes were **1 timeout + 79 `unsent_late`**, including all calls to the three other labels. With stuck slot 1, dispatch took **1002.4 ms**: **2 timeouts + 78 `unsent_late`**, including the otherwise immediate answer to slot 0. No reader was handed off before the writer finished.
- **Reconnect race.** Injected `PersistentCaller._dead()` returning false for `ready()` and true for the next `warm()` probe, with a fake 160 ms connection setup. Using the real dispatch and send gate, driver took **167.2 ms** and all four jobs were `unsent_late`. Control where the connection was already known cold at `ready()`: driver returned in **0.1 ms**, only the cold job was `unsent_late`; the other three reached their fake reads and returned the deliberately injected `connection_error`. Thus the ordinary cold fallback isolates setup, but the warm path does not.
- **Boundary rules.** Direct `simulator.ineligibility` probes: `(e−κ,r−κ)` in ms: `(0,0)` → `received_by_kappa`, `(0,1)` and `(100,1000)` eligible, `(101,1000)` → `sent_late`, `(0,1001)` → `after_sigma`. Headline elapsed 1,000 ms eligible, 1,001 ms → `latency_over_1000ms`. The send stamp is still the check immediately before invoking `request`, not proof that the body completed writing by κ+100 ms (`decision.py:785–790`).
- **Healthy 80-call path.** Ran `dispatch_load.run(..., bars=1, rate=1150, scale=1/2, preroll_s=4)` on the terminal with scratch directories and local-only servers. At 1×/2×: 10,348/20,696 synthetic quotes, 80/80 writes by driver and zero unsent at each load. Worst κ-to-send **7.6/7.3 ms**, snapshot-to-last-send **2.5/2.4 ms**. This is deliberately a short terminal smoke test, not the recorded full-preroll launchd reproduction. Separate CLI check: stubbed `dispatch_load.run` to report 80 rather than 160 expected calls for two bars, zero unsent, 25 ms worst. `dispatch_load.main()` printed `PASS` and returned 0 (`tests/dispatch_load.py:405–412`); the one-bar pytest does check the exact count (`tests/test_dispatch_latency.py:160–165`).

## Alignment

- **Plan v1.3 §4.1 and D-0003.** Numerical eligibility is unchanged: same snapshot and dispatch match, inclusive send window, strict lower/inclusive upper receipt window, causal order and 1,000 ms limit (`docs/research/edge-test-plan.md:359–376`, `runner.py:482–495,521–536`, `simulator.py:53–86`). The response watchdog is started after the write, at receive-worker entry with the elapsed time deducted; the post-read timeout check still rejects late responses (`decision.py:797–825`). That preserves fail-closed classification, not independent or timely servicing of other calls. GC is explicitly scheduled for :30 in-session; there is also one setup collect before `drive` (`shadow.py:312–338,548–552`).
- **Existing tests.** `tests/test_shadow.py:160–161` and the expensive-headline fake in `tests/test_findings_round2.py` return `ready=False`, so the previous worker-path behavior and assertions still run. `tests/test_findings_round2.py:740–759` retains both sides of the expiry boundary and the stamp-versus-write assertion, using a 1 µs connection delay instead of a startup delay. It no longer specifically exercises watchdog placement; the current implementation puts startup after the write, but a future regression there would not be caught by the mutated fixture. The new happy-path fan-out test explicitly requires workers not to wake before writes finish (`tests/test_dispatch_latency.py:85–134`).
- **Scheduling.** Only the session becomes `Interactive`; after-close remains `Standard` (`scripts/shadow-schedule:76–91`). Test checks both plist values and absence of `KeepAlive` and `RunAtLoad` using fake `launchctl` and temporary `HOME` (`scripts/shadow-schedule.test.sh:22–65`). Matches the contract Changes note.
- **Safety / evidence scope.** Shadow mode remains order-free (`shadow.py:1–5`); no broker path, plan, risk, data eligibility or model interpretation changes in the diff. Timeout/error paths publish fixed codes, not raw exceptions (`decision.py:759–773`; `shadow.py:140–146`). No account data, raw market rows, tunnel URLs or real credentials found in the diff. D-0025 and plan §10 (`edge-test-plan.md:898`) gate publication of material derived from the run; `work/HANDOFF.md:24` still lists permission as open. Clarify whether operational aggregates from the live study session in `contract.md:13–17` and `result.md:24–31,52` fall under that gate; I did not interpret the task's diagnosis permission as publication permission.

## Blocking issues

1. **One connection can consume the whole bar and block other models.** `decision.py:694–718` detects idle readability, not guaranteed write progress. `shadow.py:178–189` serially calls `begin` and defers *all* worker handoffs until the loop finishes. The inline path can block in `request` with the 1 s socket timeout, and can also reconnect inline because `begin` calls `warm()` even after `ready()` succeeds (`decision.py:775–805`). The two fixtures above demonstrate both failures. The pre-write check prevents the later jobs from being started outside the window; it does not prevent the single failure from causing the rest of the bar to be lost. Require the driver path not to block on transport, including setup, and regression-test all 80 jobs with one cold/stuck connection and with an earlier reply available. `Interactive` does not fix either failure.
2. **Criterion 2 is not fully met.** The 2× miss in the recorded-rate reproduction is an observation, not a send offset with clear margin. I would not block Monday solely on that isolated overload result if the executive explicitly accepted the residual risk with `Interactive`, a sound dispatch path, and post-session coverage checks. A whole-bar loss common to strategies preserves pairing for that bar, not sample size or coverage; partial losses were also observed and should be distinguished. Here the reproduced transport fan-out failure makes monitoring after the fact insufficient.

## Suggestions

- **Monday recommendation: do not merge or deploy PR #25 as written.** Keep the short-timer and approved session scheduling mitigations in a narrowed revision, without the new cross-model blocking path, and rerun the independent fault checks and timing gate on that candidate. If it cannot be verified and green by the deadline, escalate to the executive rather than waiving the dispatch issue. When a safe candidate runs, check `unsent_late` after each session, distinguishing whole versus partial bars and tracking worst send offset; keep monitoring to coverage, not performance outcomes (D-0028).
- Make the benchmark fail on missing expected calls and report fallback counts. Update `README.md:103` to describe fallback, loopback networking and actual GC timing rather than claiming nothing waits and every request is written inline. Preserve a focused regression with an injected slow watchdog startup that asserts it cannot intervene before the write.
