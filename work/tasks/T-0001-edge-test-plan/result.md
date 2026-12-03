---
task: T-0001
author: architect
---

## Summary

`docs/research/edge-test-plan.md` (version 1, revision 2) is the pre-registered plan for the net-edge test. Revision 2 fixes all eight blocking issues in the review and adds an invented worked ledger (Appendix A). The main changes:

- **Window start:** the window starts at the first session opening after the newest model's `created` timestamp. `liquid/d1.2` was created 2026-11-16 15:38:25 ET, so the first evaluable bar is **2026-11-17, 10:00 bar, decision 10:01:00 ET**.
- **News:** news variants are scored **only on shadow sessions**, where receipt times are recorded. Historical arrival heuristics touch only calibration and B4-news training, never evaluation outcomes.
- **Event clock:** orders are submitted at bar close + 1.5 s, fills happen only on quotes in force from then on, and the simulation runs on quotes, not bars. There is a fixed order for events at the same timestamp, rules for missing and invalid quotes, a pinned provider with an identity-freeze rule, and a common-support definition that keeps comparisons paired.
- **B2:** matches the model's completed trade count and each trade's duration exactly.
- **Statistics:** closed rules for missing p-values (set to 1), when the test runs, and the deadline. The minimum detectable effect is recomputed for the paired-day test (illustrative).
- **Corrected numbers:** the bracket now ends about 73% of trades at the time exit (not 87%). December cost is **$13.30**, or $11.43 if one batch moves to January. Revision 1's design with half days counted gives $14.67, matching the reviewer.
- **Execution feed:** the execution and cost feed (`EXEC_FEED`: SIP or IEX quotes) is a founder choice that must be settled **before merge**.

The free panel model still cannot run the plan (verified cap of 1,000 a day at most, against 3,490 needed). A replacement is proposed.

Confidence: high that the rules are now complete and closed (every case has a defined outcome). Medium on the volume, timeline and cost estimates, which rest on stated assumptions. Low on how realistic either execution feed is until the founder's quote probe has run.

## Acceptance criteria

1. **Plan covers every Scope item, specific enough for independent implementers.** Met.
   - Features and lookbacks: §2.
   - News arrival rule: §2.1–2.2.
   - Requests and untrusted-text marking: §3.1–3.2.
   - Answer validation and identity: §3.3–3.4.
   - Trade rules, event order and D-0006: §4.1–4.4.
   - Costs: §4.5.
   - Baselines: §5.
   - Thresholds and contamination: §6.
   - Qualifying trade, statistic, bootstrap, correction, comparison count and stopping: §7.
   - Volume, timeline and cost: §8.
   - Outputs and the "not shown" outcome: §10.
   - A hand-checkable example: Appendix A.

   Deviation from the contract's wording: fills are simulated from **quotes**, not 1-minute bars. Bars cannot show whether a fill came after the order was submitted, or which of a stop and a target came first in the same minute. §4.3 explains why the same-bar case no longer arises, and §4.4 gives the order for same-timestamp events.
2. **Every external fact sourced or marked unverified with what would settle it.** Met. Plan §11 and §4.5. Unverified items: PDT enforcement on paper, news entitlement, headline volume, delivery delay, the SIP-quote entitlement conflict, the CAT rate and publication permission. Each says what settles it and what the plan does meanwhile (gate, "not tested", or no effect).
3. **Consistent with decisions; gaps as proposals.** Met. Every interpretation is marked **[founder choice]** in the plan and listed below.
4. **No evaluation-window data.** Met. No market data was downloaded. The fetches were public documentation, the NYSE holiday page, and Alpaca's fee-schedule PDF, which could not be read as text and contains no market data.
5. **Founder decisions with recommendation and tradeoff.** Met. See Proposals.
6. **`scripts/work-check lint` and `scripts/ci-local` pass.** Met. See How to verify.

## How to verify

