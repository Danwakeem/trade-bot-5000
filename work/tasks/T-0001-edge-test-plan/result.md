---
task: T-0001
author: architect
---

## Summary

`docs/research/edge-test-plan.md` (version 1, revision 4) is the pre-registered plan for the net-edge test. It implements the founder decisions of 2026-12-02: D-0021 (panel: four paid models, with `perplexity/pplx-decider-v1.2` replacing the free model), D-0022 (quote fills, submit at bar close + 1.5 s) and D-0023 (execution-feed rule). D-0022 supersedes the contract's "fills from 1-minute bars" wording; the reviewer confirmed no separate scope exception is needed.

Revision 4 fixes round-3 findings R3-1 to R3-5. Findings 1 to 3 belonged to the same class as earlier rounds: prose event rules that allowed two readings. The fix is structural. **§4.1 is now a single numbered event procedure and the only normative source**, and the header says so. Other sections only summarize it.

- **R3-1, simulator** (§4.1, transition table):
  - Each quote update at a timestamp is its own sub-step, in API order, so same-timestamp quotes give exactly one fill outcome (Appendix A3″).
  - Positions in the closing state exit on the next valid update, and the first closing reason wins.
  - A position with no quote until the close is booked at the **lowest bid actually quoted** between fill and close and flagged unexecutable, never at an unquoted price (A6).
  - Execution coverage is strengthened: at each decision minute, 95% of quotes must be fresh, plus a fresh quote at flat time.
  - §4.1 also lists the synthetic fixtures the harness must generate (T-0002).
- **R3-2, snapshot and dispatch** (§0, §1.6–1.7, §4.1 steps 1 and 6):
  - A bar or quote received exactly at the snapshot time counts.
  - Answers must arrive by the submission time and within 1,000 ms of being sent, so the `σ + 50 ms` fixture is now ignored (A9).
  - **One rule:** support depends only on the snapshot record, decidability and news coverage, never on a model's call. Unsent, late and failed calls are always model-local; a bot outage removes the case for everyone.
  - "Connected" means from the subscription acknowledgement until the socket closes or the stream sends an error. The news queue is cleared at the close.
  - The plan no longer claims that separate connection pools guarantee latency.
- **R3-3, identity** (§3.3–3.4, §4.1 step 1):
  - The public endpoint listing (verified for two models: `tag` and `provider_name`) is parsed with a fixed pin rule: the tag matching the model's author, else the first entry.
  - Responses fall into three classes. A malformed body is a failure, never an identity change.
  - The freeze time is the **receipt time** of the first mismatching response. Status at dispatch is never revised, so a freeze can't retroactively change which models were active for an earlier case (A9).
  - The January training-headline batch and replay mismatches are mapped explicitly.
- **R3-4, replay and manifest:**
  - Replay now has its own support (decidability only, no news) and a simulated clock, so it produces a real, reported-only sample: 16 comparisons with their own Holm correction, deciding nothing.
  - The freeze manifest is an ordered, append-only sequence with hashes:
    - **M0** (before any window download or shadow snapshot): feed, panel, pins, identities, news entitlement, decision-strategy, B3 and B4-no-news thresholds and fits;
    - **M1** (B4-news, January);
    - **M2** (CAT rate).

    The plan states what blocks the run at each stage.
  - Failed or degenerate baseline thresholds make that baseline "not computable".
  - The B4-vs-B4 secondary comparisons use the model's freeze cutoff.
  - Statuses are settled at readiness checks that run after each session's execution data is downloaded.
  - 2027-01-05 is now called the "earliest qualifying full run".
- **R3-5, probe 4:** the probe is now a tested script, `probe-quote-feeds`, with `probe-quote-feeds.test.sh`.
  - It checks numeric finite prices, `0 < bid ≤ ask` and parsed in-window timestamps, and computes the earliest and latest valid quote explicitly.
  - It fails on a non-200 page, a malformed body, a missing page or a repeated page token.
  - It prints status codes, counts and timestamps only, and exits 0 only on success.
  - Scratch files go under `$TMPDIR/trade-bot-5000/T-0001/` (`TMPDIR` required) and are removed on exit.
  - The offline test covers 39 checks, all synthetic: non-numeric prices, missing fields, a non-200 page mid-stream, a malformed page, a missing page, a truncated session, a late start, an out-of-window timestamp, a repeated token, empty feeds, and a valid two-page case with no prices printed.
  - The news probe's inconclusive outcome now blocks M0 until it resolves to `yes` or `no`.

**Where the probe script lives (needs the executive).** The architect role may only edit `docs/research/`, `experiments/` and task files, and my attempt to create `scripts/probe-quote-feeds` was denied. I did not work around that. The script and its test are in `experiments/T-0001/`. They resolve paths relative to their own directory, so `git mv experiments/T-0001/probe-quote-feeds* scripts/` makes them work unchanged, and `ci-local` will then run the test and shellcheck them automatically. Until then `ci-local` does not run them. I ran both by hand: 39 checks pass, and shellcheck is clean.

Confidence: high that each event now has one outcome under §4.1. Medium on the volume, timeline and cost assumptions.

## Acceptance criteria

1. **Complete and reproducible.** Met. §4.1 is normative, and Appendix A steps through it with step numbers.
2. **Facts sourced or marked unverified.** Met. §11 and §4.3. Endpoint listing verified; `provider.only` support for Decisions is unverified.
3. **Decisions respected.** Met. D-0021, D-0022 and D-0023 are cited and applied.
4. **No window data.** Met. Appendix A and the test fixtures are invented.
5. **Founder choices with recommendation, alternatives and tradeoff.** Met; see Proposals.
6. **Lint and ci-local pass.** Met for the committed tree. The probe tests pass when run directly (see How to verify).

## How to verify

```bash
cd .worktrees/T-0001
scripts/work-check lint
scripts/ci-local
bash experiments/T-0001/probe-quote-feeds.test.sh     # 39 checks, offline
shellcheck experiments/T-0001/probe-quote-feeds experiments/T-0001/probe-quote-feeds.test.sh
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
4. **Execution-feed probe (D-0023), before any window download or shadow snapshot.** After the script moves to `scripts/`:
   ```bash
   scripts/probe-quote-feeds; echo "exit=$?"
   ```
   Until then, run `experiments/T-0001/probe-quote-feeds`. Exit 0 and `outcome: EXEC_FEED = sip` means `sip`; anything else means `iex`. Paste the three output lines and the outcome into D-0023, and the outcome into M0.
5. **CAT rate (M2):** record the equity per-share CAT rate from https://files.alpaca.markets/disclosures/library/BrokFeeSched.pdf.
6. **Publishing permission:** ask Alpaca in writing whether aggregate statistics (mean profit per trade in bps, trade counts, p-values, verdicts) from a personal paper-trading research project may be published, with no prices, quotes, timestamps or headlines.

## Limitations and follow-ups

- **Executive:** move `experiments/T-0001/probe-quote-feeds` and its `.test.sh` into `scripts/`. This could go in this PR, by a role allowed to edit `scripts/`, or in a follow-up. Moving them adds them to ci-local and shellcheck.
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
