---
id: T-0012
title: Replay sealed shadow sessions through the simulator, with readiness counts and the founder's provisional page
status: in-progress
objective: INIT-001
assignee: worker
reviewer: reviewer
decisions: [D-0001, D-0016, D-0022, D-0023, D-0025, D-0029, D-0030, D-0031]
---

## Objective

Build the session evaluator that the readiness evaluations and the final run both need. It replays each **sealed** shadow session through the T-0003 simulator under plan v1.3, producing:

1. **count-only readiness outputs:** qualifying trades per strategy, sample-day status, and progress toward 20 days and 300 trades;
2. **the founder-only provisional page** from D-0031.

## Rationale

The plan's readiness evaluations (§7.6) and the final run need this wiring. The dashboard defers "trades toward 300" to it (T-0011), and the founder asked to follow running bps per trade (D-0031).

## Relevant decisions

- **D-0025 / plan v1.3.** The plan is normative.
  - Evaluations read only sealed completion logs, checked by hash (§1.7, §7.6, C8.5). An unsealable session or a hash mismatch excludes the session, or at the final run gives "integrity failure".
  - Readiness evaluations run in session order, only after M2. The CAT rate is not yet recorded, so until M2 exists the evaluator must refuse to produce official readiness counts and may only produce provisional output.
  - Outage status comes from the sealed log (`written_at`).
  - Prices are Decimal and sizes are int (C5).
- **D-0023.** `EXEC_FEED` = SIP, so execution quotes come from `data/market` SIP quotes downloaded by after-close.
- **D-0031 / plan §6.2.** The provisional page shows exactly these fields per strategy: trade count, mean gross bps, mean cost bps (spread, fees and model cost) and mean net bps. It is labelled provisional and not the test, and has no statistics, p-values, pass/fail, per-trade or per-day values, or thresholds.
  - Its values exist only in the dashboard process and a file only that process reads.
  - **No agent, including you and the reviewer, may read, print, log or commit provisional values computed from real data.** Develop and test only on synthetic data. Running it on real data is the executive's job, and the output goes straight to the dashboard file without being displayed.
  - Provisional values are never an input to any rule, threshold, readiness evaluation or stopping decision.
- **D-0030.** The dashboard shows activity only, plus this founder page behind the same login.
- **D-0016.** Commit no raw data or derived values.

## Scope

- **Loader.** Sealed session (completion log by hash, snapshots, calls, decisions, judgments) plus SIP and IEX execution quotes, turned into simulator inputs:
  - Decimal prices parsed losslessly;
  - int sizes;
  - `written_at` from the sealed log, or None.

  It verifies the seal hash. When it can't, it excludes the session per plan.
- **Strategies.** Decision-model strategies (no-news and with-news) using M0 thresholds and comparators, B3 and B2 as T-0003 built them. Implement B1 (§5.2) and B4-no-news scoring with the frozen fit (`b4_no_news.json` hash-checked against M0). B4-news waits for M1, so mark it "pending M1".
- **Model cost per trade.** From recorded OpenRouter usage, attributed as plan and D-0031 describe. If the plan doesn't fix the attribution, choose a simple stated rule for the provisional page only, never for the test.
- **Readiness.** Count-only qualifying trades and sample-day status per §7.6. Official readiness is gated on M2: before M2, label everything "provisional counts, not readiness".
- **Provisional output.** Write the D-0031 fields to a file under `~/.config/trade-bot-5000/` (0600), which only the dashboard reads. The dashboard gets a founder-only provisional page whose schema enforces exactly those fields, plus the "trades toward 300" counts on its existing page.
- **Command.** `scripts/evaluate-sessions` processes all sealed sessions and is idempotent. The executive will schedule it after each after-close.
- **Tests on synthetic data:**
  - loader round-trips;
  - seal and hash handling;
  - strategy wiring that reproduces T-0003 fixtures end to end;
  - the provisional schema, where any extra field is refused;
  - nothing reaches stdout, logs or the repo.

## Non-goals

- The §7 statistics and the final run (a later task).
- M1, M2.
- Any plan change.

## Acceptance criteria

1. On synthetic sessions, the evaluator reproduces hand-checked T-0003 fixtures end to end, from sealed log to trades.
2. A hash mismatch or unsealable session is handled per plan.
3. Tests show provisional output can't contain any field outside the D-0031 list, and can't reach stdout, logs or the repo.
4. Official readiness output is refused before M2 exists.
5. `scripts/ci-local` and the GitHub checks pass.
6. result.md contains no values computed from real data.

## Dependencies

None. Shadow sessions continue on weekdays. Never disturb the live recorder, `data/manifest/`, launchd or the dashboard process.

## Founder actions (optional)

None.

## Threat model (optional; required for order, risk, key and evaluation work)

- Provisional values leaking to agents or the repo, which would contaminate the test.
- Evaluating an unsealed or altered log.
- Look-ahead in the loader.
- Float price paths.
- Official readiness computed before M2.
- Interference with the live recorder.

## Budget / stopping condition

About 180 tool calls. If over budget, deliver in this order: loader with seal handling, decision-model strategies with readiness counts, provisional output and page, B1 and B4.

## Changes

none