```bash
cd .worktrees/T-0001
scripts/work-check lint
scripts/ci-local
grep -n "founder choice" docs/research/edge-test-plan.md
grep -n -i "not verified\|gate" docs/research/edge-test-plan.md
```

Recompute §8.4 (costs), §7.7 (power), §4.3 (the bracket series: `python3 -c` with the given sum gives 0.7328) and Appendix A by hand.

## Founder actions

None of these is needed to merge, **except probe 4, which informs Proposal 1 (must be settled before merge)**. There is no OpenRouter spend. Use **paper** keys. Each command prints only status codes, counts or timings, never prices or headline text. All dates queried are before the window.

1. **News history on Basic, and judged pairs per symbol (plan §11 items 2–3).** Counts October 2026 (22 sessions) and fails loudly on a non-200 response:
   ```bash
   for s in SPY QQQ AAPL MSFT NVDA AMZN META GOOGL TSLA AMD; do
     n=0; tok=""
     while :; do
       code=$(curl -s -o "${TMPDIR:-/tmp}"/tb5k-news.json -w '%{http_code}' -H "APCA-API-KEY-ID: $APCA_API_KEY_ID" -H "APCA-API-SECRET-KEY: $APCA_API_SECRET_KEY" \
         "https://data.alpaca.markets/v1beta1/news?symbols=$s&start=2026-10-01T00:00:00Z&end=2026-11-01T00:00:00Z&limit=50${tok:+&page_token=$tok}")
       [ "$code" = 200 ] || { echo "$s HTTP $code"; break; }
       n=$((n + $(jq '.news | length' "${TMPDIR:-/tmp}"/tb5k-news.json)))
       tok=$(jq -r '.next_page_token // empty' "${TMPDIR:-/tmp}"/tb5k-news.json); [ -z "$tok" ] && break
     done
     echo "$s $n articles in Oct 2026"
   done; rm -f "${TMPDIR:-/tmp}"/tb5k-news.json
   ```
   HTTP 200 with counts above 0 settles historical access. Per-symbol counts divided by 22 estimate pairs per session. The plan assumes 200 in total.
2. **Real-time news on Basic (§11 item 2).** Run **during a regular session** for 5 minutes. It prints only message types and counts:
   ```bash
   (sleep 1; echo '{"action":"auth","key":"'"$APCA_API_KEY_ID"'","secret":"'"$APCA_API_SECRET_KEY"'"}'; sleep 2; echo '{"action":"subscribe","news":["*"]}'; sleep 300) \
     | websocat wss://stream.data.alpaca.markets/v1beta1/news | jq -r '.[] | .T' | sort | uniq -c
   ```
   Entitled means one `success` per connection and authentication, one `subscription`, and at least one `n`. An `error` line means not entitled, or a malformed request; rerun once before concluding.
3. **Pattern-day-trader rule on paper (§11 item 1).** No probe can prove enforcement is gone. Ask Alpaca support in writing. This does not affect the test.
4. **Historical quotes on Basic: entitlement and volume (§11 item 5; feeds Proposal 1).** Downloads one full pre-window session of AAPL quotes for each feed, keeping only counts:
   ```bash
   for feed in iex sip; do
     start=$(date +%s); n=0; pages=0; tok=""; code=200
     while :; do
       code=$(curl -s -o "${TMPDIR:-/tmp}"/tb5k-q.json -w '%{http_code}' -H "APCA-API-KEY-ID: $APCA_API_KEY_ID" -H "APCA-API-SECRET-KEY: $APCA_API_SECRET_KEY" \
         "https://data.alpaca.markets/v2/stocks/AAPL/quotes?feed=$feed&start=2026-10-15T13:30:00Z&end=2026-10-15T20:00:00Z&limit=10000${tok:+&page_token=$tok}")
       [ "$code" = 200 ] || break
       pages=$((pages + 1)); n=$((n + $(jq '.quotes | length' "${TMPDIR:-/tmp}"/tb5k-q.json)))
       tok=$(jq -r '.next_page_token // empty' "${TMPDIR:-/tmp}"/tb5k-q.json); [ -z "$tok" ] && break
       sleep 0.3
     done
     echo "$feed HTTP $code quotes=$n pages=$pages seconds=$(( $(date +%s) - start ))"
   done; rm -f "${TMPDIR:-/tmp}"/tb5k-q.json
   ```
   `sip` with HTTP 200 and a full count makes `EXEC_FEED = sip` possible. Its pages and seconds, scaled by 10 symbols and about 60 window sessions, show the download burden.
