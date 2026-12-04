---
id: T-0009
title: Make the expensive-reply dispatch test deterministic, and check the live margin
status: in-progress
objective: INIT-001
assignee: worker
reviewer: reviewer
decisions: [D-0003, D-0024, D-0025]
---

## Objective

`tests/test_findings_round2.py::test_an_expensive_headline_reply_before_kappa_delays_no_dispatch` failed once on GitHub CI (push run 47239052039, case `[1]`, head 1aff478 of PR #16, which changes no code) and passed in the paired pull_request run. Find out why. Make the test deterministic, so it fails only on a real regression. Separately, find out whether the underlying dispatch path has a real timing margin problem on a loaded machine.

## Rationale

Shadow sessions start Monday 2026-12-07. A flaky test hides real regressions and blocks merges (D-0024). If the cause is real (dispatch can miss κ+100 ms under load), that affects study 1's data quality and must be known before the first session.

## Relevant decisions

- D-0003 and plan v1.2 §4.1 step 1.1: price calls must be sent in [κ, κ+100 ms].
- D-0024: agents merge once CI is green and the reviewer passes it.
- D-0025: the plan is pre-registered. Change no rule.

## Scope

- Read the failing run's log (`scripts/agent-gh run view 47239052039 --repo Danwakeem/trade-bot-5000 --log-failed`), find out what failed (setup overran the 2 s lead, a send after κ+100, or an assertion inside the arrival thread), and report it.
- Make the test's correctness checks deterministic: an injected or fake clock, or explicit synchronization, with no real-time budget that depends on the CI machine's speed. Keep one real-clock check if it's useful, with a margin and a skip-on-overrun rule. A skip must be loud and counted, never a silent pass.
- Measure the real dispatch margin on this Mac (the production host) under load: classifier pool busy, other processes running. Report the distribution of send offsets after κ. If the worst case approaches 100 ms, report that as a finding for the executive. Do not change production timing rules.
- Run the test 200 times locally to show it's stable.

## Non-goals

- Changing plan rules or production deadlines.

## Acceptance criteria

1. Root cause of the CI failure identified and explained in result.md.
2. The test is deterministic: 200 local repetitions pass, and a deliberately reintroduced delay in dispatch still makes it fail.
3. The real-clock margin on this Mac is measured and reported.
4. `scripts/ci-local` and the GitHub checks pass.

## Dependencies

None.

## Budget / stopping condition

About 40 tool calls. If the cause is a real production timing problem, stop and report before changing production code.

## Changes

none
