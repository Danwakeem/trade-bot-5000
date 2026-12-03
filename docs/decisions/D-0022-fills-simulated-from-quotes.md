# D-0022 Simulate fills from quotes, not 1-minute bars

Status: decided by the founder, 2026-12-02. Refines D-0003 ("Backtests use 1-minute bars").

## Decision

- Decisions stay once per symbol per closed 1-minute bar, with the D-0003 budgets.
- In backtests and replay, orders are simulated as submitted at bar close + 1.5 s (the latest D-0003 allows) and fill, stop out, take profit or exit only against quotes in force from the submission time on. The exact rules are in the pre-registered edge-test plan (T-0001).
- Features still come from 1-minute bars (and quotes where the plan says so).

## Why

Filling from 1-minute bars lets an order fill on prices from before it was sent, and cannot tell whether the stop or the target was hit first inside a bar. Quotes remove both problems. The reviewer of T-0001 judged it a better design.

## Consequences

- Backtests need historical quote data for the D-0002 symbols, from the feed chosen under D-0023.
- The harness (T-0002) fills from bars; a follow-up task aligns it with the plan.
