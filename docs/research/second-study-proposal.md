# Second study: mid-cap, news-driven stocks (proposal)

Status: **proposal for the founder (T-0008), revision 2. Nothing here is decided.** Symbols are the founder's decision (D-0002), and so are purchases and spending (D-0010, D-0027). This is not the pre-registered plan for study 2. That plan is written after the founder chooses an option. Any of the options can also be declined or deferred.

Written 2026-12-03 and 2026-12-04 UTC by the architect agent. Every measurement uses dates on or before 2026-11-13 (pre-window). No returns or outcomes were computed, and no raw prices were inspected by the author. The code read VWAP and bid/ask values only to compute a price band, dollar volume and spreads (§2.1).

Each claim below is labelled **[measured]** (by this task's probe, on the stated dates), **[sourced]** (public documentation, with URL and check date) or **[assumed]** (a stated assumption, not checked).

## Summary

- **The free plan is not good enough for mid-caps [measured].**
  - On the selected mid-caps, an IEX 1-minute bar exists for only 51–72% of decision minutes, and an IEX quote updated in the last 5 seconds exists at only 55–71% of bar closes. Study 1's names reach 99.7% and 98.8%.
  - Median IEX spreads are 22–33 bps, against 10–11 bps for the consolidated (SIP) quote.
- **Mid-caps cost about 7 times more to trade [measured spreads; fees from sourced rates].** Spread plus fees come to about 16.6–17.8 bps per round trip, against about 2.2 bps for study 1's ten symbols.
- **Mid-caps have less Alpaca news per symbol, but the whole index has plenty [measured].**
  - The 15 most-covered liquid mid-caps average 0.83 headlines per symbol per day, against 2.24 for study 1's names.
  - Across all 387 eligible S&P 400 names there are **2,908 news bars per session**: 136 article–symbol pairs per session, measured directly on 2026-11-02 to 11-13.
- **Recommendation: Option B (paid).** It runs a news-triggered study across the S&P MidCap 400, deciding only in the 60 minutes after a headline, on real-time SIP data.
  - It needs Alpaca Algo Trader Plus at $99/month and about $10.3/month of OpenRouter calls.
  - Study 2's Alpaca use is confined to windows and budgets that cannot collide with study 1.
  - For model calls, study 2 has a hard cap of 16 in flight, a canary before overlap and a watchdog. That is detection, not prevention, and the residual risk is a founder decision (§6).
- **What the test can detect.** One paired comparison over 20 sample days can detect a mean edge of about **11–16 bps per trade** (range 7–22 bps under other assumptions; §3.2) [assumed dispersion]. Smaller edges, including any edge near the 1.2 bps it would take for the data subscription to pay for itself, are below what the study can show.
- **An edge is still unlikely.** If there is one within this project's reach, news windows in less-covered stocks are the most plausible place for it [assumption, not evidence].

## 1. Universe options

All three options start from one mechanical, outcome-free list: **the S&P MidCap 400 constituents in Wikipedia revision 1385144038 (2026-11-12T02:50:20Z)**, the last revision on or before 2026-11-13 ([List of S&P 400 companies](https://en.wikipedia.org/w/index.php?oldid=1385144038), retrieved 2026-12-03). It has 400 symbols; the SHA-256 of the extracted list is `24bda36c…6cae6`.

- This is a membership snapshot as of 2026-11-12, not point-in-time membership on older dates. That is acceptable for a forward study, not for claims about historical performance.
- Wikipedia is a fixed, reproducible rule here, not an authority on index membership.

**Eligibility filter (all options).** Using SIP daily bars from 2026-08-03 to 2026-10-30 (64 sessions), a symbol is eligible if:

- it traded on at least 80% of sessions; and
- its median daily VWAP is between $10 and $500.

387 of 400 were eligible; 13 failed the price band. Only `v` and `vw` were read from these bars. The band suggests typical position sizes; it does not guarantee a minimum share count at a future order price.

| Option | Rule (fixed in advance) | Result on the pre-window data |
| --- | --- | --- |
| **U1: liquid mid-caps** | Top 15 eligible by median daily dollar volume (`v × vw`), Aug–Oct 2026; ties by symbol | AAL, PATH, CDE, HL, SMTC, DT, MTSI, FN, DKS, BURL, CTVA, MTZ, MKSI, ENTG, NVT |
| **U2: most-covered mid-caps** | Among eligible symbols in the top half by dollar volume, top 15 by Alpaca headline count in October 2026; ties by dollar volume, then symbol | JEF, AAL, EVR, H, TOL, TRU, CG, KTOS, HLI, CART, NYT, ACI, SFM, ALK, HUBS (October counts 39 down to 15) |
| **U3: news-triggered, whole index** | Every eligible symbol (387). A case exists only on a **news bar**: a headline for that symbol arrived in the last 60 minutes (study 1's `news_any_60m ≥ 1`) | No fixed list. **2,908 news bars per session** [measured, §2.4] |

The free plan's 30-symbol WebSocket limit leaves room for 20 symbols next to study 1's ten. Fifteen keeps five in reserve. Option B uses none of them (§6).

**Residual selection risks (stated, not removed):**

- Index membership and dollar volume correlate with past moves. Index changes follow market cap, and volume rises after large moves.
- U2 ranks by October headline counts, so its news rate is measured on 2026-11-02 to 11-13, outside the ranking month.
- No rule uses returns or any outcome.

## 2. Data feasibility, measured (pre-window only)

### 2.1 Method

**Script:** `experiments/T-0008/probe.py`, run through `scripts/with-keys` at no more than 14 calls/min while study 1's calibration download was running.

- **Main run** (2026-12-04 00:03–00:17 UTC): 200 Alpaca calls, all HTTP 200. A first run stopped on a timestamp-parsing bug after 79 calls; the rerun reproduced its selections and news figures exactly. Output: `experiments/T-0008/summary.json`.
- **`index-news` run** (2026-12-04 00:37–00:40 UTC): 33 calls, all HTTP 200. Output: `experiments/T-0008/index_news.json`.

**Fields read:**

- daily bars: `t`, `v` and `vw`;
- 1-minute IEX bars: `t` only;
- quotes: `t`, `bp` and `ap`, reduced at once to spread, age and a freshness flag;
- news: `id`, `symbols` and `updated_at` (no headline text).

| Measurement | Dates (all pre-window) | Rule |
| --- | --- | --- |
| Headlines per symbol per day, news-bar share (U1, U2, study 1) | 10 sessions, 2026-11-02 to 11-13. Query ends 2026-11-14T00:00Z = 11-13 19:00 ET, so evening headlines on the last day are left out of the all-hours rate (no effect on news bars, which end at 15:49) | Arrival = `updated_at + 120 s` (plan v1.2 §2.2, historical rule). A news bar is an eligible `τ` (10:01–15:49 ET) with an arrival in `[max(τ − 60 min, 08:55), τ)` |
| Index-wide news bars (`index-news`) | Full ET days 2026-11-02 to 11-13 (05:00Z to 05:00Z), all 387 eligible symbols | Same clock. Counted per **(article, symbol) pair**, with articles de-duplicated globally across query chunks |
| IEX 1-minute bar density | 5 sessions, 2026-11-09 to 11-13 | Share of eligible bars `i = 30…378` that have an IEX bar |
| Quote freshness and spread, IEX and SIP | Same 5 sessions, 12 bar closes per day (10:01, 10:31, …, 15:31 ET) | The last valid quote (`0 < bp ≤ ap`) **in historical data** in `[τ − 5 s, τ]`. *Fresh* = one exists. Spread = `1e4 (ap − bp)/mid`. This is not live receipt, and not joint bar-and-quote availability |

### 2.2 Results [measured]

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

Side finding for study 1, not acted on: its measured news-bar share (11.6%) is below the 30% plan v1.2 assumed for cost (§8.4).

### 2.3 Is the free data good enough?

**No, not for mid-caps:**

1. **Features [measured marginals; joint share not measured].**
   - Plan v1.2 needs IEX bar `i` and a fresh IEX snapshot quote for a case to be decidable.
   - The two shares were measured on different grids: bars on all 349 eligible minutes, quotes at 12 fixed closes per day. So they do not bound the joint share. The sampled quote times could all fall in minutes without a bar.
   - The joint share was not measured. "55% decidable", used below for Option A, is a **scenario [assumed]**.
2. **Spread feature [measured].** IEX spreads on mid-caps average about 250 bps, against 17 bps on SIP, so `spread_bps` computed from IEX would mislead the models.
   - The order of the IEX ask and the SIP ask was **not measured**. Wide IEX spreads do not show whether the IEX ask (the limit price `L`) sits above or below the national ask.
   - So how often an IEX-priced limit order would fill against SIP quotes is **unknown**.
3. **Execution coverage [measured for ≤ 5 s only, pooled].** Pooled over 5 sessions and 15 symbols, SIP quotes are ≤ 5 s old at 74–87% of sampled bar closes. That is below the 95% that plan v1.2's sample-day rule requires of every symbol on every day.
   - The per-day, per-symbol distribution was not measured. So how many sessions the rule would reject is unknown: the pooled figure is consistent with anything from a few failing symbol-days to most of them.
   - It is enough to show the rule is at risk for mid-caps, and that study 2 must test its freshness rule in calibration before adopting one.
   - **Candidate:** an in-force SIP quote with age ≤ 60 s, plus a halt check that fails closed when status is unknown.
   - **Not validated.** Ages beyond 5 s were not measured, and an old quote can be a poor fill assumption. Before study 2's plan is written, its calibration step would compare 5, 15, 30 and 60 s on pre-window data at news bars, and the plan would specify execution-quote freshness separately.

**Spending decision, stated plainly:** a study on mid-cap stocks that is worth its cost needs **Alpaca Algo Trader Plus at $99/month** for real-time SIP bars and quotes. On the free plan, study 2 is possible (Option A) but degraded.

### 2.4 Index-wide news volume [measured]

From `index_news.json`, all 387 eligible names, 10 sessions, one basis: **(article, symbol) pairs**.

| Quantity | Value |
| --- | --- |
| Unique articles naming at least one eligible symbol | 1,377 |
| Article–symbol pairs per session (all hours) | 136.1 |
| Pairs arriving 08:55–16:00 ET per session (the headlines judged) | 66.7 |
| Eligible symbols per article (mean) | 1.000. No article named two or more eligible symbols, so pairs equal articles here |
| **News bars per session, total** | **2,908.4** (= 43.6 per in-hours pair; overlapping headlines for one symbol share bars) |
| News bars per symbol per session: median / p90 / max; symbols with none | 6.0 / 18.0 / 45.4; 106 of 387 |

This replaces revision 1's estimate of 2,350, which mixed article counts with per-symbol rates.

**Assumptions in using it as a forecast [assumed]:**

1. Live news bars need a **judged** headline (plan v1.2 §2.2). Failed or late judgments make fewer news bars than the historical rule.
2. Nov 2–13 is the tail of the Q3 earnings season. Early-January volume may be lower.

The forecasts below use 2,908 as the central case and **half of it (1,454) as the low case**.

## 3. Costs and economics

### 3.1 Cost per trade

| Part | Value | Basis |
| --- | --- | --- |
| Spread (buy at ask, sell at bid ≈ one full spread) | mean 16.3 (U2) – 17.6 (U1) bps; 2.0 bps for study 1's names | [measured] SIP, §2.2. Spreads near news were not measured and are probably wider [assumed] |
| SEC fee | 0.206 bps of proceeds | [sourced] plan v1.2 §4.3 |
| FINRA TAF | `40 × 0.000195 / 2000 × 1e4 = 0.039` bps (40 shares at $50) | [sourced] rate, [assumed] share price |
| CAT | `80 × 0.000003 / 2000 × 1e4 = 0.0012` bps (both sides) | [sourced] fee schedule rate recorded in `work/HANDOFF.md` |
| **Fees total** | **≈ 0.25 bps** (plus daily round-up to the cent, at most `$0.01 / (19.3 × $2,000)` ≈ 0.003 bps) | Corrects revision 1's 0.6 bps (a TAF factor-of-ten error) |
| OpenRouter, per deployed strategy | `2,908 × 600 × $0.03/M = $0.052` per session ÷ 19.3 trades = **0.014 bps per trade** | [sourced] prices; average panel input price; [assumed] 600 tokens |
| **Total, Option B** | **≈ 16.6 bps** (16.3 + 0.25 + 0.01) | |
| Total, Option A (U1) | ≈ 17.8 bps | |
| Study 1, for reference | ≈ 2.2 bps | |

### 3.2 What size of edge the sample can detect

**Assumptions [assumed]:**

- per-trade P&L standard deviation of $12 (60 bps), with $8 and $16 (40 and 80 bps) as the range;
- trades are independent;
- the model strategy and its baseline are uncorrelated with equal variance;
- days are independent and identically distributed;
- 20 sample days;
- one paired comparison, with z values 1.645 (one-sided 0.05) and 2.955 (Holm's smallest cutoff), at 80% power (0.842).

**Formula:** trades/day = news bars × `q × 0.70 × 0.95`, with `q = 0.01`; `σ_Δ = sd × √trades × √2`; `SE = σ_Δ / √20`; MDE per trade = `(z + 0.842) × SE / trades / $2,000`.

| Design | Trades/day | Days to 300 trades | MDE, bps per trade (one-sided / Holm), sd 40 · 60 · 80 bps |
| --- | --- | --- | --- |
| B, central (2,908 news bars) | `2,908 × 0.00665 = 19.3` | 16 (the 20-day minimum binds) | 7.2/10.9 · **10.7/16.4** · 14.3/21.8 |
| B, low case (1,454) | 9.7 | 32 | 10.1/15.4 · 15.2/23.2 · 20.2/30.9 |
| B, central, 40 sample days | 19.3 | — | at sd 60: 7.6/11.6 |
| A: U1 every bar, all cases decidable (sd 40) | `5,235 × 0.00665 = 34.8` | 9 | 5.3/8.1 |
| A: 55% decidable scenario (sd 40) | 19.1 | 16 | 7.2/11.0 |

**What this shows and does not show:**

- **It can detect** a mean edge per trade against **one** baseline of roughly 11 bps (one-sided) to 16 bps (Holm), central case, if the assumptions hold.
- **It cannot detect** smaller edges, and it cannot claim this power for passing all four baselines at once. Joint power is lower, and correlation between days or trades raises every figure.
- **It is not a pass threshold.** Revision 1 said a model "must earn" spread + MDE gross. That holds only if the baseline's net P&L is zero. B1 (exposure-matched buy-and-hold) has signed P&L of its own, and B2 pays similar spreads. The sum 16.6 + 10.7…16.4 ≈ **27–33 bps gross per trade** is an illustration of the scale needed to make money net and be detected. It is not a required value.
- **The 60 bps is an assumed dispersion, not a typical move.** A zero-mean normal with SD 60 bps has a mean absolute move of `60 × √(2/π) ≈ 48 bps`. Revision 1's "half a typical move" comparison is withdrawn, because the move size was assumed, not measured.

### 3.3 OpenRouter cost

**Basis:** four-model input price `$0.120` per million tokens (plan §8.4) [sourced]; 600 tokens per price call and 300 per headline [assumed]. One case-variant across four models costs **$0.000072**.

| Per session | Option B | Option A |
| --- | --- | --- |
| Price calls, no-news and with-news on every news bar | `2,908 × 2 × $0.000072` = $0.419 | `(5,235 + 136) × $0.000072` = $0.387 |
| Headline judgments (in-hours pairs) | `66.7 × 300 × $0.12/M` = $0.0024 | ≈ $0.0001 |
| Feed ablation (§4.1): extra no-news call on 1 in 3 news bars | `969 × $0.000072` = $0.070 | — |
| **Total per session** | **$0.491** | **$0.387** |
| Per month (21 sessions) | **$10.31** | $8.12 |
| Per qualifying trade, all 8 strategies together | `$0.491 / (8 × 19.3)` = $0.0032 (0.016 bps) | |

**One-time costs (Option B):**

- calibration price calls (1 in 3 news bars, 21 sessions, both variants): $2.93;
- calibration headlines: $0.05;
- B4-news training headlines (252 sessions × 66.7 pairs): $0.61;
- **total ≈ $3.6.**

**Combined with study 1:**

| Month | Study 1 (plan §8.4) | Study 2 (B) | Total |
| --- | --- | --- | --- |
| December | $11.43 | $3.6 one-time | **$15.0** |
| January | $8.22 | 19 sessions × $0.491 = $9.33 | **$17.55** |
| January, with the Haiku 5.5 arm (§4.3) | $8.22 | $9.33 + `19 × $0.512` = $9.73 | **$27.28** |
| December, with the Haiku 5.5 arm | $11.43 | $3.6 + $3.87 one-time (below) | **$18.9** |

**Fifth-arm costs (Haiku 5.5: $0.10/M input, $0.50/M output; 600 input + 30 output tokens per price call = $0.000075; 300 + 30 per headline = $0.000045):**

- **Per session, $0.512**, made up of:
  - price calls, both variants: `2,908 × 2 × $0.000075` = $0.436;
  - **feed-ablation calls** (the fifth arm is in the ablation too): `969 × $0.000075` = $0.073;
  - headlines: `66.7 × $0.000045` = $0.003.
- **One-time, $3.87:**
  - calibration price calls: `21 × 2,908 / 3 × 2 × $0.000075` = $3.05;
  - calibration headlines: `21 × 66.7 × $0.000045` = $0.06;
  - B4-news training headlines: `252 × 66.7 × $0.000045` = $0.76.
- **Study 2's key with the fifth arm:**
  - December: `$3.6 + $3.87` = $7.5;
  - January: `$9.33 + $9.73` = **$19.06**, under a $25 cap (76%).

These are estimates. Study 1's gate (re-projection after the first 1,000 calls) applies to study 2 as well. Revision 1 left out headline and ablation calls and used 21 sessions for the Haiku arm in a 19-session January.

### 3.4 Break-even for the paid data [sourced price; arithmetic]

- **Algo Trader Plus** costs `$99 / 21 = $4.71` per session. Spread over one deployed strategy's 19.3 trades of $2,000, that is **1.22 bps per trade**.
- **With model calls:** adding that strategy's model calls (0.014 bps) gives **≈ 1.24 bps per trade**. That is the extra net return per trade the data would have to produce to pay for itself if one strategy were run live at this size.
- **The study cannot measure an effect that small.** The feed ablation has about 6.4 trades/day (1 in 3 cases). At sd 60 bps over 20 days it detects only differences of **≥ 18.6 bps** (one-sided) or **28.4 bps** (Holm).
  - It can show that SIP inputs matter a lot.
  - It cannot show that the subscription "paid for itself" at 1.2 bps.
  - The honest case for the $99 is measurement quality, not a provable return.

## 4. Paid options

Every price is monthly, checked on the date shown. Fetched pages are third-party data.

### 4.1 Market data: Alpaca Algo Trader Plus, $99/month. **Recommended (with Option B).**

- **Source [sourced]:** [About Market Data API](https://docs.alpaca.markets/us/docs/about-market-data-api), 2026-12-03.
  - Basic: free; IEX real-time; 30 WebSocket symbols; "latest 15 minutes" historical limit; 200 calls/min.
  - Algo Trader Plus: $99; all US exchanges; unlimited symbols; no historical limitation; 10,000 calls/min.
- **What it changes:**
  - real-time SIP bars and quotes, replacing IEX inputs with the measured gaps of §2.2;
  - SIP bar presence and live receipt latency were **not measured** [assumed: close to SIP quote coverage];
  - unlimited symbols, which makes U3 possible;
  - 50 times the REST limit.
- **Why it might matter:** it does not create an edge. It removes a measurement failure. Without it, "no edge" could reflect bad inputs.
- **How the study would show it:** a feed ablation on the same cases.
  - On a fixed 1-in-3 subsample of news-bar cases, each model's no-news call is repeated with IEX-computed features. IEX-feature and SIP-feature strategies then face the same baselines and SIP execution.
  - Limits: §3.4. It can detect only large differences (≥ 18.6 bps per trade), far above the 1.2 bps break-even.

### 4.2 Faster or richer news

**Current Alpaca source [sourced]:** the [Alpaca news reference](https://docs.alpaca.markets/us/reference/news-3) (checked 2026-12-04) shows articles with `source` values `benzinga` and `fiscal.ai`.

- How much of Alpaca's feed overlaps with Benzinga's direct feed, and whether a direct feed arrives earlier, are **unverified**.
- This task did not read the `source` field.

| Option | Monthly cost (source, checked) | What it changes | Can it help at one decision per minute? |
| --- | --- | --- | --- |
| Benzinga newsfeed, direct | Not published; licensing by email ([Benzinga API docs](https://docs.benzinga.com/introduction/introduction), 2026-12-03) | TCP/WebSocket push; importance, channel and topic tags | **Unknown.** Overlap with Alpaca's feed and the delivery gain are unverified. Timing matters even at one decision per minute: a headline delivered at `τ − 1 s` instead of `τ + 1 s` moves the first eligible snapshot one full bar earlier. |
| Benzinga News through Massive (Polygon) | $99, individual use. Secondary sources only ([Finks](https://finks.ai/api/compare/benzinga), [Gloom](https://gloom.sh/alternatives/benzinga-api)); not confirmed on [massive.com/pricing](https://massive.com/pricing) | Benzinga full text and tags | Unknown, same reasons |
| Finnhub news sentiment | Premium; plans from $49.99 per secondary source ([Edgrapi](https://edgrapi.com/blog/finnhub-api)); [Finnhub pricing](https://finnhub.io/pricing) shows Free and All-in-One $3,500 | Weekly per-company buzz and sentiment [sourced: [docs](https://finnhub.io/docs/api/news-sentiment)] | **No.** A weekly aggregate cannot inform a 5-minute trade. |
| Finnhub earnings calendar (free tier) | $0 ([docs](https://finnhub.io/docs/api/earnings-calendar), 1 month of history, `bmo`/`amc` timing) | Mechanical earnings-day flags | Possibly, as a free event filter (Option C, or a reported subset of B) |
| Enterprise event feeds (for example RavenPack) | Contract pricing | Entity-level event tags | Not assessed |

**Recommendation: do not buy a news product yet.** That is a recommendation, not a finding that it can't help.

**How to find out cheaply:**

1. Count Alpaca's `source` values on pre-window news.
2. Use study 1's delivery-age telemetry (receipt − `created_at`, plan §10, item 5).
3. If headlines arrive late, run a trial or monthly feed **in parallel**: judge each headline from both sources and compare strategies on identical cases, as in §4.1.

### 4.3 Faster or better decision models

Study 2 may pin its own panel. Each model keeps a pinned endpoint and no fallback, so this is a proposed panel change, not a fallback (D-0004, D-0021).

- **Candidate:** `anthropic/claude-haiku-5.5`. Input $0.10/M, output $0.50/M, created 2026-10-07, before `liquid/d1.2`, so the window start is unaffected [sourced: [OpenRouter models API](https://openrouter.ai/api/v1/models), 2026-12-03].
- **Cost:** +$0.512/session, including its feed-ablation calls; +$9.73 in a 19-session January; +$3.87 one-time (§3.3).
- **Why it might help [assumed]:** headline judgment may benefit from a stronger language model.
- **Unverified:** whether the Decisions API serves this model, and its latency against the 1,000 ms timeout. The endpoint-pin step would settle both.
- **How the study would show it:** a fifth arm with the same cases and baselines; the Holm family grows to 40 and the smallest cutoff becomes 0.00125.
- **Recommendation:** only with a higher study-2 cap (decision 5).

### 4.4 Hosting

- **Price [sourced]:** AWS Lightsail in us-east-1 costs $5–12/month ([Lightsail bundles](https://docs.aws.amazon.com/lightsail/latest/userguide/amazon-lightsail-bundles.html), 2026-12-03).
- **Latency [assumed, not measured]:** the extra delay of the founder's home connection over a US-East server is assumed to be tens of milliseconds. The model call (up to 1,000 ms) is assumed to dominate the 1.5 s submission budget.
- **Why it could still matter:** a few hundred milliseconds can move a response past `σ` or a headline past `τ`.
- **How to measure first:** study 1 already logs dispatch-to-receipt latency and late answers. If late answers or post-`τ` headline receipts are a material share, revisit hosting.
- **Recommendation:** not now. It is the existing open question on always-on hosting (`OPEN.md`).

## 5. Design: what carries over and what changes

**Carries over unchanged from plan v1.2:**

- the event procedure (§4.1), with quote fills, submission at `τ + 1.5 s`, and SIP execution and costs;
- the four baselines;
- daily paired statistics, the bootstrap, and Holm over the family;
- D-0006 risk limits ($2,000 positions, at most 5 open, at most 10% of E, a −$1,000 halt);
- identity freezes, sealed logs, the publication gate and "no P&L before the run".

**Must change (each becomes a decision in study 2's own plan):**

| Item | Proposed for study 2 |
| --- | --- |
| Symbols | B: all eligible S&P 400 members by the §1 rule. A: U1. |
| Decisions | B: only on news bars (`news_any_60m ≥ 1`, judged headlines). Both variants are called on every news bar. "With vs without news" stays the D-0018 comparison. |
| Features | From SIP bars and quotes (B) or IEX (A). B4 drops its symbol one-hots (387 would be needed). |
| Freshness | Candidate: in-force SIP quote ≤ 60 s plus a fail-closed halt check. Chosen in calibration from 5/15/30/60 s, with execution-quote freshness specified separately (§2.3). |
| Decision clock | Study 2's snapshot is at `κ₂ = τ + 1.7 s`. Price calls are dispatched in `[τ + 1.7 s, τ + 11.7 s]` under a 16-call cap. Each bar admits cases up to a fixed call budget of 160: at least 13 cases with four models, or 10 with a fifth (§6.2). Each case is submitted 1,000 ms after its last call is sent, at most `τ + 12.7 s` (§6.2). This keeps study 2's calls out of study 1's dispatch window; it does not guarantee upstream separation. Orders go in about 1–11 s later than in study 1. |
| Threshold `q` | 0.01, as in study 1. |
| Window start | The first session after study 2's plan is merged and its M0 is written. Never earlier than the newest model's `created`. |
| Sample and deadline | At least 300 qualifying trades and 20 sample days. Deadline: 60 sessions from the window start. Central case: 300 trades in about 16 sessions, so the 20-day minimum binds. Low case: about 32 sessions. |
| Calibration | Pre-window sessions 2026-10-16 to 2026-11-13 (no outcomes). B4 training data up to 2026-10-15, news-bar rows only. |
| Paid-input tests | Feed ablation (§4.1) as a secondary comparison; the Haiku arm only if chosen. |

**Timeline (Option B).** Writing the plan and adapting the harness takes about 2 weeks. If shadow mode starts on **2027-01-04**, session 20 is **2027-02-01** (2027-01-01 and 2027-01-18 are closed). Low case: session 32 is about 2027-02-18.


## 6. Running alongside study 1: study 1 has priority

**Principle:** these are **requirements for study 2's pre-registered plan**; this document only proposes them.

- **Alpaca:** contention is **prevented** by fixed windows and hard budgets.
- **OpenRouter:** contention is **not** fully preventable from our side. A client timeout does not guarantee that upstream capacity is released, and study 1's headline calls run all session. For model calls, study 2 gets a hard concurrency cap, a pre-overlap canary and a watchdog: that is **detection and limitation, not prevention**. The residual risk is a founder tradeoff (§6.5).

- A session study 2 skips or abandons is excluded from study 2's sample and still counts toward its deadline.
- Study 2 never writes to study 1's data, manifests or processes.

### 6.1 What study 1 uses, and when [read from code and plan v1.2]

| Resource | Study 1's use | Source |
| --- | --- | --- |
| Alpaca REST | Only from `AlpacaData`, which spaces calls at least 0.35 s apart: **at most `60 / 0.35` = 171.4 calls/min per process**. The live run calls REST only at startup (calendar and history, scheduled at 08:25 ET), then uses streams. The after-close job starts at 16:25 ET. One-off jobs (calibration, replay, backfills) use the same client. | `src/tradebot/alpaca_data.py:23,171–175`; `src/tradebot/shadow.py:520–533`; `scripts/shadow-schedule` |
| Alpaca streams | `v2/iex` (10 symbols) and the news stream, 08:55 to the close | plan v1.2 §2.1 |
| OpenRouter, price calls | At each bar: dispatched in `[κ, κ + 100 ms] = [τ + 0.5 s, τ + 0.6 s]`, 1,000 ms timeout, so **all closed by `τ + 1.6 s`**. At most 80 calls in flight | plan v1.2 §1.6, §8.4 |
| OpenRouter, headline calls | One worker per model, one request at a time: **at most 4 in flight**, at any time of the session | plan v1.2 §2.1 |
| Mac CPU | Per-bar work from bar receipt at `τ` to the last eligible receipt at `σ = τ + 1.5 s` (plus completion entries); stream ingest throughout | plan v1.2 §4.1 |

### 6.2 Fixed windows and hard budgets for study 2

| Resource | Study 2's rule (fixed in its plan) | Worst-case arithmetic |
| --- | --- | --- |
| **OpenRouter, all model calls (price, ablation, headline)** | **Hard cap: at most 16 study 2 calls in flight at any instant**, through one shared semaphore across all models and kinds. Price and ablation calls are **dispatched only in `[τ + 1.7 s, τ + 11.7 s]`**, after study 1's dispatch deadline (`τ + 0.6 s`) and its 1,000 ms timeout. Study 2's snapshot is taken at `τ + 1.7 s`. Each case's submission is 1,000 ms after its last call is sent, at most `τ + 12.7 s`. **Per-bar call budget: 160 call-slots** (16 slots × 10 s ÷ 1 s worst case per call).

**Calls per case** (`m` = models): `m` × 2 news variants (no-news and with-news; every case is a news bar), plus `m` feed-ablation calls if the case is in the fixed 1-in-3 ablation subset.

| Configuration | Calls per non-ablation case | Calls per ablation case | Guaranteed cases per bar (all ablation) | Cases per bar (no ablation) | Expected at the 1-in-3 mix |
| --- | --- | --- | --- | --- | --- |
| 4 models | 8 | 12 | `floor(160/12)` = 13 | `160/8` = 20 | `160/9.33` ≈ 17 |
| 5 models | 10 | 15 | `floor(160/15)` = 10 | `160/10` = 16 | `160/11.67` ≈ 13.7 |

**Admission and drop rule (fixed, outcome-free):** at each bar, order the news-bar cases by SHA-256 of `"YYYY-MM-DD:SYMBOL"`, ascending (a fixed per-day order that rotates across days). Admit cases in that order while the bar's total calls stay ≤ 160. Every remaining case is **dropped**: it is out of support for every strategy, baselines included, so comparisons stay on identical cases. The ordering uses only the date and the symbol. Headline calls are dispatched only in `[τ + 12.8 s, τ + 58.4 s]`. | Study 2 adds **at most 16** in-flight calls at any instant, against study 1's peak of 84 (80 price plus 4 headline). Its price calls never start before `τ + 1.7 s`, after study 1's own calls have timed out. **That does not prove separation:** upstream requests may outlive client timeouts, and study 1's headline calls overlap study 2's whole window. The measured average is 8.3 news-bar cases per bar (`2,908 / 349`); the per-bar maximum was not measured, so calibration measures how often the cap binds and the share of cases it drops, for each configuration, and the plan re-sizes the trade forecast from it. |
| **OpenRouter capacity and rate limits** | Per account and per key, for the Decisions API and the pinned endpoints: **unverified**. [OpenRouter limits](https://openrouter.ai/docs/api/reference/limits) (checked by the reviewer 2026-12-04) describes credit limits, rate limits and capacity that extra keys do not increase; the values that apply to this account and these models are not published there. | Unknown, so the canary (§6.3) and the watchdog (§6.4) are required. |
| **OpenRouter credit** | Separate key and cap ($15, or $25 with the fifth arm). Before each session: account balance ≥ study 1's projected spend for the rest of the month + study 2's session estimate + $5, or skip the session. | Study 2's monthly draw is capped by its key, and the pre-session check reserves study 1's projected spend before study 2 spends anything that day. |
| **Alpaca REST, during study 1's sessions (08:25 ET to the after-close job)** | **Option A (Basic): zero study 2 REST calls.** **Option B (Algo Trader Plus):** no call dispatched in `[τ − 0.6 s, τ + 1.6 s]` of any bar, a 500 ms client timeout and a hard budget of **60 calls/min** (news polling every 5 s = 12/min, plus pagination; never retried faster than every 5 s). | Option A: 0 calls, so no contention. Option B: `171.4 + 60 = 231.4` ≤ 10,000, even if a study 1 one-off job runs. |
| **Option A's in-session data on Basic** | Streams only. But Basic allows one connection per endpoint [sourced], and study 1 holds both `v2/iex` and the news stream. | **Option A cannot run during study 1's sessions on Basic.** It cannot open its own IEX or news stream, real-time SIP is not on Basic, and REST is excluded above. Sharing study 1's connections would change study 1's live code. So **Option A can only run after study 1 ends**, or on a paid plan. |
| **Alpaca REST, bulk jobs** | **Fixed window: 19:00–07:30 ET only**, after study 1's after-close job for the session has written its coverage record. Study 2's daily startup history fetch runs 07:30–08:15 ET and must finish by 08:15, before study 1's 08:25 startup, or study 2 skips the session. **Hard budget: 5,000 calls/min with Algo Trader Plus; 25 calls/min on Basic (Option A).** | Algo Trader Plus: even with **three** study 1 processes at once, `3 × 171.4 + 5,000 = 5,514` ≤ 10,000. Basic: with one study 1 process, `171.4 + 25 = 196.4` ≤ 200. On Basic, two study 1 processes would already exceed 200 on their own (342.8), so Option A also relies on study 1 running one REST process at a time. That is an assumption about study 1's scheduling, which study 2 cannot enforce. |
| **Alpaca streams** | Option B connects only to `v2/sip`, subscribing bars for the 387 symbols and quotes only for symbols in a news window (average `2,908 / 349` ≈ 8.3, hard cap 30). **No subscription change in `[τ − 0.6 s, τ + 1.6 s]`.** Never connects to `v2/iex` or the news stream. | Study 1's connections are untouched. Whether Algo Trader Plus allows the extra `v2/sip` connection is unverified, so it is settled by the non-scoring check below before any overlap. |
| **Mac CPU, disk and network** | Per-bar work is in study 2's own window (from `τ + 1.7 s`). The live process runs under `nice -n 10`. Bulk jobs run only in the 19:00–07:30 window under `nice -n 19` and `taskpolicy -b`. During study 1's window, study 2's only activity is stream ingest: about 387 bars/min plus quotes for about 8 symbols, similar to study 1's own 10 symbols. | Ingest cost is bounded by the non-scoring load test below, not assumed. |

### 6.3 Non-scoring checks before any overlap (all outside study 1's sessions)

1. **Connections (on a weekend or holiday, when study 1 is not running).** Test clients open `v2/iex`, the news stream and `v2/sip` at the same time with the paper keys: authorize, subscribe, hold for 10 minutes. Pass means no 406 and no disconnect on any of them. If it fails, Option B cannot overlap study 1, and study 2 waits.
2. **Load (offline, outside session hours).** Replay a pre-window session's SIP bars and quotes for the planned subscription set at **3 times** the measured peak message rate through study 2's recorder. Alongside it, run study 1's `smoke` mode on fakes. Pass means study 2's ingest uses under 10% of one core, and study 1's per-bar work finishes by `σ` in every bar of the replayed session.
3. **Budgets.** Study 2's limiter, windows and 16-call semaphore are unit-tested with a fake clock: no call inside a blackout window, no minute above its budget and never more than 16 in flight.
4. **Model-call canary (required before any overlap with a real study 1 session).**
   - Run study 2 for one full non-evaluation day while study 1 is **not recording**: either a weekend replay of recorded stream data through both live code paths, or study 1's `--smoke` mode running at the same time.
   - In alternating 30-minute blocks with study 2 on and off, measure study 1's **combined lost-decision rate**: (timeouts + `unsent_late` + any other model-local no-decision of a price call, such as failures and 402/429 responses) ÷ scheduled price calls (dispatched plus unsent).
   - **Pass:** the combined rate with study 2 on is within **0.5 percentage points** of the combined rate with study 2 off, and no block has a 429 or 402.
   - **Fail:** no overlap. Study 2 waits until study 1 ends, or the founder decides.
   - The pre-overlap **baseline** for the watchdog is study 1's rates over its last 5 shadow sessions before study 2's first overlapping session.

### 6.4 Second line (reactive; only if the prevention fails)

- On any Alpaca 429: study 2 stops REST calls for 5 minutes; after the third 429 in a day, it stops for the day.
- **Model-call watchdog (detection, not prevention).** During the session, study 2 reads study 1's counts-only call log after every bar.
  - **Trigger:** study 1's cumulative **combined lost-decision rate**: (timeouts + `unsent_late` + any other model-local no-decision of a price call, such as failures and 402/429 responses) ÷ scheduled price calls (dispatched plus unsent), for that session, exceeds the **same combined rate's** pre-overlap baseline (§6.3) by **more than 0.5 percentage points** after at least 500 scheduled calls, or study 1 sees any 402 or 429. A single combined rate is used because the causes add up: two separate 0.5-point limits would allow up to 1 point.
  - **Action:** study 2 stops all model calls at once, for the rest of the session and for every later session, until the cause is found and the founder clears a restart.
- If study 1 logs a 406, a slow-client warning or a reconnect while study 2 is connected, study 2 disconnects at once and stays down until the founder reviews.
- If any study 1 counts-only telemetry (outage cases, late snapshots, commit-stamp margin) is worse than its maximum over its 5 preceding sessions, study 2 does not start the next session until the founder reviews.

### 6.5 Residual risk (a founder tradeoff)

- Overlapping the two studies may cost study 1 some model calls, as timeouts or late sends, through upstream capacity we cannot see.
- The canary reduces the chance of this before overlap starts. The watchdog stops study 2 at the **first breach** of its threshold and keeps it stopped.
- **Harm below the threshold is not bounded in time.** Up to 0.5 percentage points more lost decisions, all causes combined, can recur in **every** overlapping session without tripping the watchdog.
  - Study 1 makes about `3,490 × 4 × 1.116` ≈ **15,600** price calls per full session (at the measured 11.6% news-bar share), or about 18,100 at plan v1.2's 30% assumption.
  - So 0.5 points is **about 78–91 excess lost study 1 decisions above baseline, at full-session volume, when the watchdog does not trip**. These are model-local no-decisions out of 3,490 cases per model.
  - Because the trigger uses one combined rate, this figure covers all those causes together (timeouts, late sends, failures, and rate-limit or credit responses).
  - **It is not an absolute cap.** It is measured relative to study 1's pre-overlap baseline. It scales with the session's call volume, and it applies only once at least 500 calls have been scheduled.
  - At `q = 0.01`, that is roughly 0.2 lost trades per model per session. The lost calls may cluster in busy minutes rather than fall at random.
- **Other harm the watchdog misses:**
  - days with fewer than 500 dispatched calls before the check;
  - **degraded study 1 headline judgments**, which the price-call rates do not count and which can reduce its news features.
- **The only risk-free alternative is to start study 2 after study 1's `S*`.**
- Study 1's losses would be model-local no-decisions (plan v1.2 §1.7), not excluded days. They still reduce its trades on that day.
- The alternative with no risk is to run study 2 only after study 1's sample is fixed (`S*`).

### 6.6 Unchanged isolation

- Study 2's data lives in `data/study2/…` (gitignored), with its own M0–M2, sealed logs and `session_id` `edge-test-v2`, and its own plan file. Nothing in study 1's plan, code or manifests changes.
- Study 1 holds the IEX WebSocket subscriptions; study 2 holds none, so the 30-symbol limit is not shared.
- Upgrading to Algo Trader Plus changes only study 1's rate limit (upward). Its features stay on `v2/iex`, and its execution data is already historical SIP.

## 7. Recommendation and alternatives

| | **B (recommended, paid)** | A (free) | C (free, events) |
| --- | --- | --- | --- |
| What | News bars across the S&P 400 on SIP data | U1 (15 liquid mid-caps), every bar, IEX features, SIP execution | U2's 15 names, **only bars that are both news bars and on an earnings day** (Finnhub free calendar) |
| Monthly cost | $99 data + $10.3 OpenRouter | $8.1 OpenRouter | under $1 OpenRouter |
| Cost per trade [measured spread + fees] | ≈ 16.6 bps | ≈ 17.8 bps | ≈ 16.6 bps |
| Detectable edge, one comparison, 20 days [assumed sd] | 10.7/16.4 bps (sd 60); 15.2/23.2 in the low case | 7.2/11.0 bps (sd 40, 55% decidable scenario) | Not testable in a 60-session study: its cases are a subset of U2's 245 news bars a session, so at most `245 × 0.00665 = 1.63` trades/day, which needs at least 185 sessions to reach 300 trades. The earnings intersection itself was not measured. |
| Tradeoff in plain English | Costs money and about 2 weeks of harness work, but tests models where news happens, on clean inputs. Study 1 is protected by fixed Alpaca windows and, for model calls, by a cap, a canary and a watchdog (some risk remains). It cannot prove the $99 paid for itself. | Free, but **cannot run alongside study 1 on Basic** (§6.2), so it runs only after study 1 ends. About half the cases are lost and the inputs are distorted, so a "no edge" result says little. | Free and focused, but too small. Better reported as a subset of B. |

Declining or deferring study 2 is also an option. Study 1 is unaffected either way.

**Founder decisions, with defaults:**

1. **Run study 2?** Default: **yes, Option B**, shadow from 2027-01-04 at the earliest. Alternatives: A, or not now.
2. **Buy Alpaca Algo Trader Plus ($99/month)?** Default: **yes, only with B**, from study 2's calibration download. Cancel when study 2 ends unless it shows an edge.
3. **Approve the universe rule** (S&P 400 as of revision 1385144038, plus the §1 eligibility filter) in place of a symbol list. Default: **approve**.
4. **OpenRouter:** a separate key for study 2, capped at **$15/month** (December ≈ $3.6, January ≈ $9.3), with study 1's key unchanged at $20. This approves combined spend of up to **$35/month**, against about $15–18 expected. Default: **yes**.
5. **Fifth model (Claude Haiku 5.5)?** Default: **no**. If yes, raise study 2's cap to $25: it would spend about $19.06 in January and $7.5 in December. Combined spend would be up to $45/month, against $27.28 expected in January.
6. **Paid news or sentiment?** Default: **no, not yet**. First run the free checks in §4.2 (source mix, delivery age).
7. **Cloud hosting for latency?** Default: **no, not yet**. First check study 1's latency telemetry (§4.4).
8. **Freshness rule:** default **approve** choosing it in calibration from 5/15/30/60 s, with 60 s plus a halt check as the starting candidate (§2.3).
9. **Study-1-priority requirements for study 2's plan (§6):** fixed Alpaca windows and budgets, zero in-session REST on Basic, a 16-call model cap, the canary and the watchdog. Default: **approve**, as a condition of starting study 2.
10. **Accept the residual model-call risk (§6.5)?** Overlap may cost study 1 **about 78–91 excess lost decisions above baseline, at full-session volume, when the watchdog does not trip**, from timeouts, late sends, failures and rate-limit or credit responses combined, in **every** overlapping session. That is 0.5 points of about 15,600–18,100 scheduled price calls. It is not an absolute cap. That is roughly 0.2 lost trades per model per session. Its headline judgments can also degrade without detection. Larger harm stops study 2 at the first breach. Default: **accept, but only after the canary passes**. The risk-free alternative is to start study 2 after study 1's `S*`.

## 8. Facts checked

1. **Alpaca Basic vs Algo Trader Plus: verified** ([About Market Data API](https://docs.alpaca.markets/us/docs/about-market-data-api), 2026-12-03).
2. **One stream connection per endpoint on most plans: verified** ([Streaming Market Data](https://docs.alpaca.markets/us/docs/streaming-market-data), 2026-12-03). Algo Trader Plus connection counts: unverified; settled by the §6 isolation check.
3. **Real-time REST latest bars and quotes on Basic, and REST news delay: unverified.** Settle both with a key-only capability probe (status codes and counts) before study 2's plan.
4. **Alpaca news sources: verified** that the reference shows `benzinga` and `fiscal.ai` ([news reference](https://docs.alpaca.markets/us/reference/news-3), 2026-12-04). The source mix in actual pre-window news: not measured.
5. **OpenRouter account-wide credit and capacity: sourced** from [OpenRouter limits](https://openrouter.ai/docs/api/reference/limits) (checked by the reviewer 2026-12-04; not re-fetched by the author). The balance endpoint the §6 credit gate will use is to be confirmed when it is built.
6. **S&P 400 list:** Wikipedia revision 1385144038, used as a fixed rule.
7. **Haiku 5.5 price and created date: verified** from OpenRouter's public model list (2026-12-03). Decisions API support: unverified.
8. **Benzinga and Massive pricing:** no published Benzinga price. The $99 Massive add-on is from secondary sources only.
9. **Lightsail prices: verified** (AWS docs, 2026-12-03).
10. **Fees:** SEC and TAF rates from plan v1.2 §4.3. The CAT rate ($0.000003 per share, both sides) is from the founder's 2026-12-03 check recorded in `work/HANDOFF.md`.

## Revision history

- **Revision 1 (2026-12-04):** first proposal (PR #16).
- **Revision 6 (2026-12-04), after review round 5:** the canary and the watchdog use one combined lost-decision rate (all model-local no-decisions ÷ scheduled price calls), so 78–91 is the excess above baseline, at full-session volume, when the watchdog does not trip.
- **Revision 7 (2026-12-04), reviewer note:** 78–91 is described as an excess above baseline, not an absolute cap.
- **Revision 5 (2026-12-04), after review round 4:**
  - the single-session bound on harm is removed; harm below the watchdog threshold (up to about 78–91 decisions per session) can recur every session;
  - the per-bar case cap is recomputed from calls per case for 4 and 5 models (13 and 10 guaranteed), with a call-budget admission rule and a fixed date-and-symbol hash drop order.
- **Revision 4 (2026-12-04), after review round 3:**
  - Option A makes zero in-session REST calls, and therefore cannot run alongside study 1 on Basic;
  - model-call separation is no longer claimed: replaced by a 16-call cap, OpenRouter limits marked unverified, a canary and a watchdog;
  - the residual risk is added as founder decision 10;
  - §6 is stated as requirements for study 2's plan.
- **Revision 3 (2026-12-04), after review round 2:**
  - §6 rewritten as fixed time windows and hard budgets that prevent contention, with worst-case arithmetic;
  - the fifth arm's feed-ablation and one-time costs added (January combined $27.28);
  - the coverage and Option C claims restricted to what the numbers show.
- **Revision 2 (2026-12-04), after review:**
  - the index-wide case count is now measured directly (2,908 news bars per session, on a per-(article, symbol) basis), replacing the mixed-unit estimate of 2,350;
  - TAF corrected from 0.39 to 0.039 bps (fees ≈ 0.25 bps);
  - recurring headline and ablation calls added to OpenRouter costs, and model cost included in the break-even (1.24 bps per trade);
  - the power figures are restated as detectable effects for one comparison under stated assumptions, not a pass threshold;
  - the §6 study-1-priority gates are added;
  - claims about news overlap, fills and latency are qualified;
  - the freshness rule and the 55% decidability are labelled as candidate and scenario.
