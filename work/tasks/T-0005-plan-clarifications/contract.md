---
id: T-0005
title: Clarify the edge-test plan before any evaluation data (version 1.1)
status: in-progress
objective: INIT-001
assignee: architect
reviewer: reviewer
decisions: [D-0001, D-0006, D-0017, D-0024, D-0025]
---

## Objective

Publish version 1.1 of `docs/research/edge-test-plan.md`. It closes the gaps and corrects the example errors found while implementing the simulator (T-0003 review). It changes no founder-set parameter, and it lands before any evaluation-window data is downloaded or any shadow snapshot is taken.

## Rationale

The plan must leave no implementation choice open once data exists (D-0001). No window data has been touched yet (M0 doesn't exist), so clarifying the plan now keeps the pre-registration valid. Plan §12: a change made before any result has been seen does not need fresh data.

## Relevant decisions

- D-0001 / D-0025: the plan is pre-registered. The founder accepted its 18 defaults. Changes after seeing results need a new plan and fresh data.
- D-0006: risk limits, including the 1% daily-loss halt, enforced by code.
- D-0017: no evaluation data is used before the plan is fixed.
- D-0024: agents merge once CI and the reviewer pass. Plan §12's "founder merge" predates D-0024. Any item that changes a founder-set value must be listed in result.md as a founder decision, not resolved here.

## Scope

Resolve each item below with one precise rule, placed inside §4.1, or in the section §4.1 defers to. Add a generated fixture where the rule affects trades or cutoffs:

1. **B2 replicate numbering:** the first `r` (0 or 1) in `20261202 + r`, and how many replicates. Pick the reading most consistent with §5.3 and A7, and state it once.
2. **Daily-loss check scope and timing (§4.1 step 4):** the check is per account (each strategy copy is independent); it runs at every bar's decision time `τ`, including bars without a snapshot; the exact inequality and mark.
3. **Deferred-freeze timing:** a deferred freeze takes effect at the next *scheduled* eligible snapshot time `κ`, whether or not a snapshot record is written, or at the next *written* snapshot. Choose one.
4. **Imputed close valuation fees:** whether the sell-side SEC, TAF and CAT fees are charged on an imputed close, and on what proceeds.
5. **Numeric conventions:** exact decimal arithmetic for money, where rounding happens and its direction, and how scores are compared for the top-1% threshold and ties. Pick conventions already implied by the plan; adding a tolerance that changes a trade is a founder decision.
6. **Editorial:** correct Appendix A6's crossed fill quote and A10's support count, with its stated assumptions. Clarify the execution-quote timestamp convention, and the separate receipt rule for snapshot features (review note on T-0003 criterion 3).
7. **Replay composition:** the replay news strategy must not reuse the no-news score on a normal bar. State the rule in §1.5 / §5.1.

Record the change in a short "Version history" section: 1.0 to 1.1, what changed and why, and that no evaluation-window data or result had been seen (true as of this task's start).

## Non-goals

- No change to any founder-set parameter (D-0021 to D-0023, D-0025). If an item can only be closed by changing one, list it under Proposals instead.
- No code, no data, no keys.

## Acceptance criteria

1. Each of items 1–7 is closed by exactly one rule that two implementers would code identically, and the other sections agree with it.
2. New fixtures cover items 2–5, each with an exact expected outcome.
3. Appendix A6 and A10 reproduce under §4.1. Re-derive them step by step.
4. A version-history entry states what changed and that no window data or result was seen.
5. Nothing in the diff changes a D-0021 to D-0023 or D-0025 value; anything that would is under Proposals.
6. `scripts/work-check lint` and `scripts/ci-local` pass.

## Dependencies

T-0003 (PR #9) is being fixed in parallel and will adopt these rules. Read its review at `.worktrees/T-0003/work/tasks/T-0003-plan-simulator/verification.md`, which is read-only for you.

## Founder actions (optional)

None, unless an item can only be closed by changing a founder-set value. If so, list it with a recommendation.

## Threat model (optional; required for order, risk, key and evaluation work)

A choice left open that could be picked after seeing data; rounding or comparisons that move trades; fees understated; a freeze or halt applied at a time the data could influence.

## Reviewer definition of done (optional)

The reviewer checks each item against the T-0003 review's requests, re-derives A6, A10 and the new fixtures, and confirms no founder-set value changed. Blocking: any item still open to two readings, or a founder value changed silently.

## Budget / stopping condition

About 40 tool calls.

## Changes

none
