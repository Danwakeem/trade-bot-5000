# D-0005 One `choice` question on computed features; code places orders

Status: decided by the founder, 2026-12-02

## Decision

- Code computes the features: returns over 1, 5 and 15 minutes, recent volatility, quoted spread, volume relative to normal for the time of day, time of day, and distance from VWAP. The model never does arithmetic.
- News features from headline judgments are added as well (D-0018).
- The model gets these features as `state` and answers one `choice` question: will the price be **up**, **down** or **flat** over the next 5 minutes. "Flat" is an explicit option.
- Code reads the probability, not just the top label. It acts only when the probability of "up" clears a threshold set **per model** on held-out data.
- Orders: fixed-size limit entry with a stop-loss and a take-profit, and a time exit after 5 minutes. Long only.
- A model suggests; ordinary code decides whether to place an order and enforces the risk limits (D-0006).

## Why

Published tests say decision models are weak at arithmetic and date comparison, and `score` questions are the least calibrated (https://ankush.one/blogs/jev-ai-agents/, checked 2026-12-02).

## Open

The stop-loss and take-profit distances and the thresholds are not decided; see `OPEN.md`.
