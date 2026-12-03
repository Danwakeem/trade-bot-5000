# D-0021 Replace the free panel model with `perplexity/pplx-decider-v1.2`

Status: decided by the founder, 2026-12-02. Amends D-0004 (the panel list only).

## Decision

- The fourth panel model is `perplexity/pplx-decider-v1.2` (paid), replacing `perplexity/pplx-decider-v1.3:free`.
- The panel is now `typesafe/jev-1.14`, `cloudflare/clef-flash`, `liquid/d1.2` and `perplexity/pplx-decider-v1.2`. Everything else in D-0004 is unchanged: pinned IDs, no fallback, served model and provider recorded with every answer.

## Why

The free model's daily request cap is 50 or 1,000 requests depending on account tier, plus 20 a minute, against about 3,490 price calls a day the edge test needs (T-0001, citing https://openrouter.ai/docs/api_reference/limits). No paid version of v1.3 is listed.

## Facts (checked 2026-12-02, `GET https://openrouter.ai/api/v1/models?output_modalities=decisions`)

- `perplexity/pplx-decider-v1.2`: released 2026-10-16, $0.02 per million input tokens, `knowledge_cutoff: null`.
- It is older than `liquid/d1.2` (2026-11-16), so the evaluation window start in D-0017 does not move.

## Consequences

- About $1.17 a month more in shadow mode, within the $15 cap (D-0008), using T-0001's estimate.
- It is the previous Perplexity version, not the newest one.
