# D-0010 Free Alpaca data, Parquet and DuckDB, one engine

Status: decided by the founder, 2026-12-02

## Decision

- Market data: Alpaca's free Basic plan. Historical bars for backtests; the real-time IEX stream for shadow and paper trading.
- Storage, all under a gitignored `data/` directory:
  - bars and recorded quotes as Parquet files;
  - a decision log in DuckDB: timestamp, symbol, features, a hash of the question, model ID and served version, probabilities, latency, cost, and what code did and why.
- One engine runs backtest, replay and paper trading, with a swappable clock, data source and broker, so results are comparable.
- Tests use small committed fixtures and fakes, never live services.

## Facts (checked 2026-12-02, https://docs.alpaca.markets/us/docs/about-market-data-api)

- Basic plan: free; real-time equities from IEX only; 30 WebSocket symbols; historical data since 2016 from all US exchanges, except the latest 15 minutes; 200 historical API calls per minute.
- Live decisions therefore see IEX quotes, while backtests can use all-exchange bars. Record which feed each result used.
- A paid plan (Algo Trader Plus, $99/month) is open (`OPEN.md`).