5. **Free-model tier:** `curl -s https://openrouter.ai/api/v1/key -H "Authorization: Bearer $OPENROUTER_API_KEY" | jq '.data.free_model_daily_requests.limit'`. It is free and settles 50 vs 1,000; neither is enough (Proposal 3).
6. **CAT fee rate (run gate):** read the equity CAT rate in https://files.alpaca.markets/disclosures/library/BrokFeeSched.pdf and record it.
7. **Publishing permission (gate for committing results):** ask Alpaca in writing: "May I publish aggregate statistics from a personal paper-trading research project (mean profit per trade in basis points, trade counts, p-values), with no prices, quotes, timestamps or headlines?" Record the answer.

## Limitations and follow-ups

- Replay uses Alpaca's final historical bars, while shadow uses bars as first received, so late corrections can make them differ (§1.6). Replay and shadow results are reported separately.
- The `model` and `provider` strings are not documented as immutable build fingerprints. A silent change that keeps the same strings cannot be detected (§3.4).
- B4-news is trained on judgments of headlines from before the models' release, and the models may "know" how those turned out. This biases B4-news in an **unknown direction**.
- Power (§7.7) is an illustration under stated assumptions. With 20 days, real edges below about 4 bps per trade uncorrected, or 6 bps corrected, will probably not be detected. Correlated days or higher variance make that worse.
- Trade rates, tokens per call, headline volume and news-bar share are assumptions. The token gate (§8.4) stops spend if the first 1,000 calls show a higher burn.
- The CAT rate could not be read from Alpaca's fee-schedule PDF; it is a run gate.
- T-0002 (harness) must implement §1–§7 and test against Appendix A.

## Proposals

Founder decisions, in priority order. **Must be settled before merge: 1.** The others have defaults written in the plan, and merging unchanged accepts them.

1. **Execution and cost feed (`EXEC_FEED`, plan §4.6). Must be settled before merge.**
   - *Recommendation:* run founder probe 4 first. If historical SIP quotes download with HTTP 200 at a manageable volume, choose **`sip`**. Otherwise choose **`iex`** and accept its known bias.
   - *Tradeoff:* `sip` simulates fills against the same national best quotes Alpaca's paper engine uses, so costs are realistic. But the free plan may not allow it, and the data is large. `iex` is certainly available and the same feed live decisions see. But IEX quotes are usually wider than the national ones, so it usually overstates costs, possibly enough to hide a small real edge, and that isn't guaranteed either way.
   - *Other alternatives:* a fixed assumed spread per symbol, which is simple but made up; or pay for Algo Trader Plus, $99 a month, which is an OPEN.md spending decision.
   - *Why before merge:* choosing it after seeing results would let the cost model be picked to get a pass.
2. **Stop and target distances** (OPEN.md).
   - *Recommendation:* symmetric, at `max(1.5 × trailing 5-minute volatility, 2 × spread, $0.02)`.
   - *Tradeoff:* in an idealized random walk about 73% of trades end at the 5-minute time exit and 27% at the stop or target. So the test mostly measures the question the model was asked, while the bracket cuts tails. Tighter brackets protect more but turn the test into a test of bracket placement. Wider ones barely protect.
3. **Replace the free model** (OPEN.md, D-0004). Verified cap: 50 or 1,000 requests a day, plus 20 a minute, against 3,490 price calls a day.
   - *Recommendation:* `perplexity/pplx-decider-v1.2`, which is paid at $0.02 per million tokens (about $1.17 a month in shadow: `7.011 × 0.02/0.12`) and was released 2026-10-16, so the window start doesn't move.
   - *Tradeoff:* it is the previous Perplexity version.
   - *Alternative:* three models. That is cheaper, gives a smaller correction (24 comparisons), and leaves one fewer model to learn about.
