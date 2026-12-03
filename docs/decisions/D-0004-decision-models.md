# D-0004 Pinned panel of four decision models, no fallback

Status: decided by the founder, 2026-12-02; panel amended by D-0021

## Decision

- Models are reached through OpenRouter's Decisions API (`POST https://openrouter.ai/api/alpha/decisions`, marked alpha).
- Panel, compared on the same cases:
  - `typesafe/jev-1.14` (released 2026-10-14, $0.042 per million input tokens)
  - `cloudflare/clef-flash` (released about 2026-10-01, $0.038)
  - `liquid/d1.2` (released 2026-11-16, $0.02)
  - `perplexity/pplx-decider-v1.3:free` (released 2026-11-12, free)
- Pin these IDs. Never use `~...-latest` aliases. Record the `model` and `provider` returned with every answer; a change is an alert and sends that model back to shadow mode.
- Timeout 1,000 ms (D-0003). **No fallback to another model**: an error, timeout, refusal, missing answer or unexpected answer type means "no decision", so no trade.
- Adding or replacing a model is a founder decision.

## Why

Thresholds do not transfer between decision models, and Jev's probabilities moved by up to 0.35 between September and October 2026 under the same version name, varying by up to 0.10 between identical calls (https://construct.computer/blog/clef-vs-jev-benchmark/, checked 2026-12-02). A fallback model would be read with the wrong thresholds.

## Facts and gaps (checked 2026-12-02)

- Model list and prices: `GET https://openrouter.ai/api/v1/models?output_modalities=decisions`. Every decision model listed `knowledge_cutoff: null`.
- Free models have a daily request cap. The size was not verified; see `OPEN.md`.
