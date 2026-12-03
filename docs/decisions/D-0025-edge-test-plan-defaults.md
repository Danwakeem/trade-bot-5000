# D-0025 Approve the edge-test plan's defaults

Status: decided by the founder, 2026-12-03

## Decision

The founder accepted, unchanged, all 18 defaults proposed in T-0001's pre-registered edge-test plan (`docs/research/edge-test-plan.md`, with alternatives and tradeoffs in `work/tasks/T-0001-edge-test-plan/result.md`). The ones that settle open founder questions:

- **Stop and target** (`OPEN.md`): symmetric bracket at `max(1.5 × trailing 5-minute volatility, 2 × IEX spread, $0.02)`, with the 5-minute time exit (D-0005).
- **Entry thresholds** (`OPEN.md`, D-0005): each strategy trades its top 1% of calibration scores, set on pre-window data from score distributions only, with the plan's tie and degenerate-score rules.
- **What releases paper orders** (D-0001): the Holm-corrected result over the 32 primary comparisons.
- **When the test runs** (D-0001, D-0017): at least 300 qualifying trades and 20 sample days per strategy, with a deadline at session 60 (2027-02-12); the primary sample is shadow sessions only.
- **Publication** (D-0016): nothing derived from the run is committed until Alpaca's written permission is recorded.

The other defaults (window start 2026-11-17, budget sequencing, fee treatment, baseline definitions, fixed $100,000 daily equity, historical news delay, news-question gating, decision hours, identity freezes, day-coverage rules) are as written in the plan.

## Why

The plan passed independent review after six rounds. Pre-registration (D-0001) needs every parameter fixed before evaluation data is touched; changing any of these after the plan is merged needs a new plan and fresh data.

## Consequences

- The plan becomes the pre-registration when PR #4 merges.
- The harness (T-0002) must be aligned with the plan before any run.
- The run is still gated on founder actions: the execution-feed probe (D-0023), the CAT fee rate, news entitlement and the other checks listed in the plan's manifest M0–M2.
