# Second study: mid-cap, news-driven stocks (proposal)

Status: **proposal for the founder (T-0008). Nothing here is decided.** Symbols are the founder's decision (D-0002), and so are purchases and spending (D-0010, D-0027). This is not the pre-registered plan for study 2. That plan is written after the founder chooses an option.

Written 2026-12-03 and 2026-12-04 UTC by the architect agent. Every measurement uses dates on or before 2026-11-13 (pre-window). No returns, outcomes or prices were looked at (see "What was read", §2.1).

## Summary

- **The free plan is not good enough for mid-caps.** On the selected mid-caps, an IEX 1-minute bar exists for only 51–72% of decision minutes, and an IEX quote updated in the last 5 seconds exists at only 55–71% of bar closes. Study 1's names reach 99.7% and 98.8%. Median IEX spreads are 22–33 bps, against 10–11 bps for the consolidated (SIP) quote. A free-plan study 2 would lose about half its cases and feed the models a misleading spread feature.
- **Mid-caps cost about 9 times more to trade than study 1's names.** The mean SIP spread is 16–18 bps (one round trip pays about one full spread), against 2.0 bps for study 1's ten symbols.
- **Mid-caps have less Alpaca news, not more.** The 15 most-covered liquid mid-caps averaged 0.83 headlines per symbol per day, against 2.24 for study 1's names. A news-driven design therefore has to cover many mid-caps and act only around their headlines.
- **Recommendation: Option B (paid).** It runs a news-triggered study across the whole S&P MidCap 400, deciding only in the 60 minutes after a headline. It needs Algo Trader Plus ($99/month) for real-time SIP bars and quotes on 400 symbols. It reads news by REST polling, so it never touches study 1's stream connections. A secondary comparison on the same cases (SIP features vs IEX features) shows whether the data subscription is what makes any difference.
- **Honest prior: an edge is still unlikely.** To pass, a model must earn roughly 30–35 bps per trade gross in about 5 minutes: about 17 bps of spread and fees plus the 12–18 bps the test can detect at 20 days. Typical post-headline 5-minute moves are assumed to be about 60 bps. If there is an edge in this project's reach, news windows in less-covered stocks are the most plausible place for it.

## 1. Universe options

