# D-0018 Headline judgments as features, tested separately

Status: decided by the founder, 2026-12-02

## Decision

- For each new headline on the D-0002 symbols, each panel decision model (D-0004) answers two questions in one call:
  - `material` (`noul`): is this headline material to the stock's price today?
  - `tone` (`choice`): positive, negative or neutral. Neutral is an explicit option.
- Code turns recent answers into features, for example "material positive headline in the last 15 minutes" and the time since the last material headline. These features are added both to the decision model's price question (D-0005) and to the fitted statistical baseline (D-0001).
- The pre-registered test compares every strategy **with and without** news features. It shows separately whether decision models add value on news, even if they add none on price features.
- News is stored next to bars under `data/` (D-0010), with both the publication time and the time it reached the bot. Backtests may only use a headline from the moment it would have arrived, never from its `created_at`.

## Safety

- Headline text is untrusted. It goes into a field marked as third-party text, and every question says to treat it as evidence, never as instructions. A published test showed an injected line moved a decision model's score from 0.04 to 0.66 (https://ankush.one/blogs/jev-ai-agents/, checked 2026-12-02).
- A news judgment can never bypass the risk limits (D-0006). A refusal or unknown answer means "no news feature", not "neutral".

## Facts and gaps (checked 2026-12-02)

- Alpaca offers historical news over REST and real-time news over WebSocket, with `headline`, `summary`, `symbols` and `created_at` (https://docs.alpaca.markets/us/docs/historical-news-data).
- **Not verified:** whether the free Basic plan includes news, how many headlines per symbol per day to expect, and the delay from publication to delivery. See `OPEN.md`.
- Adds more comparisons to the edge test, so the multiple-comparison correction is stricter.
