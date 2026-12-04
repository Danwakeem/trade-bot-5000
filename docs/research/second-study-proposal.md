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
  - Study 1 has priority on every shared resource (§6), and study 2 stands down whenever study 1 needs it.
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
   - For U1, the joint share lies between 43.6% (`0.722 + 0.714 − 1`) and 71.4%. For U2 it is at most 51%.
   - "55% decidable", used below for Option A, is a **scenario [assumed]**, not a measurement.
2. **Spread feature [measured].** IEX spreads on mid-caps average about 250 bps, against 17 bps on SIP, so `spread_bps` computed from IEX would mislead the models.
   - The order of the IEX ask and the SIP ask was **not measured**. Wide IEX spreads do not show whether the IEX ask (the limit price `L`) sits above or below the national ask.
   - So how often an IEX-priced limit order would fill against SIP quotes is **unknown**.
3. **Execution coverage [measured for ≤ 5 s only].** Even SIP quotes are ≤ 5 s old at only 74–87% of bar closes, so plan v1.2's sample-day rule (≥ 95% fresh) would reject nearly every mid-cap session. Study 2 needs a different rule.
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
| January, with the Haiku 5.5 arm (§4.3) | $8.22 | $9.33 + `19 × $0.439` = $8.34 | **$25.9** |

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
- **Cost:** about +$0.44/session; +$8.34 in a 19-session January (§3.3).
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
| Threshold `q` | 0.01, as in study 1. |
| Window start | The first session after study 2's plan is merged and its M0 is written. Never earlier than the newest model's `created`. |
| Sample and deadline | At least 300 qualifying trades and 20 sample days. Deadline: 60 sessions from the window start. Central case: 300 trades in about 16 sessions, so the 20-day minimum binds. Low case: about 32 sessions. |
| Calibration | Pre-window sessions 2026-10-16 to 2026-11-13 (no outcomes). B4 training data up to 2026-10-15, news-bar rows only. |
| Paid-input tests | Feed ablation (§4.1) as a secondary comparison; the Haiku arm only if chosen. |

**Timeline (Option B).** Writing the plan and adapting the harness takes about 2 weeks. If shadow mode starts on **2027-01-04**, session 20 is **2027-02-01** (2027-01-01 and 2027-01-18 are closed). Low case: session 32 is about 2027-02-18.

## 6. Running alongside study 1: study 1 has priority

**Rule:** study 1 has priority on every shared resource. Study 2 checks each gate below before it acts. If study 1 needs the resource, **study 2 waits or stands down**, and study 1 is never slowed.

- A session study 2 skips or abandons is excluded from study 2's sample and still counts toward its deadline.
- Study 2's code never writes to study 1's data, manifests or processes. It only reads study 1's counts-only status files and process list.

