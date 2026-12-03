---
task: T-0003
author: worker
---

## Summary

The edge-test plan's simulator is implemented offline in new modules, against **plan
version 1.1** (PR #11, branch `t-0005-plan-clarifications`, read at `598dbc3`; not merged
into this branch). It has no CLI and no data wiring. This branch's copy of the plan is still
v1.0, so PR #11 should merge for the tests' fixture numbers 25–32 to have their source.

Files:

- new in `src/tradebot/`:
  - `simulator.py`: §4.1 with rules C2–C7, §4.2 distances, §4.3 attribution
  - `strategies.py`: decision models, B3, §6.1 threshold rule, B2 (C1)
  - `costs.py`: exact money (C5) and §4.3 fees
  - `sessions.py`: timeline, integer nanoseconds
  - `support.py`: `Q_i`, §1.7 support, coverage, sample day
  - `schedule.py`: §6.2 M1 sealing and §7.6 stopping, needed by fixtures 18–24
- `decision.py`: only the `PINNED_MODELS` constant (D-0021)
- `broker.py`, `engine.py`, `cli.py`: marked as not part of the plan (§4.5)
- tests: `sim_helpers.py`, `test_sim_fixtures.py` (1–24), `test_sim_v11.py` (25–32),
  `test_sim_appendix.py`, `test_sim_properties.py`, `test_sim_boundaries.py`, `test_sim_types.py`
- `pyproject.toml`, `uv.lock`: `numpy>=2`; `README.md`

## Plan v1.1 adoption

All are fixed behaviour; the earlier `OpenReadings` and `first_replicate` parameters are gone.

- **C1:** B2 replicates `r = 1…10,000`, seed `20261202 + r`; a discarded one uses its `r`.
- **C2:** per account, at every bar's `τ` and its own exits; exact `<= -1000` with unrounded
  fees; mark `min(S, bid)` when stale.
- **C3:** deferred freeze at the next scheduled eligible `κ`, whatever was recorded.
- **C4:** an imputed close pays SEC, TAF and CAT on the valuation sale.
- **C5:** `Decimal`, 50 digits, half-even, set by the code itself (`costs.exact`), so a
  caller's context doesn't matter. Rounding only for `S`, `T` and the day's fees. Prices
  must be `Decimal`; floats are refused. Threshold shares are rationals.
- **C6:** execution quotes are ordered and aged by `t` only.
- **C7:** replay raises on any news strategy; `replay_copy` builds replay copies.
- A6 and A10 tests use v1.1's values; the ERRATUM markers and strict xfails are gone.

## Review round 4 (verdict: fail), two blockers fixed

1. **Orders are immutable.** `Position` is `frozen=True, slots=True`: setting or deleting any
   field raises, and there is no `__dict__`. A state change builds a new object through
   `Position.changed`, whose constructor re-validates every field, refuses changes to the
   order or to an established fact, and refuses a fill above the limit. `Account.positions`
   is a tuple; the simulator holds positions by account and index. `Case`, `Answer`, `Tick`,
   `Costs` and `RandomTrade` are frozen and slotted too. This replaces round 3's guarded
   setters. Still possible by deliberate bypass: `object.__setattr__` or writing private
   attributes.
2. **Eligibility is keyed on the exact `(case, model, variant)` step 6 dispatched.** The
   with-news call exists only on a news bar, outside replay, with news entitlement. Anything
   else is ineligible, so its mismatch only defers (C3).

