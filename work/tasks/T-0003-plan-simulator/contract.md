---
id: T-0003
title: Implement the pre-registered simulator and strategies offline
status: in-progress
objective: INIT-001
assignee: worker
reviewer: reviewer
decisions: [D-0001, D-0003, D-0005, D-0006, D-0021, D-0022, D-0023, D-0025]
---

## Objective

Make the engine implement the pre-registered plan's simulator exactly: the §4.1 event procedure, costs (§4.3) and the decision-model, B2 and B3 strategies (§5.1, §5.3, §5.4), tested against every fixture listed in §4.1 and every Appendix A example. Offline only.

## Rationale

Replay, readiness evaluations and the final run all go through this simulator. The plan is frozen (D-0025), so the code must match it exactly; T-0002's harness predates it (bar fills, old panel).

## Relevant decisions

- D-0001 / D-0025: `docs/research/edge-test-plan.md` is pre-registered and normative; §4.1 is the single normative source for event processing. Implement it as written; where it is silent or ambiguous, stop and report rather than decide.
- D-0003: decisions once per closed 1-minute bar; answers due by bar close + 1.5 s.
- D-0005: long only; fixed-size limit entry, stop-loss, take-profit, 5-minute time exit.
- D-0006: at most 2% of equity per position, at most 5 open positions, total exposure at most 10%, daily-loss halt at 1%, flat before the close, enforced by code.
- D-0021: panel `typesafe/jev-1.14`, `cloudflare/clef-flash`, `liquid/d1.2`, `perplexity/pplx-decider-v1.2` (replace `pplx-decider-v1.3:free` in `PINNED_MODELS`).
- D-0022: fills from quotes, orders submitted at bar close + 1.5 s; bar-based fills not selected.
- D-0023: `EXEC_FEED` = SIP.
- D-0025: stop/target `max(1.5 × trailing 5-minute volatility, 2 × IEX spread, $0.02)`; top 1% thresholds with the tie and degenerate rules; fixed $100,000 daily equity; the other defaults as written.

## Scope

- Case state with the stored snapshot quote (§4.1 step 6) driving limit, size, spread and bracket.
- The §4.1 procedure in one module: quote updates, fills, stops, targets, time exits, the closing state, the daily-loss check, entry-window ends, freezes (monotonic `freeze_time`), with the plan's same-timestamp ordering and inclusive-time convention.
- Costs per §4.3 (spread, SEC fee, FINRA TAF as the plan treats it, CAT as a required input that is absent until M2), with spread attributed once and the imputation gap separate.
- Strategies: decision models given scores and thresholds (§5.1), B2 random entries with exact durations and seeded replicates (§5.3), B3 momentum (§5.4). B1 and B4 are out of scope (B4 needs T-0005's fits).
- Tests: one per fixture in §4.1's generated list (1–24) and one per Appendix A example, asserting the plan's numbers exactly; plus property tests that no fill or exit uses a quote before submission or a price never quoted.
- Update `PINNED_MODELS` to D-0021. Remove T-0002's bar-based fill path or mark it unused per §4.5.
- Keep everything offline and key-free. Never expose P&L outside tests (plan §6.2).

## Non-goals

- Features, request bodies, response classification, live streams, downloads (T-0004 owns `features.py`, `news.py`, `question.py`, `decision.py` changes; do not edit them).
- B1, B4, thresholds calibration, M0–M2, statistics (§7) and readiness evaluation (later tasks).

## Acceptance criteria

1. `uv run pytest` and `scripts/ci-local` pass; the GitHub check passes.
2. Every §4.1 fixture (1–24) and every Appendix A example has a test that reproduces the plan's stated outcome exactly; any place where the plan's numbers can't be reproduced is reported, not papered over.
3. Property tests show no fill or exit uses a quote stamped or received before the order's submission, and no exit is booked at a price never quoted (imputed close valuations are flagged).
4. D-0006 limits and the daily-loss halt behave as §4.1 step 4 specifies, tested.
5. B2 replicates are reproducible from a seed and match count and exact durations.
6. `PINNED_MODELS` matches D-0021; no `:free` model remains.
7. `scripts/work-check lint` passes.

## Dependencies

None to start. T-0004 runs in parallel and owns the feature, question, news and decision-client modules; coordinate through interfaces, and if you need a change there, describe it in result.md.

## Founder actions (optional)

None. No spend.

## Threat model (optional; required for order, risk, key and evaluation work)

Look-ahead in fills and exits; optimistic fills (prices never quoted); risk limits not enforced; freezes applied retroactively; non-reproducible random baselines; P&L exposed before the run.

## Reviewer definition of done (optional)

The reviewer reproduces at least four §4.1 fixtures and two Appendix A examples by hand against the code, and probes fills and exits with adversarial quote streams. Blocking: any divergence from §4.1 or §4.3; look-ahead; unquoted exit prices; D-0006 limits not enforced.

## Budget / stopping condition

About 150 tool calls. If the scope won't fit, deliver in this order: §4.1 procedure with fixtures, costs, decision-model strategy, B3, B2.

## Changes

none
