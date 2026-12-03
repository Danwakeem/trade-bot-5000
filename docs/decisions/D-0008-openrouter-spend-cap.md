# D-0008 OpenRouter key capped at $15 per month

Status: decided by the founder, 2026-12-02; amount raised to $20 by D-0027

## Decision

- The OpenRouter API key used by the bot has a credit limit of **$15** with a **monthly** reset, set by the founder in the OpenRouter dashboard.
- A `402` or `403` from OpenRouter (credit or budget exhausted) means "no decision", so no trade. It is logged and shown in the dashboard.
- Raising the cap, or any other paid service, needs founder approval.

## Estimate (assumption: about 600 input tokens per call)

- Live: 10 symbols x 390 bars x 21 days = 81,900 calls per model per month = 49.1M tokens. Jev $2.06 + Clef-flash $1.87 + d1.2 $0.98 + free model $0 = **about $4.90 per month**.
- Backtest: about 34 trading days x 390 x 10 = 132,600 calls per model, **about $8 per full pass** over all four models.

News judgments (D-0018) add one call per headline per model. Headline volume is not verified; at an assumed 200 headlines a day across all symbols that is about 4,200 calls per model per month, well under $0.50 in total.

Prices from `GET https://openrouter.ai/api/v1/models?output_modalities=decisions`, checked 2026-12-02. Per-key limits with monthly reset: https://openrouter.ai/docs/api_reference/limits.
