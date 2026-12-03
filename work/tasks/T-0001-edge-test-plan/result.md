---
task: T-0001
author: architect
---

## Summary

`docs/research/edge-test-plan.md` (version 1, revision 3) is the pre-registered plan for the net-edge test. Revision 3 fixes round-2 findings R2-1 to R2-8 and folds in the founder's three decisions of 2026-12-02, which the executive is recording as:

- **D-0021, panel:** four paid models, with `perplexity/pplx-decider-v1.3:free` replaced by `perplexity/pplx-decider-v1.2`. 32 primary comparisons.
- **D-0022, fills:** fills simulated from quotes, with orders submitted at bar close + 1.5 s. Decisions stay once per 1-minute bar. The bar-based fallback is kept only as a record and marked "not selected".
- **D-0023, execution feed:** `sip` if founder probe 4 succeeds for both feeds on 2026-10-15, otherwise `iex`. The outcome is recorded in D-0023 before any evaluation data is touched.

**Changes by finding:**

- **R2-1, clock.** One inclusive time convention: the state at time `x` includes every update stamped `t ≤ x`, and updates at `x` are applied before simulator events at `x` (§0). There is a shadow snapshot at τ + 0.5 s and a fixed end-to-end deadline (§1.6). Execution quotes must be fresh (at most 5 s old) to be used (§4.2). After the time exit, flat time or a halt, a position enters a "closing state" with stated exit and reason rules. A missing exit quote is booked and flagged "unexecutable", not treated as a phantom fill at the stop. The stale-mark halt rule is defined, and the event order now runs from step 0 to step 6. The primary sample is **shadow sessions only**, because Alpaca's historical bars can include late revisions. Replay becomes a sensitivity that decides nothing (§1.5). Appendix A now follows the inclusive rule.
- **R2-2, news.**
  - Each model has one news worker. News calls use a separate connection pool from price calls.
  - The stream connects at 08:55 with no backfill after reconnects.
  - Pairs still unsent 10 minutes after receipt are dropped; duplicates are ignored.
  - The "latest headline" tie order is defined.
  - News connectivity is part of the support **shared by every strategy**, so news and no-news variants are compared on identical cases.
  - Receipt delay is reported only as telemetry.
- **R2-3, identity.** The endpoint slug is pinned from the public endpoint list when it lists exactly one endpoint (unverified for decision models; behavior is defined either way). The first identity is fixed by a sequential calibration order. Non-200 responses are local failures, not identity changes. Freeze time maps to case time, and the freeze is processed before anything else at that timestamp, with cancellations and sample cutoffs defined. Support no longer depends on future quote availability; poor execution coverage excludes a whole session after the fact, using coverage only. A fixed dispatch order and deadline turn overload into model-local failures.
- **R2-4, baselines.** B2's hold is **exactly** the model trade's duration by construction: a candidate whose exit-time quote is stale is rejected. Exposure is checked over the whole closed interval. Random-draw order, zero-share sizes and replicate discards are fixed. B1 is declared a benchmark return that is outside the simulator and the D-0006 position count, with fully specified entry and exit times, missing data and freeze-day handling. B3's zero-volatility case and B4's zero-variance, empty-fold and convergence cases are handled.
- **R2-5, stopping.** Sample days need at least 50% of cases in support and complete execution-data coverage; otherwise the session is excluded for everyone. Ready strategies keep accumulating. Frozen-model status is assigned at the freeze. Missing results show "N/A", not 0. Secondary and sensitivity families and the block bootstrap are fully specified. The plan acknowledges that stopping is not fully independent of prices, because trade counts depend on fills.
- **R2-6, ties.** The "fixed trade rate" claim is removed. Strategies whose scores are mostly tied are "not tested (degenerate scores)" (for example, all-equal scores). There is a freeze manifest, and B4-news has fit-then-calibrate sequencing with a deadline rule. The power figures are clearly illustrative, about 460 trades for one comparison, with no claim that matched baselines have lower variance.
- **R2-7, frozen choices.** The founder parameters are fixed by D-0021 to D-0023. Baseline exceptions and other interpretations are listed below with alternatives.
- **R2-8, probes.** Probes print status, counts and timestamps only. They use private `mktemp -d` scratch directories that are cleaned up on exit. The plan states what each probe settles and what it does not, and what happens if data is unavailable. Publication is blocked for **everything** derived from the run, including verdict lines, until Alpaca gives written permission.
- **Clean-ups.** Old dates, the "one-hour day" wording and the §5.5 link are fixed.

