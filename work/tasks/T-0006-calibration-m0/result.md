---
task: T-0006
author: worker
---

## Summary

Calibration ran, B4-no-news was fitted and **M0 is written** at `data/manifest/M0.json` in the main checkout (written 2026-12-04 about 02:19Z, before any evaluation-window download or shadow snapshot).

**M0 sha256: `1b465082f66a6a6162d8fe70ca08e3c0cab940487895e23655c18341939d06f4`**

This branch's `tradebot.gate.load_m0` accepts it, run from the main checkout (`M0 ok`). It records plan commit `80ec42a` (v1.2) and the §3.4 `pin_rule`. All 8 decision strategies, B3 and B4-no-news are `ok`.

**Until this PR merges, `main`'s gate rejects this M0** ("unknown or missing fields"), so shadow mode run from `main` would refuse to start.

### Re-freeze after review (2026-12-04 about 04:00Z)

The first M0 (`90a1b924…`) had no pin rule, which §3.4 requires. No shadow snapshot or window download had happened, so it was not in force.
- It was moved, not deleted, to `data/manifest/superseded/M0-90a1b924.json`, read-only.
- The new M0 was written by the same freeze, from the same stored data and calls, with no new model calls.
- Compared field by field as canonical JSON: the only added field is `pin_rule`; every earlier body field (all thresholds, comparators and the B4 entry) is byte-identical; otherwise only the document's `sha256` differs. `b4_no_news.json` is unchanged.
- The real file is byte-identical to a rehearsal's on a copy of `data/`.

Files:
- `src/tradebot/calibdata.py`: pre-window data, the request cutoff, cases and headline pairs.
- `src/tradebot/calibrate.py`: calls, identity, spend gates, thresholds and M0.
- `src/tradebot/b4.py`: the §5.5 fit.
- `scripts/calibrate`: the one entry point; re-running resumes.
- `tests/test_calibration.py`: synthetic tests.
- Also changed: `pyproject.toml` and `uv.lock` (`scikit-learn==1.7.2`) and `README.md`.
- `gate.py`: `PIN_RULE`, the M0 field `pin_rule`, and `Permit.require_call_log`.
- `store.py`: `append_line` and `read_lines` take a log name, never a path, and can open only `calib/calls/<name>.jsonl`, through no symlink or hard link.
- Tests: `tests/plan_helpers.py`, `tests/test_findings_gate.py` (pin-rule mutations) and `tests/test_findings_round2.py` (the writer scan now sees truncation, and lists both log functions).

## Results (counts and statuses only)

23,217 decidable calibration cases of 24,570; 204 headline pairs. Call phases ran in order: A (no-news), B (headlines), C (with-news). No call was recorded twice, including across the Mac restart.

| Model | Calls A / B / C | Failures by class | Served identity (model / provider) |
| --- | --- | --- | --- |
| `typesafe/jev-1.14` | 23,217 / 204 / 2,729 | 40 failure (timeout) | `typesafe/jev-1.14-20261014` / `TypeSafe` |
| `cloudflare/clef-flash` | 23,217 / 204 / 2,693 | 337 failure (timeout) | `cloudflare/clef-flash` / `Cloudflare` |
| `liquid/d1.2` | 23,217 / 204 / 2,729 | 82 failure (80 timeout, 2 HTTP 503) | `liquid/d1.2-20261116` / `Liquid` |
| `perplexity/pplx-decider-v1.2` | 23,217 / 204 / 2,729 | 76 failure (timeout) | `perplexity/pplx-decider-v1.2-20261016` / `Perplexity` |

Every other response was an identity match; there were no mismatches and no invalid answers. Each model's single served identity names its pinned provider.

| Model | Valid no-news scores | Valid news-strategy scores | News-bar cases | Threshold status (no-news, news) | Cost |
| --- | --- | --- | --- | --- | --- |
| `typesafe/jev-1.14` | 23,179 | 23,180 | 2,729 | ok, ok | $0.573 |
| `cloudflare/clef-flash` | 22,938 | 22,919 | 2,693 | ok, ok | $0.314 |
| `liquid/d1.2` | 23,150 | 23,144 | 2,729 | ok, ok | $0.128 |
| `perplexity/pplx-decider-v1.2` | 23,154 | 23,151 | 2,729 | ok, ok | $0.148 |

- **B3:** 23,217 scores, ok.
- **B4-no-news:** ok. `C` = 0.1; 262 training sessions, 851,404 rows, 5 of 5 folds used, no convergence warnings, 23,217 calibration scores.
- **Total OpenRouter spend: $1.163** (stop $4, estimate $2.45). This sums reported costs, plus the plan's assumed tokens for the timeouts, which report none.

## Acceptance criteria