| Shared resource | Study 2's hard limit | What study 2 does when study 1 needs it |
| --- | --- | --- |
| **Alpaca historical REST (account-wide: 200/min on Basic, 10,000/min with Algo Trader Plus [sourced])** | Its own token-bucket limiter. **During sessions: at most 20 calls/min**, covering news polling (one page per 5 s = 12/min) plus pagination and retries. **Bulk jobs: at most 25 calls/min on Basic, 1,000/min with Algo Trader Plus.** | **Bulk jobs run only when no study 1 bulk job is running.** Before every batch of 100 calls, study 2 checks the process list for study 1's jobs (`tradebot.calibrate`, the after-close job and any backfill or replay); while any is present it pauses and re-checks every 60 s. It starts a session's after-close download only after study 1's coverage record for that session exists. **On any 429:** stop all study 2 REST calls for 5 minutes. On the third 429 of a day, stop for the day. In-session polling never retries faster than every 5 s. |
| **Alpaca streams (1 connection per endpoint on Basic [sourced], [Streaming Market Data](https://docs.alpaca.markets/us/docs/streaming-market-data), 2026-12-03)** | **Never connects to `v2/iex` or the news stream.** B uses `v2/sip` only (Algo Trader Plus). | Before overlapping with study 1, a one-day **isolation check** (recording only, no model calls) confirms that study 2's SIP connection causes no 406 or disconnect in study 1's stream log. Whether Algo Trader Plus allows a second connection to a different endpoint is **unverified**, and this check settles it. If study 1 logs a 406, a slow-client warning or a reconnect while study 2 is connected, study 2 disconnects at once and stays down until the founder reviews. |
| **OpenRouter credit (one account balance shared by all keys [sourced]: [OpenRouter limits](https://openrouter.ai/docs/api/reference/limits), "Credit limits", checked by the reviewer 2026-12-04)** | A **separate key** with its own monthly limit. That caps study 2's draw but **does not reserve credit for study 1**. | **Pre-session credit gate:** before each session (and before each calibration batch), study 2 reads the account balance. It runs only if the balance is at least study 1's projected spend for the rest of the month, plus study 2's estimate for the session, plus a $5 reserve. Otherwise it skips the session. **On a 402 or 429, or if study 1's logged 402/429 count rises above zero while study 2 runs, study 2 stops for the day.** |
| **OpenRouter request capacity [sourced, same page: extra keys do not add capacity]** | Price calls only at `κ` of news bars; at most 4 concurrent news requests | If study 1's price-call timeout share on a session with study 2 running exceeds study 1's maximum over its 5 preceding sessions, study 2 pauses for the rest of that session and the next. |
| **Mac CPU, network and disk** | **Live process under `nice -n 10`; bulk jobs under `nice -n 19` and `taskpolicy -b` (macOS background I/O and CPU priority).** No bulk job between 09:25 and 16:05 ET. | **Watchdog:** after each session, study 2 compares study 1's counts-only telemetry (outage cases, late snapshots, commit-stamp margin, price-call timeouts) with study 1's maximum over its 5 preceding sessions. If any is worse, study 2 does not start the next session until the founder reviews. |
| 30-symbol WebSocket limit | Holds no IEX subscriptions | — |
| Data, manifests, plans | `data/study2/…` (gitignored), its own M0–M2, coverage records, sealed logs, `session_id` `edge-test-v2` and plan file | No change to study 1's plan, code or manifests |
| Upgrading to Algo Trader Plus mid-study | — | Study 1 keeps `v2/iex` and IEX history, so its features are unchanged. Its execution data is already historical SIP; only its rate limit rises. Recorded as a dated note in study 1's records. |

## 7. Recommendation and alternatives

| | **B (recommended, paid)** | A (free) | C (free, events) |
| --- | --- | --- | --- |
| What | News bars across the S&P 400 on SIP data | U1 (15 liquid mid-caps), every bar, IEX features, SIP execution | U2's 15 names, **only bars that are both news bars and on an earnings day** (Finnhub free calendar) |
| Monthly cost | $99 data + $10.3 OpenRouter | $8.1 OpenRouter | under $1 OpenRouter |
| Cost per trade [measured spread + fees] | ≈ 16.6 bps | ≈ 17.8 bps | ≈ 16.6 bps |
| Detectable edge, one comparison, 20 days [assumed sd] | 10.7/16.4 bps (sd 60); 15.2/23.2 in the low case | 7.2/11.0 bps (sd 40, 55% decidable scenario) | Not testable: fewer than the 245 news bars a session U2 has, so under 1.6 trades/day and over 190 sessions to reach 300 trades |
| Tradeoff in plain English | Costs money and about 2 weeks of harness work, but tests models where news happens, on clean inputs, with study 1 protected by explicit gates. It cannot prove the $99 paid for itself. | Free and closest to study 1, but about half the cases are lost and the inputs are distorted, so a "no edge" result says little. | Free and focused, but too small. Better reported as a subset of B. |

Declining or deferring study 2 is also an option. Study 1 is unaffected either way.

**Founder decisions, with defaults:**

1. **Run study 2?** Default: **yes, Option B**, shadow from 2027-01-04 at the earliest. Alternatives: A, or not now.
2. **Buy Alpaca Algo Trader Plus ($99/month)?** Default: **yes, only with B**, from study 2's calibration download. Cancel when study 2 ends unless it shows an edge.
3. **Approve the universe rule** (S&P 400 as of revision 1385144038, plus the §1 eligibility filter) in place of a symbol list. Default: **approve**.
4. **OpenRouter:** a separate key for study 2, capped at **$15/month** (December ≈ $3.6, January ≈ $9.3), with study 1's key unchanged at $20. This approves combined spend of up to **$35/month**, against about $15–18 expected. Default: **yes**.
5. **Fifth model (Claude Haiku 5.5)?** Default: **no**. If yes, raise study 2's cap to $25 (combined up to $45/month).
6. **Paid news or sentiment?** Default: **no, not yet**. First run the free checks in §4.2 (source mix, delivery age).
7. **Cloud hosting for latency?** Default: **no, not yet**. First check study 1's latency telemetry (§4.4).
8. **Freshness rule:** default **approve** choosing it in calibration from 5/15/30/60 s, with 60 s plus a halt check as the starting candidate (§2.3).
9. **Study 1 priority gates (§6):** default **approve**, as written, as a condition of starting study 2.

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
- **Revision 2 (2026-12-04), after review:**
  - the index-wide case count is now measured directly (2,908 news bars per session, on a per-(article, symbol) basis), replacing the mixed-unit estimate of 2,350;
  - TAF corrected from 0.39 to 0.039 bps (fees ≈ 0.25 bps);
  - recurring headline and ablation calls added to OpenRouter costs, and model cost included in the break-even (1.24 bps per trade);
  - the power figures are restated as detectable effects for one comparison under stated assumptions, not a pass threshold;
  - the §6 study-1-priority gates are added;
  - claims about news overlap, fills and latency are qualified;
  - the freshness rule and the 55% decidability are labelled as candidate and scenario.
