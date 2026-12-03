---
task: T-0001
author: architect
---

## Summary

Wrote the pre-registered net-edge test plan, `docs/research/edge-test-plan.md` (version 1). In short:

- **Features** from IEX bars and quotes in every period (training, calibration, replay, shadow), so history and live match. **Outcomes** (fills, exits) are simulated from SIP 1-minute bars. **Costs** use the IEX spread, which is never narrower than the national spread, so costs are overstated rather than understated.
- **Trades:** marketable limit buy at the IEX ask, 2% of a fixed $100,000, symmetric stop and target at 1.5 times the trailing 5-minute volatility (with floors), 5-minute time exit, stop assumed first when both are hit in one bar, all D-0006 limits enforced per strategy.
- **Thresholds:** each strategy trades its top 1% of scores. The cut-off is set on 21 pre-window calibration days without looking at outcomes, so contaminated pre-window data cannot leak returns into the test.
- **Baselines:** B1 buy-and-hold matched to the same exposure; B2 random entries averaged over 1,000 draws; B3 a 15-minute momentum z-score; B4 multinomial logistic regression trained on 2025-10-01 to 2026-10-15, with a fixed `C` grid and forward-chaining validation, with and without each model's news judgments.
- **Statistic:** mean daily net P&L difference, paired day-level bootstrap (10,000 draws), one-sided. 32 primary comparisons (4 models × 2 news variants × 4 baselines), reported uncorrected and Holm-corrected.
- **Timeline and cost:** about 23 qualifying trades per strategy per day (assumed), so the earliest run is after the close on **2026-12-14** if a 20-trading-day minimum is approved. One-time OpenRouter work costs about **$9.00** and shadow mode about **$7.01** per month, which puts December $0.01 over the $15 cap unless one item moves to January.
- **Blocking finding:** the free panel model's cap (1,000 requests per day at most, verified) covers about 29% of one day's bars. The plan cannot run with it. A replacement is proposed below.

Confidence: high that the plan is complete and free of look-ahead by construction. Medium on the volume and cost estimates, which rest on stated assumptions (600 tokens per call, 200 headlines per day, 30% news bars, 30% of signals blocked). Low on how realistic the IEX-spread cost model is: it may overstate costs enough to hide a small edge (see Limitations).

## Acceptance criteria

1. **Plan covers every Scope item, precisely enough for two implementers to agree.** Met. Features and lookbacks: plan §2. News features and arrival rule: §2.1. Decisions API requests and untrusted-text marking: §3. Entry, size, stop and target with reasoning, time exit, bar fills including the same-bar case, D-0006: §4. Costs with fee sources: §4.5. Baselines with B4's data, features and hyperparameter procedure: §5.2. Threshold method, held-out data and contamination: §6. Qualifying trade, statistic, bootstrap, correction, comparison count: §7. Volume, timeline and cost: §8. Outputs, including "no edge": §10. Parameters left open are marked **[founder choice]** and listed under Proposals; each has a stated default, so nothing is left for an implementer to choose.
2. **Every external fact has a URL and check date or is marked unverified with what would settle it.** Met. Plan §11 (items 1–10) and §4.5. Unverified: PDT on paper, news on the Basic plan, headlines per symbol, delivery delay, the SIP-quote doc conflict, the CAT fee rate, and the terms for publishing aggregates. Each names what settles it.
3. **Consistent with the quoted decisions; gaps listed as proposals.** Met. Every place where a decision is silent or the plan interprets one is listed below.
4. **No evaluation-window data or results.** Met. No market data was downloaded or viewed. The only data fetched was OpenRouter's public model list (model metadata, no prices or news) and public documentation pages.
5. **result.md lists founder decisions with recommendation and tradeoff.** Met. See Proposals.
6. **`scripts/work-check lint` and `scripts/ci-local` pass.** Met. See How to verify.

## How to verify

```bash
cd .worktrees/T-0001
scripts/work-check lint
scripts/ci-local
grep -n "founder choice" docs/research/edge-test-plan.md     # every open parameter
grep -n -i "not verified\|unverified" docs/research/edge-test-plan.md
```

Recompute the cost table in plan §8.4 and the power numbers in §7.7 from the stated inputs. All arithmetic is written out.

## Founder actions

None of these is needed to merge the plan; they settle the unverified facts. No OpenRouter spend. Run each with your **paper** keys in the environment. Each prints only booleans or counts, never balances, prices or headline text. The dates queried are before the evaluation window.

