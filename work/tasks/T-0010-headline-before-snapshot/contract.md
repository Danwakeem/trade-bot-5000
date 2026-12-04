---
id: T-0010
title: Test that a headline reply received before κ reaches that snapshot
status: in-progress
objective: INIT-001
assignee: worker
reviewer: reviewer
decisions: [D-0018, D-0025]
---

## Objective

Add a test that fails if a headline judgment received before κ is not part of that κ's snapshot news features (plan v1.2 §4.1, step 1 before step 6; §2.2). T-0009's review found that a change deferring that reply passed every existing test.

## Rationale

Shadow sessions are live from 2026-12-04. If this ordering broke, the with-news strategies would silently use stale news. That would bias exactly the comparison D-0018 asks for.

## Relevant decisions

- D-0018: news features use only judgments received before the snapshot, and every strategy is compared with and without news.
- D-0025: plan v1.2 is pre-registered. §4.1 step 1 processes received replies before the step 6 snapshot at the same instant.

## Scope

- Deterministic tests, on simulated time, against the production runner and dispatcher:
  - a headline reply received at κ−ε changes that case's news features and with-news request body;
  - a reply received at exactly κ, or later, doesn't;
  - an expensive reply at κ−ε still gets in and doesn't delay dispatch.
- Show that each test fails when the ordering is deliberately broken. In result.md, describe at least two mutations, such as deferring the reply to after the snapshot or snapshotting before draining the inbox.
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

none
