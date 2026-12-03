# D-0027 OpenRouter cap raised to $20 per month

Status: decided by the founder, 2026-12-03. Amends D-0008 (the amount only).

## Decision

- The bot's OpenRouter key has a credit limit of **$20** with a **monthly** reset. The key's own limit was checked on 2026-12-03 (`GET /api/v1/key`: limit 20, monthly reset).
- Everything else in D-0008 stands: a `402` or `403` means no decision and no trade, and raising the cap again needs founder approval.
- Agents check the remaining limit before each batch or session and stop if the work's estimate does not fit (plan §8.4 gates).

## Why

The founder added credit to the account. The plan's estimates (D-0025) are $11.43 for December and $8.22 for January, so $20 leaves headroom for estimate error.
