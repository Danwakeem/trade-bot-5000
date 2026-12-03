# D-0016 Code and process public, data local

Status: decided by the founder, 2026-12-02

The GitHub repository is public.

## Public (committed)

Code, decisions, task records, research, test plans, edge-test verdicts and aggregate metrics, and small anonymized test fixtures.

## Local only (gitignored, never committed)

Raw market data, decision logs, account IDs, balances, order IDs, tunnel URLs, `.env` files and keys.

## Why

Leaked keys or tunnel URLs give access. Alpaca's terms may restrict redistributing raw market data; this was not checked. Changing repository visibility is a founder action.
