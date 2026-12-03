---
task: T-0005
author: architect
---

## Summary

`docs/research/edge-test-plan.md` is now version 1.1. It adds seven normative rules (C1–C7) at the end of §4.1 and seven fixtures (25–31) to §4.1's required-fixture list. It also corrects Appendix A6 and A10, points §0, §1.5, §3.4, §5.1, §5.3 and §6.1 at the new rules, and adds a version history. No founder-set value changed. When this task started there was no evaluation-window data, shadow snapshot or result in the repository, and none was looked at.

Rule per item:

1. **B2 numbering (C1):** `r = 1…10,000`, with no replicate 0. Seeds run from 20261203 to 20271202, so none collides with the §7.3 bootstrap seed 20261202. A discarded replicate still uses up its `r`. Trying stops at 1,000 accepted or `r = 10,000`. This matches A7's "Replicate 1".
2. **Daily-loss check (C2, step 4):** checked per account (each strategy in each copy). It runs at the `τ` of every bar of the session (09:31 to 16:00, or 13:00 on a half session), whether or not the bar is eligible or has a snapshot. It also runs at any `x` where that account had an exit. Inputs are exact realized P&L and unrounded accrued fees. The mark is the fresh bid of `q_X(x)`, otherwise `min(S, bid of q_X(x))`. The test is `≤ −1,000.00`, exact.
3. **Deferred freeze (C3):** it takes effect at the next *scheduled eligible* `κ`, whether or not a snapshot record is written. That time depends only on the calendar and the receipt time.
4. **Imputed close fees (C4):** the sell-side SEC fee on `N ×` valuation price, plus TAF and CAT on `N` shares. They go into the day's fee sum before rounding.
5. **Numerics (C5):** money is `Decimal` at precision 50. Rounding happens only at three points: `S` toward −∞ and `T` toward +∞ from the full-precision `D`, the daily fee sum toward +∞ (per B2 replicate), and the existing §2 feature rounding. All comparisons are exact. The §6.1 comparator is chosen exactly with `Fraction` via `max(x, 1/x)`. Scores are float64, and statistics are float64 after the daily P&L is computed.
6. **Editorial (C6, A6, A10):** execution quotes use exchange `t` only, and the receipt rule applies only to features and `Q_i`. A6's fill quote is now bid 49.98 / ask 50.00 (it was crossed). A10 now reads 1,400 of 3,490, or 1,390 if the 13:30 snapshot is also missed. With news entitlement `yes` and the stream back at 13:30 it reads 800. Its assumptions are now stated.
7. **Replay composition (C7):** replay simulates only the 4 no-news strategies, their B1 and B2, B3 and B4-no-news. News strategies are absent; they are not approximated with no-news scores. Asking for one fails closed (fixture 31).

### Round 2 (after the first review failed)

1. **C7, calibration of news strategies:** a news strategy's score is defined only where news features exist. On a news bar it is the valid with-news `P(up)`, otherwise there is no score. On a non-news bar it is the same model's no-news `P(up)`, and that is the strategy's definition, not a stand-in. Calibration builds news features from §2.2's history judgments and applies the same rule. If entitlement is `no`, the news strategies are not tested. Replay has no news strategies.
2. **C5, types:** these are `Decimal`: every API price, size and volume, plus `N`, `L`, `P_e`, exposure, `D`, `S`, `T`, P&L, fees, B1 and B2. These are float64: features, scores, `θ` and statistics. Prices and sizes are parsed from JSON text straight into `Decimal` and stored losslessly (text or `DECIMAL`); a float path is a defect. Inexact `+ − ×` fails closed. §0 is updated to match.
3. **§9 vs C3:** §9 now says an eligible mismatch freezes at receipt and an ineligible one at the next scheduled eligible `κ`. Every other mention already agreed.
4. **Fixture 25:** now a full trace from the session start: B's earlier trade, per-second quotes at 49.99/50.00, fills at `σ = 15:46:01.500`, and `vol_1m_bps = 357.7`, giving `D = 5.99881…`, `S = 44.00` and `T = 56.00`. The checks at 15:47–15:50 give A −2.00 and B −1.59997088, so neither halts. The update at 15:50:58 has no check, and only the 15:51:00 check can halt.
5. **Step 1.1 causality:** a price response is eligible only if all of these hold:
   - it has a snapshot record (in replay, a dispatched case);
   - it answers a call that step 6 dispatched at `κ`;
   - it was sent with `κ ≤ e ≤ κ + 100 ms`;
   - it was received with `κ < r ≤ σ`;
   - `e ≤ r` and `r − e ≤ 1,000 ms`.

   Step 1 runs before step 6, so a receipt at exactly `κ` is ineligible. It also runs before step 7, so a receipt at exactly `σ` counts. Headline responses keep only the latency bound. Ineligible responses are still classified and keep their identity side effect. This matches the T-0003 code. Fixture 32 covers it.

