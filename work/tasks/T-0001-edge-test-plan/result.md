---
task: T-0001
author: architect
---

## Summary

`docs/research/edge-test-plan.md` (version 1, revision 6) is the pre-registered plan for the net-edge test. It implements the founder decisions of 2026-12-02: D-0021 (panel: four paid models, with `perplexity/pplx-decider-v1.2` replacing the free model), D-0022 (quote fills, submit at bar close + 1.5 s) and D-0023 (execution-feed rule). D-0022 supersedes the contract's bar-fill wording.

**Revision 6** closes the two round-5 blockers:

- **Monotonic freezes.** §4.1 now has a single freeze rule: `Φ_m` = the minimum over the effective times of all freeze events, whatever their source. A later or deferred freeze never overwrites or moves an earlier one that has already taken effect. A deferred freeze is discarded if the model is already frozen when its time arrives. Copy cutoffs and the random baseline's (B2) candidate set depend only on `Φ_m`. Fixture 22 covers this.
- **Acyclic manifest.** §6.2 states the dependency order `M0 → M2 → readiness evaluations → S*`. M2 records only M0's hash and never waits on M1. M1 depends only on M0, and its deadline seal is calendar-based (the close of session 60), with no readiness evaluation, download or M2 needed. So it applies even when an earlier trigger session already fixed the sample. Fixtures 23 and 24 cover M2 before M1, and a sample fixed at session 40 with M1 still pending at session 60.

§4.1 (the event procedure) remains the single normative source. Revision 5 fixes round-4 findings R4-1 to R4-3 inside §4.1 and extends its generated-fixture list (items 14–21) instead of adding separate prose rules.

- **R4-1, snapshot quote and close valuation.**
  - Each case stores its **snapshot quote `Q_i`**: the last valid IEX quote stamped at or before `τ` and received by `κ`. `Q_i` is the only source of the limit price, size, spread feature and distance `D` (§1.7, §2, §4.1 steps 6–7, §4.2).
  - A position never closed by a fill gets an **imputed close valuation**: the lowest bid among its fill quote, which is always present even if stamped before the fill, and every valid later update. This is explicitly not a fill, and is flagged `imputed`.
  - Simulation runs over every session before any exclusion. Exclusions only remove days from the statistics.
  - Costs are attributed once, in §4.3: spread from the fill and exit-reference quotes, fees, and a separate imputation gap. A3″ and A6 are re-derived.
- **R4-2, late replies.** One policy, applied before any identity effect (§4.1 step 1):
  - Eligibility is decided first: sent by `κ + 100 ms`, received by `σ`, latency at most 1,000 ms.
  - Every received body is classified as identity telemetry.
  - An ineligible reply never trades. If it shows an identity mismatch, the freeze is **deferred to the next snapshot**, so it affects only later cases.
  - An eligible mismatch freezes at receipt.
  - Historical news calls are independent (no simulated queue): `u` = arrival + that call's latency.
- **R4-3, sequencing.**
  - **M1** can end with terminal "not computable" records. It is sealed at the earliest of completion, the session-60 evaluation, or M0 when news entitlement is `no`.
  - **M2 (CAT rate)** now locks fees before **any** readiness evaluation. Evaluations run strictly in session order, re-simulating from scratch, so a late M2 gives the same counts.
  - A shadow session's download is resolved when complete, or after 5 more sessions of retries, after which it is excluded.
  - The trigger session `S*` fixes the sample regardless of when M1 arrives.
  - `D60` is a calendar session (shadow, outage or not) and becomes `S*` if nothing triggered earlier.
  - §6.2 separates the simulator's internal P&L (needed for the loss halt) from exposure: before the run, only counts, statuses and coverage are written or shown.
- **D-0023 text** (plan "`EXEC_FEED` rule") now matches the executive's fix to `scripts/probe-quote-feeds` (077b3b4): `Z`-only timestamps, impossible dates malformed, **both window ends inclusive**, and **exact** nanosecond comparison as fixed-width strings, never floats.

Confidence: high that each event, reply and sequencing state now has one outcome under §4.1, §6.2 and §7.6. Medium on the volume, timeline and cost assumptions.

