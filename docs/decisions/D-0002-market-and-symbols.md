# D-0002 Ten liquid US stocks and ETFs, regular hours

Status: decided by the founder, 2026-12-02

## Decision

- Market: US stocks and ETFs.
- Symbols: SPY, QQQ, AAPL, MSFT, NVDA, AMZN, META, GOOGL, TSLA, AMD.
- Regular trading hours only (09:30–16:00 America/New_York, exchange calendar from Alpaca).

## Why

No commissions, tight spreads, and ten symbols fit the free plan's 30-symbol real-time limit. Crypto trades 24/7 with free data, but Alpaca charges 0.15% maker / 0.25% taker per side, which a minute-level edge rarely covers (https://alpaca.markets/support/crypto-maker-taker-gmt-faq, checked 2026-12-02).

## Notes

- FINRA removed the pattern-day-trader designation and the $25,000 minimum on 2026-06-04, and Alpaca says it applied the new intraday margin framework in production. **Not verified for paper accounts**; check before relying on it.
- Changing the symbol list is a founder decision.