### T-0004 rows (C8)

1. `news_minutes_since_material` with no material judgment is 60.
2. Symbol order is ascending code points (alphabetical).
3. Sanitizing, in order:
   - remove `<[^<>]*>` in one pass;
   - turn `isspace()` characters into spaces;
   - drop the other category-C characters;
   - leave entities as they are;
   - collapse with `" ".join(split())`;
   - keep the first 300 code points.
4. `updatedBars` is not subscribed; the first received version of a bar is the one used.
5. Support is decided at `κ` (round 3). The record's commit must return before `σ`, or the case is an outage for everyone.
6. A frozen model gets no more shadow headline calls, and its queue is dropped. The January training calls are unaffected.
7. A headline pair still unsent at exactly `r + 10 min` is dropped.
8. Duplicate JSON keys make a body unparsable, so it is class 1.
9. The client aborts a call after 1,000 ms. A body received at ≤ 1,000 ms is processed; a slower one is a timeout with no telemetry.
10. Smoke runs use pre-window dates only, even with M0.


### Round 3 (after the second review failed)

1. **C5 arithmetic:** prices, money, `L`, `P_e`, `D`, `S`, `T`, fees and P&L are Decimal at precision 50, and share counts, sizes and volumes are `int`.
   - `D`'s volatility term is float64, `1.5 * (math.sqrt(5.0) * v / 10000.0) * float(P_e)`. It is converted once with `Decimal(repr(vt))`.
   - `N = int(Decimal("2000") // L)` is exact integer division and never exceeds the limit.
   - Any other inexact Decimal result is a defect and stops the run. The exceptions are the listed rounding points: the cent quantizes of `S` and `T`, the daily fee ceiling, the B1 and B2 divisions and `float()` for statistics.
   - (Round 3 also added a 20-digit / 10-decimal-place price limit. Round 4 removed it.)
   - I re-ran both fixtures with `decimal.Inexact` trapped outside the rounding points:
     - Fixture 28: `repr(vt) = "0.2500000025156"`, `P_e ∓ D = 41.3899999974844 / 41.8900000025156`, so `S = 41.38` and `T = 41.90`.
     - Fixture 25: `repr(vt) = "5.99881136663756"`, so `S = 44.00` and `T = 56.00`, with `N = 40` and `45`. B's fees are 0.049970880 and realized P&L is +0.400029120. The 15:47–15:50 checks give A −2.00 and B −1.599970880. At 15:51:00 A is −1000.00 and halts, and B is −999.999970880 and does not halt. No trap fired.
2. **Support timing (C8.5, §1.7):** support is (a) decidable and (c) news-covered, decided once at `κ_i` from data received by `κ_i`.
   - The snapshot write is a separate outage condition. It is fixed at `σ_i` before step 1. "Written" means the log commit returned, with the completion time stamped after the commit.
   - An outage case is excluded for everyone. "In support" for trading and counting means in support and not an outage.
   - Step 6 computes the snapshot, decides support, starts the write and dispatches without waiting for it. Step 7 skips outages.
   - §1.6, §1.7, step 1.1(a), C8.5, fixture 32 (a new late-commit bullet) and A10 agree.