**Founder acceptance (2026-12-03).** The founder accepted all 18 defaults under Proposals unchanged, recorded as D-0025 (PR #6). The decisions this plan depends on are therefore D-0021 (panel), D-0022 (quote fills), D-0023 (execution-feed rule) and D-0025 (the 18 defaults), in addition to the decisions quoted in the contract. The review closed with pass-with-notes in round 6; both editorial notes are applied.

## Acceptance criteria

1. **Complete and reproducible.** Met. §4.1 is normative, with 21 required generated fixtures, and Appendix A steps through it with step numbers.
2. **Facts sourced or marked unverified.** Met. §11 and §4.3. Endpoint listing verified; `provider.only` support for Decisions is unverified.
3. **Decisions respected.** Met. D-0021, D-0022 and D-0023 are cited and applied.
4. **No window data.** Met. Appendix A and the test fixtures are invented.
5. **Founder choices with recommendation, alternatives and tradeoff.** Met; see Proposals.
6. **Lint and ci-local pass.** Met. `ci-local` also runs `scripts/probe-quote-feeds.test.sh` and shellchecks the script.

## How to verify

```bash
cd .worktrees/T-0001
scripts/work-check lint
scripts/ci-local
bash scripts/probe-quote-feeds.test.sh     # offline, synthetic
```

Step through Appendix A against §4.1 by hand. Recompute §8.4 and §7.7.

## Founder actions

Use **paper** keys. Every probe prints only status codes, counts and timestamps, and uses private scratch under `$TMPDIR/trade-bot-5000/T-0001/`, removed on exit. There is no OpenRouter spend. Dates are pre-window.

1. **News history and pairs per symbol** (plan §11, items 2–3):
   ```bash
   bash <<'EOF'
   set -u; : "${TMPDIR:?set TMPDIR}"; mkdir -p "$TMPDIR/trade-bot-5000/T-0001" || exit 2
   d=$(mktemp -d "$TMPDIR/trade-bot-5000/T-0001/news.XXXXXX") || exit 2; trap 'chmod -R u+rwx "$d"; rm -rf "$d"' EXIT
   for s in SPY QQQ AAPL MSFT NVDA AMZN META GOOGL TSLA AMD; do
     n=0; tok=""; code=200
     while :; do
       code=$(printf 'header = "APCA-API-KEY-ID: %s"\nheader = "APCA-API-SECRET-KEY: %s"\n' "$APCA_API_KEY_ID" "$APCA_API_SECRET_KEY" |
         curl -sS -K - -o "$d/r.json" -w '%{http_code}' \
         "https://data.alpaca.markets/v1beta1/news?symbols=$s&start=2026-10-01T00:00:00Z&end=2026-11-01T00:00:00Z&limit=50${tok:+&page_token=$tok}") || code=error
       [ "$code" = 200 ] || break
       c=$(jq -e '.news | length' "$d/r.json") || { code=malformed; break; }
       n=$((n + c)); tok=$(jq -r '.next_page_token // empty' "$d/r.json"); [ -z "$tok" ] && break
     done
     echo "$s HTTP $code articles_oct2026=$n"
   done
   EOF
   ```
   Entitled requires HTTP 200 and at least one article. Counts divided by 22 sessions estimate pairs per session.
2. **Real-time news entitlement:** run during a regular session for 30 minutes. It prints message types only:
   ```bash
   (sleep 1; echo '{"action":"auth","key":"'"$APCA_API_KEY_ID"'","secret":"'"$APCA_API_SECRET_KEY"'"}'; sleep 2; echo '{"action":"subscribe","news":["*"]}'; sleep 1800) \
     | websocat wss://stream.data.alpaca.markets/v1beta1/news | jq -r '.[] | .T' | sort | uniq -c
   ```
   `yes` needs probe 1 entitled **and** `subscription` plus at least one `n` here. An `error` from either means `no`. Zero `n` messages is inconclusive: rerun on another session. M0, and therefore shadow mode, waits for `yes` or `no` (plan §11, item 2).
3. **PDT on paper:** ask Alpaca support in writing. Not a gate.
4. **Execution-feed probe (D-0023), before any window download or shadow snapshot:**
   ```bash
   scripts/probe-quote-feeds
   ```
   It prints three lines: one per feed, then the outcome. Exit 0 with `outcome: EXEC_FEED = sip` means `sip`; anything else means `iex`. Success means, for both feeds, every page HTTP 200 and well-formed; `Z` timestamps inside the window, both ends inclusive, compared exactly to the nanosecond; at least one valid quote; first valid quote at or before 13:31:00.000000000Z and last at or after 19:59:00.000000000Z, both inclusive. Paste the three lines into D-0023 and the outcome into M0.
5. **CAT rate (M2):** record the equity per-share CAT rate from https://files.alpaca.markets/disclosures/library/BrokFeeSched.pdf.
6. **Publishing permission:** ask Alpaca in writing whether aggregate statistics (mean profit per trade in bps, trade counts, p-values, verdicts) from a personal paper-trading research project may be published, with no prices, quotes, timestamps or headlines.

## Limitations and follow-ups

- Whether the Decisions API honors `provider.only` is unverified; the identity check catches it if not.
- Identity checks cannot detect a model change that keeps the same `model` and `provider` strings.
- B4-news may be biased in an unknown direction by the models' knowledge of pre-release news.
- The stopping time depends on fills, so it is not fully independent of prices; no P&L is read before the run.
- The power figures are illustrative: one comparison, about 460 trades.
- Volume, token, headline and news-share figures are assumptions; the token gate stops spend.
- T-0002 must implement §4.1 and the fixture list in it, and test against Appendix A.

## Proposals

Remaining founder choices. Each has a default in the plan, and merging unchanged accepts them. D-0021 to D-0023 are decided and not listed.

1. **Stop and target.**
   - *Recommendation:* symmetric bracket at `max(1.5 × trailing 5-minute volatility, 2 × IEX spread, $0.02)`.
   - *Alternative:* 1.0×.
   - *Tradeoff:* under an idealized random walk about 73% of trades end at the 5-minute time exit, so the test mostly measures the model's question. A tighter bracket tests bracket placement instead.
2. **Thresholds.**
   - *Recommendation:* top `q = 1%` of calibration scores, with the tie and degenerate rules.
   - *Alternative:* the threshold that maximizes calibration P&L.
   - *Tradeoff:* the recommended rule can't be fitted to returns, but its trade rate may drift. The alternative overfits 21 days.
3. **Window start.**
   - *Recommendation:* 2026-11-17.
   - *Alternative:* include the 11 decisions per symbol on 2026-11-16 after the release.
   - *Tradeoff:* the alternative only adds a partial day to the replay sensitivity.
4. **Shadow-only primary sample.**
   - *Recommendation:* as written.
   - *Alternative:* pool replay into the primary sample.
   - *Tradeoff:* replay uses final bars, which may include corrections the live bot never saw. The news variants need shadow time anyway, so the run date is unchanged.
5. **Corrected vs uncorrected gate for paper orders.**
   - *Recommendation:* Holm-corrected over 32.
   - *Alternative:* uncorrected.
   - *Tradeoff:* uncorrected, a lucky pass among 8 strategies is far more likely than 5%. Corrected needs a larger edge (illustratively 6.3 vs 4.1 bps).
6. **Run timing.**
   - *Recommendation:* 300 trades and 20 sample days, with a deadline at session 60 (2027-02-12).
   - *Alternative:* trades only, and no deadline.
   - *Tradeoff:* the day-level bootstrap needs enough days; without a deadline the test can wait forever.
7. **Budget sequencing.**
   - *Recommendation:* B4-news training headlines on 2027-01-01 to 2027-01-04, giving December $11.43 and January $8.22.
   - *Alternative:* everything in December ($13.30).
   - *Tradeoff:* the alternative leaves $1.70 of headroom against estimate error.
8. **Fees.**
   - *Recommendation:* charge the regular TAF during the pause, and CAT on both sides, with the run gated on the CAT rate.
   - *Alternative:* actual paused TAF and sells only.
   - *Tradeoff:* the recommendation is pessimistic by about 0.04 bps.
9. **B1 as an exposure-matched benchmark.**
   - *Alternative:* a simulated buy-and-hold account at 2% per symbol in at most 5 symbols.
   - *Tradeoff:* the alternative obeys D-0006 literally, but at several times the model's exposure, so it mostly measures market direction.
10. **B2 with exact durations, no bracket and no halt.**
    - *Alternative:* random entries through the full simulator.
    - *Tradeoff:* the alternative cannot match count and duration as D-0001 requires.
11. **Fixed $100,000 daily equity with exposure at cost.**
    - *Alternative:* equity marked to market and compounding across days.
    - *Tradeoff:* fixed equity keeps every day's P&L on the same scale for the day-level bootstrap. Compounding is closer to a real account but makes later days count more.
12. **120 s historical news delay** (calibration and B4-news training only).
    - *Alternative:* a longer delay, such as 600 s, or exact `updated_at`.
    - *Tradeoff:* a longer delay drops some real information from B4-news training; a shorter one credits news earlier than the bot could have had it. Neither affects evaluation outcomes.
13. **With-news question only on news bars.**
    - *Alternative:* send it on every bar.
    - *Tradeoff:* sending it on every bar costs 54% more price calls (2.0 vs 1.3 per case) and lets the model react to an empty news block.
14. **B3 without a news variant.**
    - *Alternative:* a news-gated momentum rule.
    - *Tradeoff:* the alternative means inventing a rule D-0001 didn't ask for.
15. **No decisions in the first 30 or last 11 minutes.**
    - *Alternative:* shorter volatility lookbacks to start earlier.
    - *Tradeoff:* earlier decisions rest on noisier volatility, and later ones can't finish a 5-minute trade before flat time.
16. **Any identity mismatch freezes the model.**
    - *Alternative:* tolerate isolated mismatches.
    - *Tradeoff:* tolerating them risks mixing builds under one threshold; D-0004 treats a change as an alert.
17. **A sample day needs at least 50% support and 95% execution coverage.**
    - *Alternative:* lower bars.
    - *Tradeoff:* lower bars keep more days but let outage days distort the daily statistic.
18. **Publication.**
    - *Recommendation:* commit nothing derived from the run until Alpaca's written permission is recorded.
    - *Alternative:* commit verdict lines only.
    - *Tradeoff:* the recommendation delays public results; the alternative risks a terms breach in a public repository.
