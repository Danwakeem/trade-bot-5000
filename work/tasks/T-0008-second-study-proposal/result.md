---
task: T-0008
author: architect
---

## Summary

The proposal is in `docs/research/second-study-proposal.md`. It is decision-ready and was measured on pre-window data only.

**Findings:**

- **The free plan is inadequate for mid-caps.** An IEX bar exists for only 51–72% of decision minutes, and a fresh IEX quote for 55–71% (study 1's names: 99.7% and 98.8%). Median IEX spreads are 22–33 bps, against 10–11 bps on SIP.
- **Mid-caps cost about 9 times more to trade.** The mean SIP spread is 16–18 bps, against 2.0 bps for study 1's names.
- **Mid-caps have less Alpaca news.** The most-covered liquid mid-caps get 0.83 headlines per symbol per day; study 1's names get 2.24.
- **Even SIP quotes on mid-caps are ≤ 5 s old at only 74–87% of bar closes**, so study 1's freshness and sample-day rules must change for study 2.

**Recommendation: Option B (paid).** It is news-triggered across the whole S&P MidCap 400 and uses SIP data, which needs Algo Trader Plus at $99/month. News comes by REST polling, so study 2 never touches study 1's stream connections. A feed-ablation comparison on the same cases shows whether the $99 mattered: break-even is 1.5 bps per trade.

**Alternatives:**

- A (free): 15 liquid mid-caps, every bar, IEX features. Degraded.
- C (free): earnings and news events on 15 names. Too few trades.

**Paid news, sentiment and cloud hosting are assessed and not recommended at one decision per minute.** A fifth model (Claude Haiku 5.5) is assessed as optional.

**Confidence:**

- High for the measured coverage and spread numbers: 5 sessions and 60 sampled bar closes per symbol.
- Medium for the index-wide news-bar estimate (about 2,350 a session; an extrapolation).
- Low for the per-trade volatility assumptions (40 and 60 bps) that drive the detectable edge.

## Acceptance criteria

1. **Covers items 1–6; every measured number has its method and date range, pre-window only.** §1 universes; §2 feasibility (method table in §2.1, dates 2026-08-03 to 2026-11-13); §3 costs, MDE and OpenRouter; §5 design; §6 concurrency; §7 recommendation and founder decisions. The founder's widened scope (paid options) is §4, with cost, source, effect, edge rationale and a with/without test for each.
2. **External facts sourced with check dates or marked unverified.** §8 lists them. Unverified items are marked in place: REST real-time on Basic, Algo Trader Plus connection count, Haiku in the Decisions API, the Massive Benzinga add-on, and Alpaca's news source.
3. **No returns or outcomes looked at.** Downloads and fields read:
   - Wikipedia revision 1385144038 (S&P 400 list);
   - SIP daily bars, 2026-08-03 to 2026-10-30, 400 symbols: `t`, `v`, `vw` only, for the price band and dollar-volume rank;
   - Alpaca news: 2026-10-01 to 10-31 (400 symbols) and 2026-11-02 to 11-13 (candidates plus study 1's ten): `id`, `symbols`, `updated_at` only, no headline text;
   - IEX 1-minute bars, 2026-11-09 to 11-13: `t` only (presence);
   - IEX and SIP quotes in `[τ − 5 s, τ]` at 12 bar closes per day on the same 5 sessions: `t`, `bp`, `ap`, reduced in memory to spread bps, age and a fresh flag.

   No open, high, low or close values were read, and no return, P&L or price was computed or printed. Selection used only volume, the price band and headline counts. I confirm this.
4. **Nothing data-derived beyond counts and summary statistics committed.** `experiments/T-0008/summary.json` holds symbol lists, headline counts and aggregate statistics only. Scratch data under `$TMPDIR/trade-bot-5000/T-0008/` was deleted after the run.
5. **`scripts/work-check lint` and `scripts/ci-local` pass.** Both pass; output in the PR.

**Rate limits.** The run made 200 Alpaca calls (plus 79 in a first run that stopped on a parsing bug) at no more than 14 calls/min, while study 1's download was running. There were no 429s. Study 1's data, code and plan were not touched.

## How to verify

```bash
scripts/work-check lint && scripts/ci-local
python3 -I -c 'import json; print(json.load(open("experiments/T-0008/summary.json"))["http_status_counts"])'
```

To reproduce the measurements (key-only, about 15 minutes), see `experiments/T-0008/README.md`.

## Founder actions

None required to merge. Decisions are in proposal §7, with defaults:

1. Run study 2: **yes, Option B**, shadow from 2027-01-04 at the earliest.
2. Buy Algo Trader Plus ($99/month): **yes, only with B**.
3. Universe rule (S&P 400 as of revision 1385144038, plus the eligibility filter) in place of a fixed list: **approve**.
4. Separate OpenRouter key for study 2: **yes, $15/month cap**. Study 1's key stays at $20.
5. Fifth model (Claude Haiku 5.5): **no** by default (+$7.4/month if yes).
6. Paid news or sentiment: **no**.
7. Cloud hosting for latency: **no**.
8. Study 2 freshness rule (60 s in-force SIP quote plus halt check): **approve**.

## Limitations and follow-ups

- Quotes were sampled at 60 bar closes per symbol, not all 349. Quote ages beyond 5 s were not measured.
- The index-wide news-bar count is extrapolated from the October totals and the per-headline ratios of U1 and U2.
- Spreads around news were not measured separately; they are probably wider.
- Before study 2's plan, run a key-only capability probe for real-time REST latest bars and quotes (Basic) and for REST news delay.

## Proposals

- **Side finding for study 1, not acted on:** the measured news-bar share for study 1's names is 11.6%, against the 30% assumed in plan v1.2 §8.4. With-news call costs will come in lower than estimated.
