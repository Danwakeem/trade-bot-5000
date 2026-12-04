# D-0031 Founder-only provisional view of running bps per trade

Status: decided by the founder, 2026-12-04. Amends D-0030 ("activity only until the run") for the founder alone. Implemented in plan v1.3 §6.2.

## Decision

- The dashboard may show the founder a **provisional** page while study 1 runs:
  - running gross bps per trade, cost per trade (spread, fees and model cost) and net bps per trade;
  - trade counts per strategy and baseline.

  It is labelled "provisional — not the test", with a note on how noisy it is at the current sample size.
- It never shows test statistics, p-values or pass/fail.
- **Commitments, made before anything was seen:**
  - The founder will not stop the test, change it or act on it (for example, going live) because of the provisional numbers.
  - The stopping rule, thresholds, panel, run date and every other plan rule stay as pre-registered.
  - No agent reads, logs, summarizes or commits the provisional values. They exist only in the dashboard process and a file only that process reads. Agent tests use synthetic data.
- The official result is still the pre-registered run (about 2027-01-05 at the earliest).

## Why

The founder wants to follow whether the models make money as the experiment runs. Writing the commitments down in advance keeps the test clean: the data and rules are fixed, and nothing is decided from the provisional view.

## Accepted cost

An outside sceptic must trust that these commitments held, so the result is slightly weaker as public evidence.
