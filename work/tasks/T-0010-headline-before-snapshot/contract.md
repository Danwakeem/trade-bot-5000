---
id: T-0010
title: Test that a headline judgment usable before τ reaches that bar's snapshot
status: in-progress
objective: INIT-001
assignee: worker
reviewer: reviewer
decisions: [D-0018, D-0025]
---

## Objective

Add tests that fail if a headline judgment with `u < τ` is not part of that bar's snapshot news features, or if one with `u ≥ τ` is (plan v1.2 §2.2 and §4.1; Appendix A2). T-0009's review found that a change deferring that reply passed every existing test.

## Rationale

Shadow sessions are live from 2026-12-04. If this ordering broke, the with-news strategies would silently use stale news. That would bias exactly the comparison D-0018 asks for.

## Relevant decisions

- D-0018: news features use only judgments received before the snapshot, and every strategy is compared with and without news.
- D-0025: plan v1.2 is pre-registered. §2.2: only judgments with `u < τ_i` are usable for bar i, and κ = τ + 0.5 s.

## Scope

- Deterministic tests on simulated time against the real `SessionRunner`, `Dispatcher` and `drive`:
  1. a reply received at τ − ε changes that case's news features and with-news request body;
  2. a reply received at exactly τ, at κ − ε, at κ or later leaves that κ's features and body unchanged, and the next bar's snapshot includes it;
  3. an expensive but valid reply received at τ − ε, still being classified when the driver reaches κ, still gets into that snapshot, and dispatch still happens by κ + 100 ms of simulated time.
- In result.md, describe the mutations that make the tests fail: deferring news results until after the snapshot; snapshotting without waiting for pending classification; changing the cutoff to `u < κ` or `u <= τ`.
- Correct the misleading docstring in T-0009's dispatch test (its reply arrives after τ and cannot feed that bar's features).
- If the test reveals a real production bug, stop and report it before changing production code.

## Non-goals

- Any plan or rule change.

## Acceptance criteria

1. The new tests pass on main's code. The mutations make them fail, and result.md describes them.
2. `scripts/ci-local` and the GitHub checks pass.

## Dependencies

None.

## Budget / stopping condition

About 25 tool calls.

## Changes

- 2026-12-04 (executive): the original wording used κ as the cutoff, which contradicted plan §2.2 (cutoff τ). The worker found this before writing any code. Objective and scope corrected to `u < τ`. No plan change.