1. **PDT fields gone on paper (fact 1):**
   ```bash
   curl -s -H "APCA-API-KEY-ID: $APCA_API_KEY_ID" -H "APCA-API-SECRET-KEY: $APCA_API_SECRET_KEY" \
     https://paper-api.alpaca.markets/v2/account | jq '{pdt_field: has("pattern_day_trader"), daytrade_count_field: has("daytrade_count")}'
   ```
   Expected `false`, `false`.
2. **Historical news on Basic, and headlines per symbol per day for October 2026 (facts 2, 3):**
   ```bash
   for s in SPY QQQ AAPL MSFT NVDA AMZN META GOOGL TSLA AMD; do
     n=0; tok=""
     while :; do
       r=$(curl -s -H "APCA-API-KEY-ID: $APCA_API_KEY_ID" -H "APCA-API-SECRET-KEY: $APCA_API_SECRET_KEY" \
         "https://data.alpaca.markets/v1beta1/news?symbols=$s&start=2026-10-01T00:00:00Z&end=2026-11-01T00:00:00Z&limit=50${tok:+&page_token=$tok}")
       c=$(echo "$r" | jq '.news | length // 0'); n=$((n + c))
       tok=$(echo "$r" | jq -r '.next_page_token // empty'); [ -z "$tok" ] && break
     done
     echo "$s $n headlines in Oct 2026 ($(echo "$r" | jq -r '.message // "ok"'))"
   done
   ```
   October 2026 had 22 trading days; divide by 22 (or by 31 calendar days) for a daily rate.
3. **Real-time news on Basic (fact 2).** Run outside market hours; prints only message types:
   ```bash
   (sleep 1; echo '{"action":"auth","key":"'"$APCA_API_KEY_ID"'","secret":"'"$APCA_API_SECRET_KEY"'"}'; sleep 2; echo '{"action":"subscribe","news":["AAPL"]}'; sleep 3) \
     | websocat wss://stream.data.alpaca.markets/v1beta1/news | jq -c '.[] | {T, msg, code}'
   ```
   Expected a `"T":"subscription"` line. An `"T":"error"` line with a code means news is not included in the plan.
4. **Historical quotes on Basic (fact 5):**
   ```bash
   for feed in iex sip; do
     curl -s -H "APCA-API-KEY-ID: $APCA_API_KEY_ID" -H "APCA-API-SECRET-KEY: $APCA_API_SECRET_KEY" \
       "https://data.alpaca.markets/v2/stocks/AAPL/quotes?feed=$feed&start=2026-10-15T14:00:00Z&end=2026-10-15T14:00:10Z&limit=100" \
       | jq --arg f "$feed" '{feed: $f, quotes: (.quotes | length // 0), message}'
   done
   ```
   The plan needs `iex` > 0; `sip` > 0 would allow a cost sensitivity run on national quotes.
5. **Free-model tier (fact 6), free of charge:**
   ```bash
   curl -s https://openrouter.ai/api/v1/key -H "Authorization: Bearer $OPENROUTER_API_KEY" | jq '.data.free_model_daily_requests.limit'
   ```
   50 or 1000. Either way the free model cannot cover the plan (3,490 calls per day).
6. **Publishing aggregates (fact 7):** ask Alpaca support in writing: "May I publish aggregate statistics from a personal paper-trading research project (mean profit per trade in basis points, trade counts, p-values), with no prices, quotes, timestamps or headlines?" Record the answer in `docs/decisions/` or `OPEN.md`.
7. **CAT fee rate:** read Alpaca's current fee schedule at https://alpaca.markets/disclosures and record the per-share CAT rate.

## Limitations and follow-ups

- **The IEX spread may overstate costs.** IEX quotes are never tighter than the national best quotes and can be much wider when IEX is thinly quoted. That is conservative, but it could hide a small real edge. If fact 5 shows historical SIP quotes are available, a v2 plan could use national quotes for costs. The founder should decide this before merge, not after results.
- **Bar-level fills are approximate:** the same-bar stop/target case, gaps and partial fills are resolved pessimistically or ignored. Paper fills would differ (D-0001 already notes paper ignores slippage).
- **B4-news is trained on judgments of pre-window headlines that the models may already "know"**, which tends to favor the decision models in the news comparison (plan §9). The no-news comparison is unaffected.
- The trades-per-day, token and headline estimates are assumptions. T-0002 should log the real values from the calibration run so the founder can check the budget before the replay.
- **Power:** 300 trades detect roughly 3.6 bps per trade uncorrected and 5.5 bps corrected (plan §7.7). Smaller real edges will read as "no edge".
- **Contract scope wording:** the contract asks for the "threshold method" as a proposal; the plan also fixes `q = 1%` and the calibration dates, which the founder may want to change.
- T-0002 (harness) must adopt §2–§5 definitions, as the contract notes.