Confidence: high that every case now has one defined outcome. Medium on the volume, timeline and cost assumptions. The earliest run is 2027-01-05 (20 shadow sessions from 2026-12-07); the deadline is 2027-02-12.

## Acceptance criteria

1. **Complete and reproducible.** Met; §0–§7, plus Appendix A for hand checks. The contract asks for fills "from 1-minute bars". The founder chose quote fills (D-0022), and the executive is asked to record this as a scope exception to the contract (I can't change contract text). Decisions stay once per 1-minute bar.
2. **Facts sourced or marked unverified.** Met; plan §11 and §4.5. The endpoint listing for decision models is newly marked unverified.
3. **Decisions respected; gaps proposed.** Met. D-0021 to D-0023 are cited. Remaining interpretations are under Proposals.
4. **No window data.** Met. No market data was downloaded; Appendix A is invented.
5. **Founder choices with recommendation, alternatives and tradeoff.** Met; see Proposals.
6. **Lint and ci-local pass.** Met.

## How to verify

```bash
cd .worktrees/T-0001
scripts/work-check lint
scripts/ci-local
grep -n "founder choice\|D-0021\|D-0022\|D-0023" docs/research/edge-test-plan.md
```

Recompute §8.4 and §7.7, and check Appendix A by hand.

## Founder actions

Use **paper** keys. Each probe runs in its own private scratch directory that is removed on exit, and prints only HTTP status, counts and timestamps. Dates are pre-window. There is no OpenRouter spend.

1. **News history and pairs per symbol** (plan §11, items 2–3). October 2026 has 22 sessions.
   ```bash
   bash <<'EOF'
   set -u; d=$(mktemp -d "${TMPDIR:-/tmp}/trade-bot-5000-probe.XXXXXX"); trap 'chmod -R u+rwx "$d"; rm -rf "$d"' EXIT
   for s in SPY QQQ AAPL MSFT NVDA AMZN META GOOGL TSLA AMD; do
     n=0; tok=""; code=200
     while :; do
       code=$(curl -s -o "$d/r.json" -w '%{http_code}' -H "APCA-API-KEY-ID: $APCA_API_KEY_ID" -H "APCA-API-SECRET-KEY: $APCA_API_SECRET_KEY" \
         "https://data.alpaca.markets/v1beta1/news?symbols=$s&start=2026-10-01T00:00:00Z&end=2026-11-01T00:00:00Z&limit=50${tok:+&page_token=$tok}")
       [ "$code" = 200 ] || break
       n=$((n + $(jq '.news | length' "$d/r.json")))
       tok=$(jq -r '.next_page_token // empty' "$d/r.json"); [ -z "$tok" ] && break
     done
     echo "$s HTTP $code articles_oct2026=$n"
   done
   EOF
   ```
   HTTP 200 with counts above 0 settles historical access. Counts divided by 22 estimate pairs per session (the plan assumes 200 in total).
2. **Real-time news entitlement** (§11, item 2). Run **during a regular session**, for 30 minutes; prints message types only:
   ```bash
   (sleep 1; echo '{"action":"auth","key":"'"$APCA_API_KEY_ID"'","secret":"'"$APCA_API_SECRET_KEY"'"}'; sleep 2; echo '{"action":"subscribe","news":["*"]}'; sleep 1800) \
     | websocat wss://stream.data.alpaca.markets/v1beta1/news | jq -r '.[] | .T' | sort | uniq -c
   ```
   Entitled means `success`, `subscription`, and at least one `n`. Zero `n` messages is inconclusive; rerun on another session. An `error` line means not entitled, or a bad request; check the request and rerun once. This settles entitlement only, not delivery delay.
3. **PDT on paper:** ask Alpaca support in writing. Not a gate.
4. **Execution-feed probe (D-0023 rule; required before shadow mode or any window download).**
   ```bash
   bash <<'EOF'
   set -u; d=$(mktemp -d "${TMPDIR:-/tmp}/trade-bot-5000-probe.XXXXXX"); trap 'chmod -R u+rwx "$d"; rm -rf "$d"' EXIT
   for feed in iex sip; do
     all200=yes; n=0; pages=0; first=""; last=""; tok=""
     while :; do
       code=$(curl -s -o "$d/q.json" -w '%{http_code}' -H "APCA-API-KEY-ID: $APCA_API_KEY_ID" -H "APCA-API-SECRET-KEY: $APCA_API_SECRET_KEY" \
         "https://data.alpaca.markets/v2/stocks/AAPL/quotes?feed=$feed&start=2026-10-15T13:30:00Z&end=2026-10-15T20:00:00Z&limit=10000${tok:+&page_token=$tok}")
       [ "$code" = 200 ] || { all200="no($code)"; break; }
       pages=$((pages + 1))
       jq -r '.quotes // [] | map(select(.bp > 0 and .ap > 0 and .ap >= .bp)) | .[].t' "$d/q.json" > "$d/t.txt"
       c=$(wc -l < "$d/t.txt"); n=$((n + c))
       if [ "$c" -gt 0 ]; then [ -z "$first" ] && first=$(head -n1 "$d/t.txt"); last=$(tail -n1 "$d/t.txt"); fi
       tok=$(jq -r '.next_page_token // empty' "$d/q.json"); [ -z "$tok" ] && break
       sleep 0.3
     done
     echo "feed=$feed all_http_200=$all200 valid_quotes=$n pages=$pages first_t=${first:-none} last_t=${last:-none}"
   done
   EOF
   ```
   **Success** means both lines show `all_http_200=yes`, `valid_quotes` above 0, `first_t` at or before `2026-10-15T13:31:00Z`, and `last_t` at or after `2026-10-15T19:59:00Z`. Then `EXEC_FEED = sip`; otherwise `EXEC_FEED = iex`. Record the two printed lines and the outcome in D-0023 before shadow mode logs its first decision. The pages count also shows the download burden for the run.
5. **CAT fee rate (run gate):** read the equity CAT rate in https://files.alpaca.markets/disclosures/library/BrokFeeSched.pdf and record it.
6. **Publishing permission (gate for committing anything derived from the run):** ask Alpaca in writing whether aggregate statistics (mean profit per trade in basis points, trade counts, p-values, verdicts) from a personal paper-trading research project may be published, with no prices, quotes, timestamps or headlines.

## Limitations and follow-ups

- The primary sample is shadow only. Replay (2026-11-17 to 2026-12-04) is a sensitivity, because historical bars may include late revisions and historical news has no receipt times.
- Identity checks cannot detect a model change that keeps the same `model` and `provider` strings. The endpoint listing for decision models is unverified.
- B4-news may be biased in an unknown direction by models' knowledge of pre-release news.
- The stopping rule counts trades, which depend on fills, so it is not fully independent of prices.
- The power figures are illustrative: one comparison, about 460 trades, under stated assumptions.
- Volume, tokens, headlines and news-bar share are assumptions. The token gate stops spend if they are exceeded.
- The executive should record the contract scope exception: quote fills instead of 1-minute bars, per D-0022.
- T-0002 must implement §0–§7 and test against Appendix A.

## Proposals

These are the remaining founder choices. Each has a default in the plan, and merging unchanged accepts them. D-0021, D-0022 and D-0023 are settled and no longer listed.

1. **Stop and target distances.**
   - *Recommendation:* symmetric bracket at `max(1.5 × trailing 5-minute volatility, 2 × IEX spread, $0.02)`.
   - *Alternatives:* 1.0× (tighter), or no take-profit.
   - *Tradeoff:* under an idealized random walk, about 73% of trades end at the 5-minute time exit, so the test mostly measures the question the model was asked. Tighter brackets protect more but test bracket placement instead.
2. **Threshold method.**
   - *Recommendation:* top `q = 1%` of calibration scores (2026-10-16 to 2026-11-13, every third bar), with the frozen tie and degenerate rules.
   - *Alternative:* choose the threshold that maximizes calibration P&L.
   - *Tradeoff:* the recommended rule can't be fitted to returns or fooled by data the models saw in training, but the realized trade rate can be far from 1%. The alternative overfits 21 days and rewards memorization.
3. **Window start.**
   - *Recommendation:* 2026-11-17, the first session opening after `liquid/d1.2`'s release.
   - *Alternative:* add the 11 decisions per symbol on 2026-11-16 made after 15:38:25.
   - *Tradeoff:* the alternative adds a tiny partial day to a day-level test. Under this plan it would only affect the replay sensitivity anyway.
4. **Shadow-only primary sample.**
   - *Recommendation:* as written.
   - *Alternative:* include replay sessions in the primary sample, which makes no-news strategies ready sooner (about 2026-12-15).
   - *Tradeoff:* replay uses final historical bars that may contain late corrections the live bot never saw. The news strategies need shadow time anyway, so the run date (2027-01-05) does not change.
5. **Which result releases paper orders.**
   - *Recommendation:* Holm-corrected over 32 comparisons.
   - *Alternative:* uncorrected.
   - *Tradeoff:* uncorrected, the chance that some strategy passes by luck is well above 5%. Corrected needs a larger real edge (illustratively 6.3 vs 4.1 bps per trade).
6. **Run timing.**
   - *Recommendation:* at least 20 sample days in addition to 300 trades, with a deadline at session 60 (2027-02-12).
   - *Alternatives:* 300 trades only; or no deadline.
   - *Tradeoff:* fewer days make the day-level bootstrap unreliable; without a deadline the test can wait forever.
7. **Budget sequencing.**
   - *Recommendation:* run the B4-news training headlines on 2027-01-01 to 2027-01-04, giving December $11.43 and January $8.22.
   - *Alternative:* run everything in December ($13.30).
   - *Tradeoff:* the alternative leaves $1.70 of December headroom against estimate error. The recommendation still finishes before the earliest run.
8. **Fees.**
   - *Recommendation:* charge the regular FINRA TAF during its pause, and charge the CAT fee on buys and sells, with the run gated on the recorded CAT rate.
   - *Alternative:* charge actual paused rates and sells only (D-0001's wording).
   - *Tradeoff:* the recommendation is slightly pessimistic, by about 0.04 bps per trade.
9. **B1 as an exposure-matched benchmark return.** It sits outside the simulator, can hold up to ten symbols at small amounts at once, and has no loss halt.
   - *Alternative:* a simulated buy-and-hold account at 2% per symbol in at most 5 symbols.
   - *Tradeoff:* the alternative obeys D-0006 literally, but its exposure would be several times the model's, so the comparison would mostly measure market direction.
10. **B2 with exact durations, no bracket and no loss halt.**
    - *Alternative:* random entries run through the full simulator.
    - *Tradeoff:* the alternative can't match trade count and duration, which D-0001 requires. Exact matching needs the exceptions.
11. **Other interpretations.**
    - (a) IEX for all features.
    - (b) The with-news question only on news bars, reusing the no-news answer otherwise (35% fewer price calls).
    - (c) B3 has no news variant.
    - (d) Fixed $100,000 equity, with exposure at cost.
    - (e) No decisions in the first 30 or last 11 minutes (narrows D-0003's cadence).
    - (f) A 120 s historical news delay, for calibration and training only.
    - (g) Any identity mismatch freezes the model.
    - (h) A session needs at least 50% of cases in support to count as a sample day.
    - Each alternative is the obvious opposite. The tradeoff in each case is simplicity and causality against sample size.
12. **Publication.**
    - *Recommendation:* commit nothing derived from the run until Alpaca's written permission is recorded.
    - *Alternative:* commit verdict lines only.
    - *Tradeoff:* the recommendation delays public results but avoids a terms breach in a public repository.