**Plan `598dbc3`:** outage already follows it (`Case.written_at` absent, or `>= σ`; it is the
persisted completion entry's stamp). Parsing sizes by value, and mapping an unreadable entry
to `written_at=None`, belong to the loader, which doesn't exist yet. No size from data enters
the simulator: its quotes carry prices only.

## Plan v1.1 C5 rewrite and support timing (`b90b08a`, then `ff28214`)

- **Types:** share counts are Python `int` (`Decimal`, `bool`, float and NumPy ints are
  refused); prices and money are `Decimal`. The simulator holds no quote sizes or volumes.
- **`D`:** the float64 volatility term as written, converted once with `Decimal(repr(vt))`;
  `S`, `T` from the exact `P_e ∓ D`. `N = int(Decimal("2000") // L)`.
- **Inexact:** trapped; only the cent roundings and the B2 mean use a rounding context. An
  inexact sum raises `decimal.Inexact` and stops the run.
- **No precision limit** (`ff28214` removed the draft's 20-digit / 10-place rule): no quote is dropped for precision; arithmetic that would be inexact raises.
- **B1** is not implemented; its rounding region (half-even, no `Inexact` trap, daily
  P&L to the cent) conflicts with nothing here.
- **Support and outage:** support is decided at `κ`; `Case.computed` (bot up at `κ`) and
  `Case.written_at` (the stamp taken when the commit returns, no default; when the completion
  entry is logged doesn't matter) give the outage condition, fixed at `σ`.
  Outage cases get no submissions and are no B2 candidates.
- **Eligibility (step 1.1(b)):** the model must have been dispatched at `κ`, and a with-news
  answer needs a news bar outside replay.
- Fixtures 25, 28 and 32 reproduce exactly; nothing in them had to be adjusted.

## Review round 3 (verdict: fail), fixes

1. **Sizes:** `Position`, `RandomTrade`, `buy_fees` and `sell_fees` refuse floats (including
   NumPy), NaN, strings and bools. `B2Result` refuses non-`Decimal` P&L.
2. **Live state** (superseded by round 4): a `Position`'s order fields (symbol, case, `σ`, limit, shares, window end,
   volatility, spread) can't be rewritten at all. Fill and exit facts are written once, and
   every write is type-checked. `Account` money is type-checked. `Case`, `Tick`, `Costs` and
   `Answer` are frozen. This guards ordinary assignment; Python's `object.__setattr__` can
   still bypass it.
3. **Stored floats:** the recommendation to recover prices from float64 is removed.

## Review round 2 (verdict: fail), two blockers fixed

1. **Mixed `Decimal`/float (C5), fixed at the type boundary.** The converting helper `dec` is
   gone. `costs.money` refuses anything but `Decimal` in `Tick` (so every quote and `Q_i`),
   `Position` (limit, spread, entry, stop, target, exit, fees), `Account`, `RandomTrade`,
   `shares_for`, `floor_cent`, `ceil_cent`, fee rates and sale proceeds. Stop and target stay
   `Decimal`. Features and scores stay float64; `vol_1m_bps` enters the distance as its
   written decimal. `test_sim_types.py` feeds floats to each entry point and sweeps prices
   differing by `1e-20` (limit, bracket levels and rounding, imputed reference, loss mark,
   size floor, locked quote).
   - **For T-0004 and the wiring:** prices and sizes must be parsed from source text directly
     into `Decimal`, stored losslessly and read back as `Decimal`. C5 allows no float path,
     and a float price now raises `TypeError`.
2. **B2 caps (C1).** `run_b2` raises on `wanted > 1000` or `max_tries > 10000` (or below 1).

The reviewer also noted the generated comparator sweep alone did not catch a reintroduced
tolerance; `test_near_ties_closer_than_any_tolerance_take_at_least` adds that family.

## Review round 1 (verdict: fail), four blockers fixed

1. **Pre-rounding:** exact decimals, rounded once.
2. **Halt boundary:** no tolerance.
3. **Threshold near tie:** exact rational comparison; `math.isclose` removed.
4. **Early responses:** a price answer is eligible only if its case has a snapshot record,
   `kappa <= sent <= kappa + 100 ms`, `kappa < received <= sigma` and latency within
   0–1,000 ms. Ineligible answers stay in telemetry.

`test_sim_boundaries.py` sweeps values at and around each threshold against independent
oracles. Reintroducing the old behaviours made it fail.

## Acceptance criteria

1. **Tests and CI:** `uv run pytest`: `518 passed, 1 skipped`. `scripts/ci-local` passes; the
   GitHub check is on the PR.
2. **Fixtures and examples:** fixtures 1–32 and A1, A3–A10 reproduce the plan's outcomes.
   - Fixtures 12–14 test `support.py` (13 and 14 also the simulator). 18–21, 23, 24 test the
     `schedule.py` rules; only 18 takes counts from a real simulation.
   - Fixture 31: the strategies this task implements. B1 and B4-no-news don't exist yet.
   - **A2 is skipped:** the §2.1–2.2 news features belong to T-0004.
   - **A11:** arithmetic only; §7 statistics are a non-goal.
3. **Property tests** (60 seeded streams): every fill and exit quote is a real, valid update;
   exit price is its bid, or `T` with `bid >= T`; imputed exits are flagged and use the lowest
   candidate bid. The one quote allowed from before `σ` is the fresh one in force at
   submission (step 7.4, rule C6).
4. **D-0006 and the halt:** limits checked after every timestamp over 20 streams; halt
   boundary and sweeps, fixtures 7, 8, 25, A5, A8.
5. **B2:** reproducible, matched count, exact durations, discards, cutoff and flat limits.
6. **Panel:** `PINNED_MODELS` matches D-0021; no `:free` model.
7. `scripts/work-check lint` passes.

## How to verify

```bash
uv run pytest
uv run pytest tests/test_sim_fixtures.py tests/test_sim_v11.py tests/test_sim_appendix.py -rs -v
git show origin/t-0005-plan-clarifications:docs/research/edge-test-plan.md
scripts/work-check lint
scripts/ci-local
```

## Founder actions

none

## Limitations and follow-ups

- C5's "parse prices from JSON text into `Decimal`" belongs to the data wiring, which doesn't
  exist yet.
- `run_b2`'s `wanted` and `max_tries` can only lower the plan's 1,000 and 10,000 (tests).
- Inputs are `Case` (with `computed` and `written_at`), `Answer` (already classified per §3.3)
  and `Tick` objects (`Decimal` prices). T-0004's
  classifier, identity check, features and news-bar flag have to supply them.
- `support.snapshot_quote`, `decidable` and `news_covered` may duplicate T-0004's logic.
- A2 needs a test against T-0004's news features once merged.
- §3.4 "mismatch before the first shadow snapshot means not tested" is left to the caller.
- §6.1's 1,000-valid-score minimum is not in `choose_threshold` (calibration).
- B1 and B4 are not implemented.
- The caller must pass the full session calendar, or a deferred freeze past the last given
  session never takes effect.
- `engine.py`/`broker.py` still drive `tradebot replay`. Retiring them is a follow-up.
- Pure Python; ticks held in memory; not measured on full SIP volumes.
- Merge risk with T-0004: `pyproject.toml`/`uv.lock`, `README.md`, `PINNED_MODELS`.

## Proposals

- The contract asks for `PINNED_MODELS`, which lives in `decision.py`, also assigned to
  T-0004. Only that constant changed.
- Criterion 2 includes fixtures 18–24 and A11 while non-goals exclude readiness evaluation and
  statistics. Only the pure sealing and stopping rules were implemented.
- Criterion 3's wording is narrower than §4.1 step 7.4 and C6; the plan was followed.