4. **Threshold method** (OPEN.md).
   - *Recommendation:* each strategy trades its top `q = 1%` of scores, set on 2026-10-16 to 2026-11-13 (every third bar), with the frozen tie rule.
   - *Tradeoff:* it never looks at returns, so it can't be overfitted or fooled by data the models saw in training. But it doesn't choose the most profitable threshold, and if a model's probabilities shift in the window, its real trade rate (and so cost and timeline) can be far from 1%. A higher `q` gets to 300 trades sooner but dilutes a weak signal.
5. **Window start** (D-0017).
   - *Recommendation:* the first session opening after the newest model's release, which makes 2026-11-17 the first day.
   - *Tradeoff:* it loses the last 11 decision minutes of 2026-11-16. Including them would meet the strict rule too, but adds a one-hour day to a day-based test.
6. **News scored on shadow sessions only** (D-0018).
   - *Recommendation:* as written.
   - *Tradeoff:* it is the only way to know when the bot would really have had a headline. It delays the earliest run from about 2026-12-15 to **2027-01-05**, because news variants need 20 shadow days. The alternative, assuming a delivery delay for historical news, risks crediting news before it arrived.
7. **Which result releases paper orders.**
   - *Recommendation:* the Holm-corrected result over 32 comparisons.
   - *Tradeoff:* uncorrected, the chance that one of 8 strategies passes by luck is well above 5%. Corrected needs a larger real edge (illustratively 6.3 bps instead of 4.1 bps per trade).
8. **Run timing.**
   - *Recommendation:* at least 20 sample days in addition to 300 trades, with a deadline at session 60 (2027-02-12) that marks unfinished strategies "not tested".
   - *Tradeoff:* the day minimum delays the run a little but keeps the day-level bootstrap meaningful. The deadline stops it waiting forever.
9. **December budget.** The new estimate is $13.30 against $15.
   - *Recommendation:* run the B4-news training-headline batch ($1.87) on 2027-01-01 to 2027-01-04, giving December $11.43 and January $8.22. It still finishes before the earliest run.
   - *Tradeoff:* none for the timeline, and it leaves room for a 30% token overrun.
   - *Alternative:* run everything in December, which leaves only $1.70 of headroom.
10. **Fees.**
    - *Recommendation:* charge the regular FINRA TAF during its Oct–Dec 2026 pause. It's conservative, about 0.04 bps per trade.
    - *Recommendation:* charge the CAT fee on buys and sells. D-0001 says sells only, but Alpaca charges both. Hold the run until its rate is recorded.
    - *Tradeoff:* both are tiny and slightly pessimistic.
11. **Design interpretations.** Confirm by merging, or change before merge:
    - (a) IEX for all features, including history (D-0010);
    - (b) the with-news question is sent only on bars with news in the last 60 minutes, and otherwise the no-news answer is reused;
    - (c) B1 is buy-and-hold at the same average exposure as the model, intraday only (D-0006);
    - (d) B2 matches count and duration exactly, has no bracket, and is averaged over 1,000 replicates;
    - (e) B1 and B2 skip the daily-loss halt, which would need about a 10% intraday fall and is reported;
    - (f) B3 has no news variant (5.6);
    - (g) fixed $100,000 equity, exposure measured at cost;
    - (h) no decisions in the first 30 or last 11 minutes of a session (narrows D-0003's cadence);
    - (i) the 120 s historical news delay, used for calibration and training only;
    - (j) any identity change freezes the model.
12. **Publishing** (D-0016).
    - *Recommendation:* keep the report in gitignored `data/` until Alpaca gives written permission (founder action 7).
    - *Tradeoff:* it delays public results but avoids a possible terms breach in a public repository.
