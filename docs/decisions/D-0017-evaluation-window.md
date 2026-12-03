# D-0017 Common window after the newest model, plus forward shadow

Status: decided by the founder, 2026-12-02

## Decision

- Evaluation data must be newer than every model being compared. No decision model publishes a knowledge cutoff, so the release date on OpenRouter (`created`) is the cutoff used.
- The backtest window starts at the release of the newest panel model: `liquid/d1.2`, 2026-11-16. That is about 11 trading days as of 2026-12-02.
- From now on, every panel model also runs in **shadow mode** on live data: it decides on each bar and the decision is logged, but no order is placed. The sample grows on data no model can have seen.
- The pre-registered test (D-0001) runs when each model has at least 300 qualifying trades.
- If the panel changes, the window restarts at the newest model's release.

## Why

A model's training data may include the period used to test it. A common window keeps the models comparable.
