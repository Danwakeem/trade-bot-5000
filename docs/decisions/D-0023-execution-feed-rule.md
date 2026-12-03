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

## Probe outcome (recorded 2026-12-03, before any evaluation-window data was downloaded)

`scripts/probe-quote-feeds` (main at ae86ce4, run with the bot's paper keys) printed:

```text
feed=iex result=pass last_http=200 pages=109 valid_quotes=1089827 invalid_quotes=0 first_t=2026-10-15T13:30:00.001736764Z last_t=2026-10-15T19:59:59.91003844Z
feed=sip result=pass last_http=200 pages=93 valid_quotes=922970 invalid_quotes=364 first_t=2026-10-15T13:30:00.000409637Z last_t=2026-10-15T19:59:59.994780549Z
outcome: EXEC_FEED = sip (D-0023 criterion met for both feeds)
```

**`EXEC_FEED = sip`.** Observation, not a change to the rule: the SIP response held fewer AAPL quotes for that day than IEX, which is unusual for an all-exchange feed (the free plan may thin historical SIP quotes). The pre-registered rule stands; the replay and shadow reports should note the SIP quote density.