## Proposals

Decisions the plan needs. Each has a default already written into the plan; merging the PR unchanged accepts all of them.

1. **Stop-loss and take-profit distances** (OPEN.md). *Recommend* a symmetric bracket at `max(1.5 × trailing 5-minute volatility, 2 × spread, $0.02)`. *Tradeoff:* about 87% of trades end at the 5-minute time exit, so the test mostly measures the model's actual question, and the bracket only cuts tails. Tighter brackets (1.0×) cut more losses but make results depend on intrabar ordering, which 1-minute bars can't resolve. Wider ones offer little protection.
2. **Threshold method** (OPEN.md). *Recommend* the fixed-rate quantile: each strategy trades its top `q = 1%` of scores, set on 2026-10-16 to 2026-11-13 using every third bar. *Tradeoff:* it never looks at outcomes, so it can't be overfitted or fooled by contaminated data, and all strategies trade about equally often. It does not choose the threshold that would have been most profitable. Higher `q` reaches 300 trades sooner but dilutes a weak signal. Lower `q` takes longer.
3. **Replace the free model** (OPEN.md, D-0004). Verified cap: 50 or 1,000 requests per day; the plan needs 3,490 per day. *Recommend* `perplexity/pplx-decider-v1.2` (paid, $0.02 per million input tokens, released 2026-10-16, so the window still starts 2026-11-16), about $1.17 per month in shadow mode. *Tradeoff:* it is the previous Perplexity version, not the newest. *Alternative:* drop to three models, which saves money and loosens the correction (24 comparisons, smallest Holm threshold 0.0021). Keeping the free model on a subset of bars would break the "same cases" comparison.
4. **Which result releases paper orders.** *Recommend* the Holm-corrected result over 32 comparisons. *Tradeoff:* uncorrected, with 8 model-variant tries, the chance that some strategy passes by luck is much higher than 5%. Corrected is stricter and needs a larger true edge (about 5.5 bps per trade instead of 3.6).
5. **Run timing.** *Recommend* requiring at least 20 observed trading days as well as 300 trades, and running anyway at day 60 (about 2027-02-11), marking any strategy under 300 trades "not tested". *Tradeoff:* the day minimum can delay the run past the 300th trade, but a day-level bootstrap on 13 days is unreliable. The deadline stops the test waiting forever on a model that rarely trades.
6. **December budget.** All one-time work plus December shadow is estimated at $15.01, against the $15 cap. *Recommend* running the B4-news training-headline judgments ($1.87) on or after 2027-01-01. *Tradeoff:* if the 20-day minimum is met by 2026-12-14, the run waits for that January batch, a delay of a few weeks. *Alternative:* a one-time December cap of $20, which keeps the earliest run date and has room for estimate error.
7. **FINRA TAF during its pause** (2026-10-01 to 2026-12-31, rate $0). *Recommend* charging the regular $0.000195 per share anyway. *Tradeoff:* slightly understates the P&L actually achievable this quarter, but an edge that depends on a temporary fee holiday isn't one. Either way it is about 0.01 bps per trade.
8. **CAT fee.** D-0001 says "regulatory fees on sells", but Alpaca charges the CAT fee on buys and sells. *Recommend* charging it on both sides once the rate is confirmed (founder action 7). *Tradeoff:* none of substance; it is tiny.
9. **Historical news arrival delay of 120 s** after `updated_at`. *Recommend* as written. *Tradeoff:* too short a delay credits news too early (look-ahead); too long throws away real information. Shadow mode measures the true delay; the plan reports the gap but does not change.
10. **Design choices that interpret decisions.** Confirm them by merging, or change them before merge:
    - (a) IEX data for all features, including backtest periods (D-0010 allows historical bars; this uses IEX historical bars so history matches live);
    - (b) the with-news model is called only on bars with a headline in the last 60 minutes and otherwise reuses the no-news answer (D-0018's "with and without news" holds; it halves cost);
    - (c) buy-and-hold matched to each trade's dollars and minutes, intraday only, because D-0006 forbids overnight holding;
    - (d) the random baseline averaged over 1,000 seeded draws;
    - (e) fixed $100,000 equity reset daily;
    - (f) no decisions in the first 30 minutes or the last 11 minutes before the close;
    - (g) a build-string change freezes that model's count.
11. **Publishing results** (D-0016). The plan commits only aggregates, but Alpaca's terms are restrictive and silent on derived statistics. *Recommend* asking Alpaca (founder action 6) before the first results PR, and keeping results in the gitignored `data/` directory until they answer. *Tradeoff:* it may delay publishing; it avoids a terms breach in a public repository.
