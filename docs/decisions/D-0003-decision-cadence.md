# D-0003 One decision per 1-minute bar, 1,500 ms budget

Status: decided by the founder, 2026-12-02; backtest fills refined by D-0022

## Decision

- The bot decides once per symbol after each 1-minute bar closes (about 390 decisions per symbol per day).
- "High speed" means: the model call times out at **1,000 ms**, and the order is submitted within **1,500 ms** of the bar close. If either budget is missed, the bot skips that bar and logs why.
- Sub-second or tick-level trading is out of scope.

## Why

Measured decision-model latency is 175 ms (OpenRouter median) to 358–611 ms (independent test), which rules out high-frequency trading (https://ankush.one/blogs/jev-ai-agents/, checked 2026-12-02).

## Consequences

Backtests use 1-minute bars. Latency (feature build, model call, order submit) is logged for every decision.
