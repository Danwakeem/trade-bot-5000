---
id: T-0013
title: Find and fix the whole-bar dispatch misses from the first live session
status: in-review
objective: INIT-001
assignee: worker
reviewer: reviewer
decisions: [D-0003, D-0024, D-0025, D-0026]
---

## Objective

In the first live shadow session (2026-12-04), 22 of 349 bars missed the κ+100 ms send window **for every model and symbol at once** (`price:unsent_late` = 80 calls per bar, about 1,327 decisions). On those bars, the snapshot commit lagged κ by a median of about 114 ms (max 550 ms), against about 44 ms on other bars. Across all price calls, the p99 send offset was 96 ms. Find the cause and fix it before the next session, Monday 2026-12-07 08:25 ET.

## Rationale

Every strategy loses the same bars, so the comparisons stay paired. But about 6% of decisions are lost, and the send margin is almost gone. T-0009 measured a 48 ms worst case on synthetic load; live load (about 10.8 million quotes in a session) is evidently heavier.

## Relevant decisions

- D-0003 and plan v1.3 §4.1 step 1.1: price calls must be sent in [κ, κ+100 ms]. **No rule changes.** The fix must be in performance, scheduling or structure.
- D-0025: the plan is pre-registered.
- D-0026: run anything that needs keys through `scripts/with-keys`.

## Scope

- Diagnose from today's recorded data and logs: `data/shadow/` in the main checkout. **Read-only:** work on a copy under your scratch directory, and never modify the live files.
- Candidates to check include:
  - quote-stream processing backlog at bar close (about 10.8 million quotes in one session);
  - Python GC pauses;
  - DuckDB WAL checkpoints or commit contention on the snapshot path;
  - work done on the event loop between τ and κ;
  - per-minute bursts (bar closes on all symbols at once);
  - the dashboard process, or the after-close job from a previous day;
  - macOS scheduling.

  Correlate the late bars with each candidate.
- Reproduce offline with a replay of today's message rate, using the recorded quote volume and burst pattern, on this Mac.
- Fix the cause structurally. For example: move quote ingestion off the critical path, precompute snapshot features incrementally, or keep checkpoints and GC out of the τ–κ window. Show with the reproduction that worst-case send offsets now have a clear margin under 100 ms at today's load and at 2× that load.
- Add a regression test or benchmark that fails if snapshot-to-dispatch latency under recorded-rate load exceeds a stated budget.

## Non-goals

- Any plan or rule change.
- Touching `data/manifest/`, the launchd jobs or the running dashboard.

## Acceptance criteria

1. The root cause is identified with evidence from today's data and the reproduction.
2. The fix keeps worst-case send offsets under 100 ms with a clear margin at 1× and 2× today's load, in the reproduction.
3. `scripts/ci-local` and the GitHub checks pass.
4. It is merged before 2026-12-07 08:00 ET. If that can't happen, report by Sunday 2026-12-06 18:00 ET so the executive can decide.

## Dependencies

None.

## Budget / stopping condition

About 80 tool calls.

## Changes

- 2026-12-04 (executive): the session LaunchAgent template in `scripts/shadow-schedule` may change to `ProcessType` = `Interactive` (the after-close job stays `Standard`). This is a scheduling setting, not a rule change. The live job is reinstalled by the executive after merge.