1. **Offline tests and CI:** `uv run pytest` passed (1,574 tests) and `scripts/ci-local` passed. The GitHub check is on the PR.
2. **M0 exists and passes the gate:** hash above; its contents are not reproduced here.
3. **Per-model report:** the tables above. No thresholds, coefficients, prices or P&L.
4. **Nothing from 2026-11-17 onward:**
   - `calibdata.PreWindowData` refuses any Alpaca request naming an instant at or after 2026-11-14T00:00:00Z, separately from the gate, and every loader refuses a date after 2026-11-13.
   - Tests: `test_no_request_is_dated_after_the_last_calibration_session`, `test_later_dates_are_refused_everywhere`, `test_no_request_can_name_an_instant_at_or_after_the_cutoff`.
   - On the real data, the latest `date=` partition under `data/` was 2026-11-13.
5. **Spend:** `/api/v1/key` was checked at each model's start and after every 1,000 of its calls, with the projection re-run at the same points. No check reached the $4 stop (which would have halted the run). The projections logged while calls ran were $1.16 to $1.32; before any call, the estimate from assumed tokens is higher.
6. **Lint:** `scripts/work-check lint` passes.

**Thresholds and B4 (§5.5, §6.1)** use `strategies.choose_threshold` (exact rationals) and `Momentum`. Tests cover the plan's fixture 30, degenerate and failed cases, an independent rational implementation, the block folds against an independent implementation, ties in `C`, and the half-hour bins.

**Check of the real values:** before M0 was written, a rehearsal on a copy of `data/` was recomputed without the production threshold or scoring code:
- every recorded request hash equalled the request rebuilt from the stored data, with no unexpected records;
- all 8 decision thresholds and B3's matched;
- the B4 coefficient hash matched, and its threshold reproduced from the stored coefficients with a hand-written softmax.

The real M0 and B4 files are byte-identical to the rehearsal's.

**Windowed quotes equal the full stream:** `test_the_windowed_fetch_gives_the_same_q_iex_as_the_full_stream` checks every decision and label time of two synthetic days.

## How to verify

```bash
uv run pytest
scripts/work-check lint && scripts/ci-local
# from the main checkout (before the merge, add: --project .worktrees/T-0006)
uv run python -c 'from pathlib import Path; from tradebot.gate import load_m0; print(load_m0(Path("data")).sha256)'
```

## Founder actions

none

## Limitations and follow-ups

- **Sparse news: a statistical power note for the run.** 204 headline pairs against about 4,200 assumed in plan §8.4, and about 12% of cases are news bars against an assumed 30%. Each news strategy can differ from its no-news strategy only on news bars, so news-versus-no-news comparisons have less power than planned, and a null result there is weak evidence. Report realized news-bar coverage during shadow. Arrival rules and M0 are not changed to match the planning assumption. A few direct pre-window requests showed the source itself returns this little (one sample day: 6 AAPL, 0 SPY and 0 GOOGL articles).
- **Quote windows, not full quote history** (accepted by the executive): only the 5 s up to each decision and label time was fetched, using the same client, parser and validity rule.
- **Download code.** It started before T-0004 merged, from a scratch merge with T-0004's head `2299464`, since removed. Main later changed size parsing and storage; bars had no invalid records, and the stored bars read the same under main's code. Calls and freeze ran on merged `main`.
- **Warm-up and news range.** Bars include 25 full sessions before 2025-10-01 (feature inputs only); news starts 2026-10-09. The 2026-11-13 news request ends at 23:59:59Z, after that session's close, because of the cutoff.
- **Manifest directory (review rounds 1 and 2).** The operating system enforces it:
  - `store.write_manifest` stages in a file of its own, `fsync`s, publishes with `os.link` (fails if the target exists) and removes the stage. The published file is `0444` and the directory `0555`.
  - It unlocks only for its own publication, holds a non-blocking lock so there is one publisher at a time, and refuses a directory it finds unlocked.
  - Every other writer walks its path, refuses any symlink and any real path under `manifest/`; `write_once` also stages in its own file.
  - The real `data/manifest/` and `superseded/` are locked this way.
  - Limit: this stops accidents and program defects. The same user can still `chmod` it back.
- **Linked marker (nonblocking, from review round 3).** A marker such as `shadow/EVALUATION` that is a link to `M0.json` lets `authorize` change M0's modification time, but not its contents. `open_paths` checks the smoke marker's path even in evaluation mode. A follow-up should check the marker actually touched and refuse linked markers.
- **Hard kill during publish (nonblocking, from review round 3).** `SIGKILL` during a publication can leave `data/manifest/` unlocked (`0755`) with a `.partial` staging file; published files are unchanged. The next publication then refuses loudly. To recover: verify the published files' hashes, remove the stray `.partial`, and restore `0555` without replacing any file. Document this before M1 and M2.
- **Later manifests.** `write_manifest` accepts only `M0.json` and `b4_no_news.json`. The M1 and M2 tasks must add their names there.
- **B4 fit file.** M0 holds only the coefficient hash. The fit itself is `data/manifest/b4_no_news.json`, which later tasks need to score B4; it is gitignored and has no other copy.
- **Interrupted calls.** A call in flight when the machine stopped is not recorded and was sent again on resume, so the provider may have billed a few more calls than are logged.
- Running the gate check in the main checkout created its gitignored `.venv`.

## Proposals

- Back up `data/manifest/` outside the worktree-and-checkout lifecycle: neither M0 nor the B4 fit can be remade once the window opens without re-checking they are identical.
