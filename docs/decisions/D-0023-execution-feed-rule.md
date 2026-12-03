# D-0023 Execution and cost feed: SIP if available, else IEX

Status: decided by the founder, 2026-12-02

## Decision

- The edge test simulates fills and charges spread costs from **SIP** (all-exchange) historical quotes if the free Basic plan provides them, and from **IEX** quotes otherwise.
- Which one applies is settled by a single check the founder runs before any evaluation data is touched: downloading one full pre-window session of quotes for one symbol from each feed (T-0001's founder probe 4). The exact success criterion and where the outcome is recorded are in the edge-test plan.
- The rule is pre-registered with the plan, so the cost model cannot be chosen after seeing results (D-0001).

## Why

SIP quotes match the national best quotes Alpaca's paper engine fills against, so costs are realistic. IEX quotes are certainly available on the free plan but usually wider than the national spread, which overstates costs and could hide a small real edge. Alpaca's documentation is inconsistent about whether the Basic plan includes historical SIP quotes (T-0001).

## Consequences

- If IEX applies, results are reported as using IEX costs, with the known bias stated.
- Paying for Algo Trader Plus ($99 a month) remains an open spending decision (`OPEN.md`).