3. **Code-status claims:** removed from the plan (C8's closing sentence) and from this file. Recorder alignment is tracked in T-0004.


### Round 4 (after the third review failed)

1. **B1 rounding region:** the whole B1 computation (§5.2: `A_{s,d}`, `b_1/a_0`, fees, daily P&L) is a listed rounding region. It runs at Decimal precision 50, half-even, with `Inexact` not trapped. Fees round up to the cent, and the daily P&L rounds half-even to the cent at the end. The example uses cent prices: `N = 40`, `P_e = 50.00`, `h = 300 s`, `H_d = 21,238.5 s`, `a_0 = 50.00`, `b_1 = 50.25`, CAT 0.
   - `A = 28.2505826682675330…`;
   - gross `0.1412529133413…`;
   - SEC `0.000584871813…` and TAF `0.000110177272…`, so fees round up to $0.01;
   - P&L `0.1312529…`, which rounds to **$0.13**. I computed it with Python `decimal` at precision 50.
2. **Precision limit:** removed, and §0's quote validity is unchanged.
   - Alpaca prices are normally ≤ 4 decimal places and < 10^6, so `+ − ×` fit in 50 digits.
   - If `Inexact` is raised outside the rounding points (feature rounding, the `D` conversion, the `S`/`T` cent roundings, the daily fee ceiling, the B1 region, the B2 mean, `float()` for statistics), the run stops with an error and is investigated. Nothing is dropped or changed.
   - (Round 4 also made a non-integer size stop the run. Round 5 replaced that.)
   - Fixtures 25 and 28 involve no inexact operation outside those points, as rechecked in round 3, so they are unchanged.
3. **Outage timing:** only the commit's return stamp (monotonic, on the bot-clock timeline) decides an outage, by `stamp < σ_i`.
   - The completion entry only records the stamp and may arrive after `σ_i`.
   - (Round 4 let live mode decide from its in-process record. Round 5 replaced that.)
   - §1.6, §1.7, step 1.1(a), step 6 and C8.5 match.
   - Fixture 32 adds the case where the commit returns at 10:15:01.499 and the entry is written at 10:15:01.700: not an outage, and the trade proceeds.


### Round 5 (after the fourth review failed)

1. **Sizes by value:** sizes and volumes are parsed from JSON text to Decimal. A finite integer value `≥ 0` becomes an `int`, so `125`, `125.0` and `1.25e2` all give 125. Any other value invalidates only that record: a quote is skipped as under §0, and a bar counts as missing (§2). The run continues. Prices are unchanged.
2. **Outages from the persisted record:** every simulation, readiness evaluation and the final run decides outage status from the persisted completion entry alone. A case is not an outage if and only if the entry exists, is readable and has a commit-return stamp `< σ_i`. A missing or unreadable entry means an outage. The recorder's in-process view at `σ_i` is for logging only.
   - §1.6, §1.7, step 1.1(a), step 6 and C8.5 match.
   - Fixture 32 now has three commit cases: stamp after `σ` is an outage; stamp before `σ` with the entry persisted after `σ` is not; stamp before `σ` with the entry lost is an outage.


### Round 6 (after the fifth review failed)

1. **Sealed completion log:** each shadow session's completion log is sealed once, by the after-close job, after the close and before the execution download starts. The log's content hash goes into the session's coverage record.
   - Readiness evaluations and the final run read only the sealed log, verified against that hash. An entry written after the seal does not exist for any evaluation.
   - A seal that fails is retried on the download's schedule (once after each of the next 5 closes). A session that is still unsealed, or whose hash mismatches, is excluded like an incomplete download.
   - §1.7, §6.2 (dependency order), §7.6 (rule 3 and the evaluation paragraph) and C8.5 match.
   - Fixture 32 adds the after-seal case: an entry flushed after the seal is ignored by both readiness and the run, so the case is an outage and a session at 1,744 supported cases stays at 1,744.


### Round 7 (after the sixth review failed)

1. **Permanent seal failure:** after the last seal retry (one after each of the next 5 closes), a terminal "unsealable" record is written. The session is excluded for every strategy and still counts toward `D60`. Readiness evaluations move on in order and never wait on it again (§1.7, §7.6 rule 3, §6.2, C8.5).
2. **Hash mismatch:** every readiness evaluation and the final run verify sealed-log hashes first.
   - A mismatch at a readiness evaluation (before `S*`) excludes the session.
   - At the final run, any mismatch in the fixed sample stops the run with "integrity failure", before anything is computed. There are no p-values and no strategy passes. The sample is never recomputed or re-chosen. A mismatch arising after `S*` is handled only by this rule.
   - §7.6, §6.2, §1.7, §10 (report line) and C8.5 match.
3. **Fixtures:** fixture 32 adds an unsealable session (excluded, counts toward `D60`, no waiting) and a hash mismatch (excluded if found at readiness; integrity failure if first found at the run).

## Acceptance criteria

1. **One rule per item, other sections consistent.** Met: C1–C8 (C8 covers the ten T-0004 rows added by the executive in round 2). I grepped for every other statement of the same rule ("next snapshot", "any exit", "float64", replicate seeding) and pointed it at the rule: §0, §3.4 mismatch timing, the §4.1 freeze rule, step 1, step 3c, step 4, "Settled by this procedure", §1.5, §5.1, §5.3 and §6.1.
2. **Fixtures for items 2–5 with exact outcomes.** Met: 25 (halt scope and boundary), 26 (deferred freeze), 27 (imputed fees), 28 (bracket rounding), 29 (fee rounding), 30 (comparator, strict and exact-tie cases), plus 31 (replay, item 7). I computed every number with Python `decimal` and `fractions` (precision 50), not by hand:
   - Fixture 25: A `5 × 40 × (45 − 50) = −1,000.00`, so it halts. B `0.45 − (1,999.80 × 0.0000206 + 45 × 0.000195) − 1,000.40 = 0.45 − 0.04997088 − 1,000.40 = −999.99997088`, so it does not halt.
   - Fixture 28: `1.5 × sqrt(5) × 17.9 / 1e4 × 41.64 = 0.25000000251559998…`, so `S = 41.38` and `T = 41.90`.
   - Fixture 29: `46 × 43.30 × 0.0000206 + 46 × 0.000195 = 0.04103108 + 0.00897 = 0.05000108`, which rounds up to $0.06.
   - Fixture 30: `880,100 × 300 = 264,030,000 < 16,249² = 264,030,001`, so the comparator is `≥`. In the tie case `x = 10` and `y = 0.1`, so the comparator is `>`.
3. **A6 and A10 re-derived under §4.1.**
   - A6: fill at 50.00 on 49.98/50.00 (step 2d, `ask ≤ L = 50.00`, `N = 40`). Updates follow at 49.97/49.99 and 50.01/50.03, both inside `S = 49.90` and `T = 50.10`. Step 3a fires at 15:52:10 with the last quote 7 s old (not fresh). Step 3b keeps `time`. In step 3c the candidate bids are {49.98, 49.97, 50.01}, so the minimum is 49.97, from the 15:49:30 quote. Spread parts are 0.01 at entry and 0.01 at exit. The imputation gap is `50.02 − 49.98 = +0.04`. Fees are `0.04117528 + 0.0078`, which round up to 0.05, so day P&L is −1.25.
   - A10: 349 eligible minutes split into 209 (10:01 to 13:29) and 140 (13:30 to 15:49). That gives 1,400, or 1,390 without the 13:30 snapshot. In the news variant (c) first holds at 14:30, giving 80 × 10 = 800. All are below 1,745. This agrees with the T-0003 reviewer's independent figures.
4. **Version history.** Met: the "Version history" section at the end of the plan.
5. **No founder value changed.** Met. The diff touches no D-0021 to D-0023 parameter, and none of the 18 D-0025 defaults (thresholds, `q`, bracket formula, limits, sample minimums, deadline, seeds, `E`, fee rates, coverage rules). C4 and C5 interpret the existing "fees per sell" and "rounded down/up to the cent" text. They add no tolerance.
6. **Checks.** `scripts/work-check lint` and `scripts/ci-local`: results are in the PR description and below.

## How to verify

```sh
git diff origin/main -- docs/research/edge-test-plan.md
scripts/work-check lint
scripts/ci-local
python3 -c "from decimal import *; getcontext().prec=50; print(Decimal('1.5')*(Decimal(5).sqrt()*Decimal('17.9')/10000)*Decimal('41.64'))"
```

## Founder actions

none

## Limitations and follow-ups

- T-0003 must adopt C1–C7 and fixtures 25–31. In particular it must remove the halt epsilon and the pre-rounding in `costs.py`, use exact comparator selection, and fail closed on replay news strategies.
- A2's real fixture still belongs to T-0004 (no plan change).
- Two choices are clarifications, not literal readings, and the reviewer should check them:
  - **C4 (charge fees on an imputed close).** The alternative is to charge none, because "not a fill". I chose to charge them because omitting them would make imputed closes cheaper than real exits and bias toward strategies that leave positions open into the close.
  - **C3 (scheduled, not written, snapshot).** The alternative is the next written snapshot. That would let bot uptime move a cutoff, so I rejected it.

## Proposals

none. No item required changing a founder-set value. §12 was updated to match D-0024 on the executive's instruction: a new version is merged by its assignee after CI and an independent review pass, and its merge commit is the pre-registration. The fresh-data rule for changes made after any result has been seen is unchanged.
