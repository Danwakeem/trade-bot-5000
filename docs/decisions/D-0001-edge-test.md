# D-0001 Pre-registered net-edge test before any paper orders

Status: decided by the founder, 2026-12-02

## Decision

A decision model "has an edge" only if a pre-registered test says so:

- The test plan (features, question, thresholds method, trade rules, costs, baselines, statistic) is committed **before** the test runs on evaluation data. Changes after seeing results need a new plan and fresh data.
- It runs on data newer than the model (D-0017).
- Results are **net of costs**: the quoted spread at entry and exit, and regulatory fees on sells.
- The model must beat each of four baselines:
  1. buy-and-hold of the same symbol over the same window;
  2. random entries with the same number and length of trades;
  3. a simple momentum rule;
  4. **a fitted statistical model** (logistic regression or gradient boosting) given the same features and trade rules, trained only on data from before the evaluation window and scored in the same window. This baseline answers whether a decision model is worth using at all (added by the founder, 2026-12-02).
- Every strategy is scored with and without news features (D-0018).
- Pass mark: one-sided bootstrap p < 0.05 against every baseline, over at least 300 qualifying trades per model. With four models, report the result with and without a multiple-comparison correction.
- **No paper orders are placed until a model passes.** Until then the bot runs in shadow mode only (decisions logged, no orders).

## Why

No evidence has been found that decision models predict prices; this is the first thing to test. Paper P&L over a short period is mostly noise, and Alpaca's paper fills ignore slippage, market impact, queue position and regulatory fees (https://docs.alpaca.markets/docs/paper-trading, checked 2026-12-02).

Decision models are built for quick judgments about text, and their makers document weaknesses with numbers. Beating naive baselines alone would not show that a decision model adds anything over ordinary statistics on the same features, which are deterministic, sub-millisecond and free.

## Consequences

- "No edge" is an acceptable and likely result. Report it plainly. So is "the fitted model beats every decision model".
- Blocks every order-placing feature until a model passes.
