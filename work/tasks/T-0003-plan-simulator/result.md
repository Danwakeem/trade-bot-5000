---
task: T-0003
author: worker
---

## Summary

The pre-registered plan's simulator is implemented offline in new modules. It has no CLI and
no data wiring.

**Not everything reproduces.** One Appendix A example is untested (A2), and two of the plan's
stated numbers cannot be reproduced (A6, A10). The plan and the code were not adjusted to hide
this; see "Findings for the executive".

Files:

- new in `src/tradebot/`:
  - `simulator.py`: §4.1, plus §4.2 distances and §4.3 attribution
  - `strategies.py`: decision models, B3, §6.1 threshold rule, B2
  - `costs.py`: §4.3 fees
  - `sessions.py`: timeline, integer nanoseconds
  - `support.py`: `Q_i`, §1.7 support, coverage, sample day
  - `schedule.py`: §6.2 M1 sealing and §7.6 stopping, needed by fixtures 18–24
- `decision.py`: only the `PINNED_MODELS` constant (D-0021)
- `broker.py`, `engine.py`, `cli.py`: marked as not part of the plan (§4.5); `cli.py` prints one note
- tests: `sim_helpers.py`, `test_sim_fixtures.py`, `test_sim_appendix.py`, `test_sim_properties.py`
- `pyproject.toml`, `uv.lock`: `numpy>=2` (the plan names NumPy's generator)
- `README.md`

## Acceptance criteria

1. **Tests and CI.** `uv run pytest`: `281 passed, 1 skipped, 2 xfailed`. `scripts/ci-local`
   passes locally; the GitHub check is on the PR.
2. **Fixtures and examples. Met except as listed.**
   - Fixtures 1–24 are `test_fixture_NN_*`. Fixtures 12–14 test the `support.py` functions (plus
     the simulator for 13 and 14). Fixtures 18–21, 23 and 24 test the `schedule.py` rules; only
     18 takes its counts from a real simulation.
   - A1, A3, A3′, A3″, A4, A5, A7, A8, A9 pass with the plan's numbers.
   - **A2: skipped** (§2.1–2.2 news features belong to T-0004).
   - **A6:** passes with a corrected fill quote; the stated one is a strict xfail.
   - **A10:** passes with 1,400; the stated 1,340 is a strict xfail.
   - **A11:** arithmetic checked in the test only; §7 statistics are a non-goal.
3. **Property tests** (`test_no_fill_or_exit_uses_an_earlier_or_unquoted_price`, 60 seeded
   streams): every fill and exit quote is a real, valid update; exit price is that quote's bid,
   or `T` with `bid ≥ T`; imputed exits are flagged and equal the lowest candidate bid. **One
   exception the plan requires:** step 7.4 may fill at `σ` on the quote in force, stamped before
   `σ` (fixture 16), and that same quote may then value the exit. The test allows exactly that.
4. **D-0006 and the halt:** limits checked after every timestamp over 20 streams; halt boundary
   (−999.99 / −1000.00), daily reset, cancel and close on halt, check on an exit between `τ`s,
   flat time (`test_sim_properties.py`, fixtures 7, 8, A5, A8).
5. **B2:** reproducible from the seed, matches count and exact durations (to the ns), discards,
   cutoff and flat limits, trade order independent of input order.
6. **Panel:** `PINNED_MODELS` matches D-0021 in panel order; no `:free` model.
7. `scripts/work-check lint` passes.

## How to verify

```bash
uv run pytest
uv run pytest tests/test_sim_fixtures.py tests/test_sim_appendix.py -rsx -v
scripts/work-check lint
scripts/ci-local
```

## Founder actions

none

## Limitations and follow-ups

- Inputs are `Case`, `Answer` (already classified per §3.3) and `Tick` objects. Nothing builds
  them from recorded data yet. T-0004's classifier, identity check, features and news-bar flag
  have to supply them: `Case.vol_1m_bps`, `ret_15m_bps`, `news_bar`, `quote`; `Answer.sent`,
  `received`, `order`, `kind`, `score`.
- `support.snapshot_quote`, `decidable` and `news_covered` may duplicate logic in T-0004's
  runner. They should be reconciled after both merge.
- A2 needs a test against T-0004's news features once merged.
- §3.4 "mismatch before the first shadow snapshot means not tested" is left to the caller
  (pass `models={m: "not tested"}`); the simulator itself freezes at the mismatch.
- §6.1's 1,000-valid-score minimum is not in `choose_threshold` (calibration, T-0005).
- B1 and B4 are not implemented.
- `engine.py`/`broker.py` still drive `tradebot replay`. Retiring them is a follow-up.
- Pure Python; ticks are held in memory. Not yet measured on full SIP quote volumes.
- Merge risk with T-0004: `pyproject.toml`/`uv.lock` (numpy), `README.md`, `PINNED_MODELS`.

## Proposals

### Findings for the executive: the plan's numbers

- **A6** says a position filled at 50.00 has a fill quote with bid 50.02. The fill price is that
  quote's ask, so the quote is crossed, invalid by §0 and skipped by step 2a. Every other A6
  number reproduces with fill quote 49.98 / 50.00.
- **A10** says 1,340 of 3,490 cases are in support after an outage from 10:01 to 13:30. The
  procedure gives 1,400 (1,390 if not back until after `κ` of 13:30:00), or 800 if the news
  condition's 60-minute lookback also applies after the reconnect. The conclusion (session
  excluded) holds in every reading.

### Findings: where the plan is silent or ambiguous

The first needs a decision before the run; the code takes no default.

- **B2 replicate numbering:** `default_rng(20261202 + r)` does not say whether `r` starts at 0
  or 1. `run_b2(first_replicate=...)` is required.

The rest I had to read one way to implement the procedure. Please confirm or send back:

- Step 4 "any exit happened at `x`": read as an exit of that account (strategy in that copy),
  since accounts are independent. A broader reading could halt at different times.
- Step 4 "`x` is some `τ_i`": every bar's `τ_i`, including after the last decision. A deferred
  freeze's "first snapshot time `κ_j`": eligible bars only, where cases exist.
- An imputed close valuation is charged sell fees like any other closed trade.
- Cent rounding of `S`, `T` and daily fees first rounds to 1e-6 cent, so float64 noise cannot
  move a cent. A tied threshold comparison uses `math.isclose`.

### Findings: the contract

- The contract asks for `PINNED_MODELS`, which lives in `decision.py`, a file it also assigns
  to T-0004. I changed that one constant and nothing else.
- Criterion 2 includes fixtures 18–24 and A11, while non-goals exclude readiness evaluation,
  M0–M2 and statistics. I implemented only the pure sealing and stopping rules, no statistics.
- Criterion 3's wording ("no fill or exit uses a quote stamped before submission") conflicts
  with §4.1 step 7.4. I followed the plan.
