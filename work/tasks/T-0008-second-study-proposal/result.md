---
task: T-0008
author: architect
---

## Summary

The proposal is in `docs/research/second-study-proposal.md`, now at revision 2 after the failed review of PR #16. It is decision-ready and was measured on pre-window data only.

**Findings (labels as in the proposal):**

- **The free plan is inadequate for mid-caps [measured].** An IEX bar exists for only 51–72% of decision minutes, and a fresh IEX quote for 55–71% (study 1's names: about 99%).
- **Mid-caps cost about 7 times more to trade [measured spreads; sourced fee rates].** Cost per trade is about 16.6–17.8 bps (mean SIP spread plus 0.25 bps fees), against about 2.2 bps for study 1's names.
- **Index-wide news volume [measured].** All 387 eligible names give **2,908 news bars per session**, from 136 article–symbol pairs per session. The central case is about 19.3 trades/day.
- **Detectable edge [assumed dispersion].** One paired comparison over 20 days can detect about **10.7 bps per trade one-sided, or 16.4 bps at Holm's cutoff**; the range is 7–31 bps across the low case and the 40–80 bps SD assumptions. It is not a pass threshold.
- **OpenRouter.** Study 2 costs **$0.491/session**, or **$10.31/month**, including headlines and the feed ablation. Combined with study 1: December $15.0, January $17.55. With a Haiku arm (its feed-ablation calls included): December $18.9, January $27.28, and study 2's own key spends $19.06 in January against a $25 cap.
- **Break-even for Algo Trader Plus [arithmetic].** About **1.24 bps per trade**, model cost included. The feed ablation can only detect differences of at least 18.6 bps, so the study cannot show that the $99 paid for itself.

**Recommendation: Option B (paid).** It is news-triggered across the whole S&P MidCap 400 and needs Algo Trader Plus at $99/month. Revision 4 states the study-1-priority rules as requirements for study 2's plan (proposal §6):

- **Alpaca contention is prevented.**
  - Option A (Basic) makes **zero** REST calls during study 1's sessions, and so **cannot run alongside study 1 on Basic**: no free connection for its own streams.
  - Option B: blackout around each bar close and 60/min in session; bulk jobs at 5,000/min, 19:00–07:30 ET. Worst case `3 × 171.4 + 5,000 = 5,514` ≤ 10,000.
- **Model-call contention is detected and limited, not prevented.**
  - A hard cap of 16 study 2 calls in flight, dispatched after study 1's window.
  - OpenRouter per-account and per-key capacity and rate limits are marked **unverified**.
  - A canary on a non-evaluation day (alternating on and off blocks; pass if study 1's combined lost-decision rate, all model-local no-decisions ÷ scheduled price calls, stays within 0.5 points).
  - A watchdog that stops study 2 at a rise of more than 0.5 points over the pre-overlap baseline, for the rest of the session and until the cause is found.
- **Residual risk:** the watchdog stops study 2 at the first breach. The trigger is one combined lost-decision rate, 0.5 points above the same combined baseline. Harm below it, about 78–91 excess lost study 1 decisions above baseline at full-session volume when the watchdog does not trip (all model-local causes combined; not an absolute cap), can recur every overlapping session, and headline-judgment loss may go undetected. This is founder decision 10.
- **Revision 5: per-bar case cap by configuration.** A call budget of 160 call-slots gives at least 13 cases per bar with 4 models (12 calls per ablation case) and 10 with 5 models (15). Excess cases are dropped in a fixed date-and-symbol hash order, out of support for every strategy. Calibration measures how often the cap binds.

**Alternatives:**

- A (free): every bar on U1. Degraded.
- C (free): earnings-day news bars. Too few trades.

**Paid news, sentiment and hosting:** not now. Each comes with a free check to run first.

**Confidence:**

- High for the coverage, spread and news counts (measured).
- Medium for using Nov 2–13 news volume as a January forecast; it is bracketed at half.
- Low for the per-trade SD assumptions that drive the detectable edge.

## Acceptance criteria

1. **Covers items 1–6; every measured number has its method and date range, pre-window only.** §1 universes; §2 feasibility (method table in §2.1, dates 2026-08-03 to 2026-11-13); §3 costs, MDE and OpenRouter; §5 design; §6 concurrency; §7 recommendation and founder decisions. The founder's widened scope (paid options) is §4, with cost, source, effect, edge rationale and a with/without test for each.
2. **External facts sourced with check dates or marked unverified.** §8 lists them. Unverified items are marked in place: REST real-time on Basic, Algo Trader Plus connection count, Haiku in the Decisions API, the Massive Benzinga add-on, and Alpaca's news source.
3. **No returns or outcomes looked at.** Downloads and fields read:
   - Wikipedia revision 1385144038 (S&P 400 list);
   - SIP daily bars, 2026-08-03 to 2026-10-30, 400 symbols: `t`, `v`, `vw` only, for the price band and dollar-volume rank;
   - Alpaca news: 2026-10-01 to 10-31 (400 symbols) and 2026-11-02 to 11-13 (candidates plus study 1's ten): `id`, `symbols`, `updated_at` only, no headline text;
   - IEX 1-minute bars, 2026-11-09 to 11-13: `t` only (presence);
   - IEX and SIP quotes in `[τ − 5 s, τ]` at 12 bar closes per day on the same 5 sessions: `t`, `bp`, `ap`, reduced in memory to spread bps, age and a fresh flag;
   - revision 2: SIP daily bars again (eligibility, `t`, `v`, `vw`) and Alpaca news for the 387 eligible names, 2026-11-02T05:00Z to 11-14T05:00Z (`id`, `symbols`, `updated_at`), 33 calls, all HTTP 200.

   No open, high, low or close values were read, and no return or P&L was computed. No raw price was inspected by the author; the code used VWAP and bid/ask values only to compute the price band, dollar volume and spreads. Selection used only volume, the price band and headline counts. I confirm this.
4. **Nothing data-derived beyond counts and summary statistics committed.** `experiments/T-0008/summary.json` holds symbol lists, headline counts and aggregate statistics only. Scratch data under `$TMPDIR/trade-bot-5000/T-0008/` was deleted after the run.
5. **`scripts/work-check lint` and `scripts/ci-local` pass.** Both pass; output in the PR.

**Rate limits.** The runs made 200 Alpaca calls, 79 in a first run that stopped on a parsing bug, and 33 in revision 2's `index-news` run, at no more than 14 calls/min, while study 1's download was running. There were no 429s. Study 1's data, code and plan were not touched.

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
4. Separate OpenRouter key for study 2: **yes, $15/month cap**. Study 1's key stays at $20. This approves combined spend of up to $35/month, against about $15–18 expected.
5. Fifth model (Claude Haiku 5.5): **no** by default. If yes, raise study 2's cap to $25: +$9.73 in January (feed-ablation calls included) and +$3.87 one-time.
6. Paid news or sentiment: **no, not yet**. Check the source mix and delivery age first.
7. Cloud hosting for latency: **no, not yet**. Check study 1's latency telemetry first.
8. Freshness rule: **approve** choosing it in calibration from 5/15/30/60 s, starting from 60 s plus a halt check.
9. Study-1-priority requirements for study 2's plan (proposal §6): **approve**, as a condition of starting study 2.
10. Accept the residual model-call risk: about 78–91 excess lost study 1 decisions above baseline at full-session volume when the watchdog does not trip (all model-local causes combined; not an absolute cap), recurring every overlapping session, plus possible undetected headline-judgment loss. Default: **accept only after the canary passes**. The risk-free alternative is to start study 2 after study 1's `S*`.

## Limitations and follow-ups

- Quotes were sampled at 60 bar closes per symbol, not all 349. Quote ages beyond 5 s were not measured.
- The index-wide news-bar count is measured on Nov 2–13, the tail of the Q3 earnings season. Live news bars also need judged headlines, so January may be lower; it is bracketed at half.
- The joint bar-and-quote availability (the two were measured on different grids), per-day freshness, ages beyond 5 s, the IEX-vs-SIP ask order, the per-bar maximum of news-bar cases and the earnings-day intersection were not measured.
- Spreads around news were not measured separately; they are probably wider.
- Before study 2's plan, run a key-only capability probe for real-time REST latest bars and quotes (Basic) and for REST news delay.

## Proposals

- **Side finding for study 1, not acted on:** the measured news-bar share for study 1's names is 11.6%, against the 30% assumed in plan v1.2 §8.4. With-news call costs will come in lower than estimated.
