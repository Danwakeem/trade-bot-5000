# D-0006 Conservative risk limits, kill switch, fail closed

Status: decided by the founder, 2026-12-02; merge clause superseded by D-0024

Ordinary code enforces these, whatever a model says. Changing a limit is a founder decision, and PRs that touch them are merged by the founder (D-0015).

## Limits

- Position size: at most 2% of account equity per position.
- At most 5 open positions; total exposure at most 10% of equity.
- Long only. Regular hours only. All positions closed before the market close.
- Daily loss: at 1% of the day's starting equity, cancel all orders, close all positions and halt until the next trading day.

## Kill switch

- A `HALT` file in the bot's state directory, and a CLI command that creates it, cancels all orders and closes all positions.
- The dashboard's HALT button does the same (D-0012). Resuming is only possible from the local CLI.

## Fail closed

- Market data older than 5 seconds, a model error, timeout or refusal, or an unknown answer: no new trades.
- Stop-losses are placed with the broker, so they hold if the bot crashes.
- The bot refuses to start unless the trading endpoint is `https://paper-api.alpaca.markets`. Live trading is a founder decision.
