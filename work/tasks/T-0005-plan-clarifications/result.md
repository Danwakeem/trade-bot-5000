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

## Acceptance criteria

1. **One rule per item, other sections consistent.** Met: C1–C7. I grepped for every other statement of the same rule ("next snapshot", "any exit", "float64", replicate seeding) and pointed it at the rule: §0, §3.4 mismatch timing, the §4.1 freeze rule, step 1, step 3c, step 4, "Settled by this procedure", §1.5, §5.1, §5.3 and §6.1.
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

- **§12 vs D-0024 (founder awareness, no change made).** §12 says each new plan version needs "its own founder merge". D-0024, which is later, says agents merge every PR once CI and the reviewer pass, and the contract follows D-0024. I did not edit §12. Recommendation: the founder confirms that an agent merge of v1.1 counts as its pre-registration, or asks for §12 to be reworded to match D-0024 in a later version.
- No item required changing a founder-set value, so there are no value-change proposals.