All three options start from one mechanical, outcome-free list: **the S&P MidCap 400 constituents in Wikipedia revision 1385144038 (2026-11-12T02:50:20Z)**, the last revision on or before 2026-11-13 ([List of S&P 400 companies](https://en.wikipedia.org/w/index.php?oldid=1385144038), retrieved 2026-12-03). 400 symbols, SHA-256 of the extracted list `24bda36c…6cae6`. The current page (edited 2026-11-19) differs by two additions and two removals. The as-of revision is used, so post-window membership changes play no part.

**Eligibility filter (all options).** Using SIP daily bars from 2026-08-03 to 2026-10-30 (64 sessions), a symbol is eligible if it traded on at least 80% of sessions and its median daily VWAP is between $10 and $500. The price band keeps spreads in basis points reasonable and `N = floor(2000/L) ≥ 4`. 387 of 400 were eligible, and 13 failed the price band. Only `v` and `vw` were read from these bars, never open, high, low or close. Nothing about direction or returns enters.

| Option | Rule (fixed in advance) | Result on the pre-window data |
| --- | --- | --- |
| **U1: liquid mid-caps** | Top 15 eligible by median daily dollar volume (`v × vw`), Aug–Oct 2026; ties by symbol | AAL, PATH, CDE, HL, SMTC, DT, MTSI, FN, DKS, BURL, CTVA, MTZ, MKSI, ENTG, NVT |
| **U2: most-covered mid-caps** | Among eligible symbols in the top half by dollar volume, top 15 by Alpaca headline count in October 2026; ties by dollar volume, then symbol | JEF, AAL, EVR, H, TOL, TRU, CG, KTOS, HLI, CART, NYT, ACI, SFM, ALK, HUBS (October counts 39 down to 15) |
| **U3: news-triggered, whole index** | Every eligible symbol (387). A case exists only on a **news bar**: at least one headline for that symbol arrived in the last 60 minutes (study 1's `news_any_60m ≥ 1`) | No fixed list. About 2,350 news bars per session (estimate, §2.4) |

Fifteen symbols is the most that fits next to study 1's ten under the free plan's 30-symbol WebSocket limit.

**Residual selection risks (stated, not removed):**

- Index membership and dollar volume are not returns, but both correlate with past moves. Index promotions and demotions follow market-cap changes, and volume rises after large moves.
- U2 ranks by October headline counts. To avoid a winner's-curse inflation, its news rate is measured on 2026-11-02 to 11-13, outside the ranking month.
- No option looked at prices, returns or any outcome. The selection script prints no per-symbol liquidity values.

## 2. Data feasibility, measured (pre-window only)

### 2.1 Method

Script: `experiments/T-0008/probe.py`, run on 2026-12-04 00:03–00:17 UTC through `scripts/with-keys`. It made 200 Alpaca calls, all HTTP 200, at a rate of no more than 14 per minute while study 1's calibration download was running. A first run stopped on a timestamp-parsing bug after 79 calls. The rerun reproduced its selections and news numbers exactly. Aggregates are in `experiments/T-0008/summary.json`.

**What was read:**

- daily bars: `t`, `v` and `vw`;
- 1-minute IEX bars: `t` only (presence);
- quotes: `t`, `bp` and `ap`, reduced at once to spread in bps, quote age and a freshness flag;
- news: `id`, `symbols` and `updated_at` (no headline text).

Nothing else was kept.

| Measurement | Dates (all pre-window) | Rule |
| --- | --- | --- |
| Headlines per symbol per day, news-bar share | 10 sessions, 2026-11-02 to 11-13 | Arrival = `updated_at + 120 s` (plan v1.2 §2.2). A news bar is an eligible `τ` (10:01 to 15:49 ET) with an arrival in `[max(τ − 60 min, 08:55), τ)` |
| IEX 1-minute bar density | 5 sessions, 2026-11-09 to 11-13 | Share of eligible bars `i = 30…378` that have an IEX bar |
| Quote freshness and spread, IEX and SIP | Same 5 sessions, 12 bar closes per day (10:01, 10:31, …, 15:31 ET) | Last valid quote (`0 < bp ≤ ap`) in `[τ − 5 s, τ]`. *Fresh* = one exists (plan v1.2's 5-second rule). Spread = `1e4 (ap − bp)/mid` |

**Limitation:** quotes are sampled at 60 bar closes per symbol, not at all 349. Ages beyond 5 seconds were not measured.

### 2.2 Results

| | U1 (15) | U2 (15) | Study 1's 10 (reference) |
| --- | --- | --- | --- |
| Headlines per symbol per day (mean / median) | 0.49 / 0 | 0.83 / 1 | 2.24 / 2 |
| Symbol-days with no headline | 97 of 150 | 68 of 150 | 31 of 100 |
| Share of headlines arriving 08:55–16:00 ET | 47% | 48% | 46% |
| News-bar share of eligible bars | 2.6% | 4.7% | 11.6% |
| News bars per session, all symbols | 137 | 245 | 405 |
| IEX bar density (mean; worst symbol) | 72%; 32% | 51%; 19% | 99.7%; 98.5% |
| IEX quote fresh at `τ` | 71% | 55% | 98.8% |
| IEX spread, bps (median / mean / p90) | 22.5 / 255 / 854 | 33.1 / 252 / 726 | 6.0 / 25 / 68 |
| SIP quote fresh at `τ` | 87% | 74% | 99.8% |
| SIP spread, bps (median / mean / p90) | 10.7 / 17.6 / 38.9 | 10.1 / 16.3 / 35.9 | 1.4 / 2.0 / 4.3 |
| SIP per-symbol median spread, range | 6.6–29.9 | 5.1–38.0 | 0.3–3.9 |

Side finding for study 1, not acted on: its measured news-bar share (11.6%) is well below the 30% plan v1.2 assumed for cost (§8.4), so study 1's with-news calls should cost less than estimated.

### 2.3 Is the free data good enough?

**No, not for mid-caps, at three points:**

1. **Features.** Plan v1.2 needs IEX bar `i` and a fresh IEX snapshot quote for a case to be decidable. At 51–72% bar density and 55–71% quote freshness, roughly half the cases would not be decidable. Assumption: the two losses overlap, so about 55% of cases stay decidable. The surviving cases are biased toward busy minutes.
2. **The spread feature and limit price.** IEX quotes on mid-caps are often far wider than the national quote: a mean of about 250 bps against 17 bps. `spread_bps` would mislead the models. `L` (the IEX ask) is usually above the national ask, so fills still happen, but at the SIP ask.
3. **Execution coverage.** Even SIP quotes are "fresh" (≤ 5 s old) at only 74–87% of bar closes. Quiet mid-caps keep the same national quote for longer than 5 s. Plan v1.2's sample-day rule (≥ 95% fresh) would reject nearly every mid-cap session on either feed. **Study 2 must change the freshness rule** whatever the plan. Proposed: an SIP quote stays in force until replaced, with a cap of 60 s plus a halt check from the status channel. This would be study 2's plan decision.

**Spending decision, stated plainly:** a study on mid-cap stocks that is worth its cost needs **Alpaca Algo Trader Plus at $99/month** for real-time SIP bars and quotes. On the free plan, study 2 is possible (Option A) but degraded: about half the cases, a misleading spread feature and a different freshness rule.

### 2.4 Index-wide news volume (estimate for U3)

October 2026 returned 2,677 articles for the 400 symbols (counted once per 100-symbol query, so articles naming symbols in different chunks may be counted more than once).

- Headlines per session: 2,677 / 22 sessions ≈ **122**.
- News bars per headline: 137.4 / (0.49 × 15) = 18.7 for U1 and 245 / (0.83 × 15) = 19.7 for U2; ≈ 19.2.
- Estimate: 122 × 19.2 ≈ **2,350 news bars per session** across the index.

This is an extrapolation and should be checked in study 2's calibration.

## 3. Costs and economics

### 3.1 Assumptions

- Position $2,000 (2% of E, as in plan v1.2).
- Trades per decision: `q × 0.70 × 0.95` with `q = 0.01` (plan v1.2 §8.1).
- Per-trade P&L standard deviation:
  - $8 (40 bps) for every-bar mid-cap trades. Assumed: about 40% annual volatility gives a 5-minute σ of `0.40/√252/√78 = 28.5 bps`, rounded up for the bracket;
  - $12 (60 bps) in news windows. Assumed: 1.5 times higher, not measured.
- Paired comparison with zero correlation and 20 sample days, as in plan v1.2 §7.7.
- Spread cost per round trip ≈ one full SIP spread; mean measured 16.3–17.6 bps.
- Fees ≈ 0.6 bps: SEC 0.21 bps plus TAF `40 × 0.000195 / 2000 = 0.39` bps for a $50 stock; CAT negligible.

### 3.2 Detectable edge against cost

`σ_Δ = sd × √trades × √2`, `SE = σ_Δ / √20`, MDE (80% power) = `(1.645 + 0.842) SE` one-sided and `(2.955 + 0.842) SE` at Holm's smallest cutoff.

| Design | Trades/day | σ_Δ | SE | MDE one-sided | MDE Holm | Mean cost per trade |
| --- | --- | --- | --- | --- | --- | --- |
| Study 1 (plan §7.7, reference) | 23 | $33.91 | $7.58 | 4.1 bps | 6.3 bps | ≈ 2.6 bps (2.0 spread + 0.6 fees) |
| A: U1 every bar, all cases decidable | `5,235 × 0.00665 = 34.8` | $66.75 | $14.93 | `37.12/34.8/2000` = **5.3 bps** | **8.1 bps** | ≈ 18 bps |
| A on the free plan (55% decidable) | 19.1 | $49.51 | $11.07 | 7.2 bps | 11.0 bps | ≈ 18 bps |
| B: index-wide news bars | `2,350 × 0.00665 = 15.6` | $67.09 | $15.00 | **11.9 bps** | **18.2 bps** | ≈ 17 bps, likely more near news (spreads widen; not measured) |
| B at 40 sample days | 15.6 | $67.09 | $10.61 | 8.4 bps | 12.9 bps | same |

**Reading the table.** The test passes only if a model beats buy-and-hold (B1) as well as the random-entry baseline (B2). B1 pays almost no spread, so a model must cover the spread on its own:

- under Option A, gross ≈ 18 + 5…8 ≈ **23–26 bps** per trade, against a typical 5-minute move of about 28 bps;
- under Option B, gross ≈ 17 + 12…18 ≈ **29–35 bps**, against an assumed 60 bps in news windows.

Relative to how far the price typically moves, B asks less of a model (about half a typical move, against 0.8–0.9 for A). That is the economic case for news-triggered decisions: costs are about the same, and the moves are larger.

### 3.3 OpenRouter cost

Four-model input price `0.042 + 0.038 + 0.020 + 0.020 = $0.120` per million tokens (plan §8.4). At 600 tokens per price call, one case-variant across four models costs **$0.000072**. Headlines are 300 tokens.

| | Per session | Per month (21 sessions) | One-time |
| --- | --- | --- | --- |
| A (U1 every bar, 15 symbols) | `(5,235 + 136 news-bar calls) × 600 × 0.12e-6` = **$0.387** | $8.12 | calibration (`i ≡ 0 mod 3`, 21 sessions × 15 × 117 = 36,855 cases) $2.65 |
| B (index news bars, both variants) | `2,350 × 2 × $0.000072` = **$0.338** | $7.11 | calibration (1 in 3 news bars) $2.37; calibration headlines $0.09; B4-news training headlines (`252 × 122 × 300 tokens`) $1.11 |
| B plus a fifth model, Claude Haiku 5.5 (§4.3) | +`4,700 × (600 × 0.10 + 30 × 0.50)/1e6` = +$0.353 | +$7.41 | +about $2.4 |
| Study 1 (plan §8.4) | $0.334 | January $8.22 | |

**Does $20/month cover both?** Only just, without the fifth model:

- December: study 1 $11.43 plus study 2's calibration about $3.6, total **$15.0**;
- January: study 1 $8.22 plus B, 19 sessions × $0.338 = $6.42, total **$14.6**. Adding Haiku 5.5 makes it about **$22.0**, which does not fit.

These are input-token estimates with the plan's assumptions. Study 1's gate (re-projection after the first 1,000 calls) applies to study 2 too.

## 4. Paid options

Every price below is monthly, from the source named, checked 2026-12-03. Pages are third-party data.

### 4.1 Market data: Alpaca Algo Trader Plus, $99/month. **Recommended (with Option B).**

- **Source:** [About Market Data API](https://docs.alpaca.markets/us/docs/about-market-data-api) (checked 2026-12-03): Basic is free with IEX real-time, 30 WebSocket symbols, a "latest 15 minutes" historical limit and 200 calls/min. Algo Trader Plus is $99 with all US exchanges, unlimited symbols, no historical limitation and 10,000 calls/min.
- **What it changes:**
  - real-time SIP bars and quotes, so feature coverage goes from about 50–70% to the SIP levels in §2.2;
  - unlimited symbols, which makes the index-wide U3 possible;
  - 50 times the REST rate limit, so study 2's downloads cannot crowd out study 1's.
- **Why it might create or reveal an edge:** it doesn't create one. It removes a measurement failure. On mid-caps, IEX shows a different and much wider market than the one orders fill in. Without it, a "no edge" result could just reflect bad inputs.
- **How the study shows whether it paid for itself:** a **feed ablation** on the same cases. On a fixed 1-in-3 subsample of news-bar cases, each no-news price call is also sent with features computed from IEX data. The IEX-feature strategy and the SIP-feature strategy then face the same baselines and SIP execution. The cost is about +$0.06/session.
  - Break-even: $99 / 21 = $4.71 a session. At 15.6 trades of $2,000, that is **1.5 bps per trade**.
  - The subscription pays for itself only if the SIP variant beats the IEX variant by more than that, net, and the strategy itself has a positive net edge.

### 4.2 Faster or richer news

| Option | Monthly cost (source, checked 2026-12-03) | What it changes | Can it help at one decision per minute? |
| --- | --- | --- | --- |
| Benzinga newsfeed, direct | Not published; licensing by email ([Benzinga API docs](https://docs.benzinga.com/introduction/introduction)) | TCP/WebSocket push; importance, channel and topic tags | **Probably not.** Alpaca's news API is itself described as Benzinga's feed (Alpaca's 2022 announcement, cited in plan §11; not re-checked). This would buy the same stories, maybe seconds earlier, plus tags. |
| Benzinga News through Massive (Polygon) | $99, individual use (secondary sources: [Finks](https://finks.ai/api/compare/benzinga), [Gloom](https://gloom.sh/alternatives/benzinga-api); the add-on row was not confirmed on [massive.com/pricing](https://massive.com/pricing)) | Same Benzinga content, full text | **No**, for the same reason. |
| Finnhub news sentiment | Premium; Market Data plans from $49.99 per secondary source ([Edgrapi](https://edgrapi.com/blog/finnhub-api)); [Finnhub pricing](https://finnhub.io/pricing) shows Free and All-in-One $3,500 | Weekly per-company buzz and sentiment | **No.** It is a weekly aggregate, far too slow for 5-minute trades. |
| Finnhub earnings calendar (free tier) | $0 ([Finnhub docs](https://finnhub.io/docs/api/earnings-calendar): 1 month of history and updates, with `bmo`/`amc` timing) | Mechanical earnings-day flags | **Possibly**, as a free event filter (Option C). |
| Enterprise sentiment and event feeds (for example RavenPack) | Contract pricing, not published | Entity-level event tags | Not assessed; out of scale for this project. |

**Recommendation:** buy no news product now. Study 1 already logs Alpaca news delivery age (plan §10, item 5). If that telemetry shows Alpaca headlines arriving minutes late, revisit a push feed, and test it the same way as §4.1: judge each headline from both sources and compare strategies on identical cases.

### 4.3 Faster or better decision models

Study 2 may pin its own panel without breaking the no-fallback rule (D-0004): a fixed list of models, each with a pinned endpoint and no substitution.

- **Candidate: `anthropic/claude-haiku-5.5`.** Input $0.10/M, output $0.50/M, created 2026-10-07, which is before `liquid/d1.2`, so the window start is unaffected ([OpenRouter models API](https://openrouter.ai/api/v1/models), fetched 2026-12-03). Cost: about +$0.35/session for Option B (§3.3).
- **Why it might help:** headline judgment is where a stronger language model could plausibly add value, while the price question is a pattern-matching task the small panel models were built for.
- **Unverified:** whether the Decisions API serves this model, and its latency against the 1,000 ms timeout. The endpoint-pin step (plan v1.2 §3.4) would settle both before calibration.
- **How the study would show it:** it is simply a fifth arm, with the same cases, baselines and Holm family (40 comparisons; smallest cutoff 0.00125).
- **Recommendation:** add it only if the founder raises the OpenRouter cap (§3.3). Otherwise keep study 2 on study 1's four models, so the two studies stay comparable.

### 4.4 Hosting

- **Price:** an AWS Lightsail instance in us-east-1 costs $5–12/month ([Lightsail bundles](https://docs.aws.amazon.com/lightsail/latest/userguide/amazon-lightsail-bundles.html), checked 2026-12-03).
- **Latency: no meaningful gain at our speed.** Decisions happen once per bar with a 1.5 s submission budget. The model call (up to 1,000 ms through OpenRouter) dominates. A home connection adds tens of milliseconds, and fills are simulated from quotes either way.
- **What it would improve:** uptime, meaning fewer outage cases.
- **Recommendation:** not for edge. Keep it as the existing open question on always-on hosting (`OPEN.md`).

## 5. Design: what carries over and what changes

**Carries over unchanged from plan v1.2:**

- the event procedure (§4.1), with quote fills, submission at `τ + 1.5 s`, and SIP execution and costs;
- the four baselines (B1 exposure-matched buy-and-hold, B2 random entries, B3 momentum, B4 logistic regression with and without news);
- statistics: daily paired differences, the bootstrap, and Holm over the family;
- risk limits (D-0006): $2,000 positions, at most 5 open, at most 10% of E, a −$1,000 daily halt;
- identity freezes, sealed completion logs, the publication gate and "no P&L before the run".

**Must change (each becomes a decision in study 2's own plan):**

| Item | Proposed for study 2 |
| --- | --- |
| Symbols | Option B: all eligible S&P 400 members by the §1 rule. A: U1. |
| Decisions | B: only on news bars, defined as in plan v1.2 (`news_any_60m ≥ 1`, judged headlines). Both variants are called on every news bar, because every case is a news case. "With vs without news" stays the D-0018 comparison. |
| Features | Computed from SIP bars and quotes (B) or IEX (A). B4's one-hot symbol inputs (10 in plan v1.2) would be 387 one-hots, so replace them with no symbol term. |
| Freshness | SIP in-force quote with age ≤ 60 s (not 5 s), plus halt status. The sample-day rule is re-based on this. |
| Threshold `q` | 0.01, as in study 1. Optionally 0.02 if the founder wants more trades (about 31/day). |
| Window start | The first session after study 2's plan is merged **and** its M0 is written. It is never earlier than study 1's window rule (the newest model's `created`). |
| Sample and deadline | At least 300 qualifying trades and 20 sample days, as in study 1. Recommended deadline: 60 sessions from the window start. At 15.6 trades/day, 300 trades take about 19 sessions, so the 20-day minimum binds. |
| Calibration | Pre-window sessions 2026-10-16 to 2026-11-13, the same as study 1 (no outcomes used). B4 training data runs up to 2026-10-15 and covers news-bar rows only. |
| Paid-input tests | Feed ablation (§4.1) as a secondary comparison; the Haiku arm only if chosen. |

**Timeline (Option B).** Writing the plan and adapting the harness takes about 2 weeks: universe subscription, REST news polling, the freshness rule and B4 without symbols. Calibration would run in December. If shadow mode starts on **2027-01-04**, session 20 is **2027-02-01** (2027-01-01 and 2027-01-18 are closed). That overlaps the Q4 earnings season, which is when mid-cap news is densest.

## 6. Running alongside study 1

| Shared resource | Risk to study 1 | Plan for study 2 |
| --- | --- | --- |
| **Stream connections.** Basic allows **1 connection per endpoint** ([Streaming Market Data](https://docs.alpaca.markets/us/docs/streaming-market-data), checked 2026-12-03; a second gets error 406) | A second connection to `v2/iex` or the news stream would be refused, or could knock study 1's recorder off | **Study 2 never connects to study 1's endpoints.** B: market data on `v2/sip` (a different endpoint; needs Algo Trader Plus), and news by **REST polling** of `/v1beta1/news` every 5 s (12 calls/min). Whether REST news is subject to the 15-minute limit is unverified; check it in a pre-calibration probe. A: bars and quotes by REST polling of the IEX latest-bar and latest-quote endpoints (about 3–4 calls/min; real-time access on Basic is unverified, same probe). |
| 30-symbol WebSocket limit | None under the plan above: study 2 holds no IEX subscriptions | — |
| Historical API rate limit (shared by account) | Study 2's downloads could slow study 1's after-close download and delay its seals and coverage | Study 2's after-close job starts only after study 1's coverage record for the session exists. Under Basic, it is capped at 100 calls/min. Under Algo Trader Plus, the 10,000/min limit removes the contention. |
| OpenRouter budget (one key, $20/month) | A 402 makes study 1's calls fail: model-local no-decisions that shrink its sample | **Separate key** for study 2 with its own limit (a founder action in OpenRouter). Study 1's key stays at $20, so study 2 can never spend study 1's credit. |
| Data, manifests, plans | Accidental overwrite or mixing | `data/study2/…` (gitignored) with its own M0–M2, coverage records, sealed logs and `session_id` (`edge-test-v2`). A separate plan file, `docs/research/edge-test-plan-study2.md`. No change to study 1's plan, code paths or manifests. |
| Mac resources and the scheduler | Load during study 1's session | A separate launchd job. Study 2 runs at lower process priority, and study 1's latency telemetry is watched for a change after study 2 starts. |
| Upgrading to Algo Trader Plus mid-study | Does it change study 1's inputs? | Study 1 keeps reading `v2/iex` and IEX history, so its feature data is unchanged. Its execution data is already historical SIP. Only its rate limit rises. Recorded as a dated note in study 1's records (no plan change). |

## 7. Recommendation and alternatives

| | **B (recommended, paid)** | A (free) | C (free, events) |
| --- | --- | --- | --- |
| What | News-triggered across the S&P 400, on SIP data | U1 (15 liquid mid-caps), every bar, IEX features and SIP execution, as in study 1 | U2's 15 names, deciding only on earnings days (Finnhub free calendar) and news bars |
| Monthly cost | $99 data + about $7 OpenRouter | about $8 OpenRouter | about $1–2 OpenRouter |
| Detectable edge (Holm, 20 days) | about 18 bps against about 17 bps cost; about 60 bps typical moves (assumed) | about 11 bps (55% decidable) against about 18 bps cost; about 28 bps moves | Too few trades: about 245 news bars a session gives about 1.6 trades/day at `q = 0.01`, and 300 trades takes about 190 sessions. Not testable in 60 sessions. |
| Tradeoff in plain English | Costs money and about 2 weeks of harness work, but it is the only option that tests models where news actually moves prices, with clean data. The ablation shows whether the $99 mattered. | Free and closest to study 1, but half the cases are lost, the inputs are distorted, and costs are almost as large as typical moves. A "no edge" result would be expected and would say little. | Free and focused, but too small to answer anything before mid-2027. Better run as a reported subset of B (earnings-day news bars). |

**Founder decisions, with defaults:**

1. **Run study 2?** Default: **yes, Option B**, shadow from 2027-01-04 at the earliest.
2. **Buy Alpaca Algo Trader Plus ($99/month)?** Default: **yes, only if B is chosen**, starting when study 2's calibration download begins. Cancel when study 2 ends unless it shows an edge.
3. **Approve the universe rule** (S&P 400 as of revision 1385144038, eligibility filter of §1) in place of a symbol list (D-0002 analogue). Default: **approve**.
4. **A separate OpenRouter key for study 2.** Default: **yes, capped at $15/month.** Study 1's key stays at $20.
5. **Add Claude Haiku 5.5 as a fifth arm?** Default: **no**. Say yes if the edge question matters more than comparability with study 1; it adds about $7.4/month on study 2's key (raise its cap to $25).
6. **Paid news or vendor sentiment?** Default: **no**, until study 1's delivery-age telemetry shows Alpaca news arriving late.
7. **Cloud hosting for latency?** Default: **no**; it doesn't change results at one decision per minute.
8. **Freshness rule for study 2 (60 s in-force SIP quote, plus halt check).** Default: **approve** as an input to study 2's plan.

## 8. Facts checked (2026-12-03 unless noted)

1. **Alpaca Basic vs Algo Trader Plus: verified** ([About Market Data API](https://docs.alpaca.markets/us/docs/about-market-data-api)).
2. **One stream connection per endpoint on most plans: verified** ([Streaming Market Data](https://docs.alpaca.markets/us/docs/streaming-market-data)). Algo Trader Plus's connection count is not stated (unverified). Not needed under §6.
3. **Real-time REST latest bars and quotes on Basic (IEX) and REST news without delay: unverified.** Settle with a key-only capability probe (status codes and counts) before study 2's plan is finalized.
4. **S&P 400 list:** Wikipedia revision 1385144038, a tertiary source. Index membership is S&P's, and the revision is used as a fixed, reproducible rule, not as an authority.
5. **Haiku 5.5 price and created date: verified** from OpenRouter's public model list. Decisions API support: unverified.
6. **Benzinga and Massive pricing:** primary pages publish no Benzinga price. The $99 Massive add-on is from secondary sources (unverified on the primary page).
7. **Alpaca news is Benzinga's feed:** from Alpaca's 2022 announcement (plan v1.2 §11, item 3); not re-checked.
8. **Lightsail prices: verified** (AWS docs).
