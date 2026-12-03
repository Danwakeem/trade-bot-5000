---
task: T-0006
author: worker
---

## Summary

**In progress, state at 2026-12-03 20:15Z.** All calibration calls are complete; the training quote-window download is still running (109 of 283 days at 20:11Z). **M0 is not written yet.** There is no PR yet. The Mac restart stopped both jobs; they were restarted at 19:34Z and resumed without repeating a recorded call.

23,217 decidable calibration cases and 204 headline pairs. Calls per model, in phases A (no-news), B (headlines), C (with-news):

| Model | A / B / C | Failures | Identity | Reported cost |
| --- | --- | --- | --- | --- |
| `typesafe/jev-1.14` | 23,217 / 204 / 2,729 | 40 timeouts | one, pinned provider | $0.573 |
| `cloudflare/clef-flash` | 23,217 / 204 / 2,693 | 337 timeouts | one, pinned provider | $0.314 |
| `liquid/d1.2` | 23,217 / 204 / 2,729 | 80 timeouts, 2 HTTP 503 | one, pinned provider | $0.128 |
| `perplexity/pplx-decider-v1.2` | 23,217 / 204 / 2,729 | 76 timeouts | one, pinned provider | $0.148 |

Reported spend is $1.163 (timeouts report no cost), against a $4 stop.

## To finish

1. Both background jobs resume where they stopped. After a restart, start them with the commands in `work/HANDOFF.md`. Check with `pgrep -fl tradebot.calibrate`; logs are `data/calib/download.log` and `data/calib/calls.log` in the main checkout.
2. When `calls.log` shows all four models complete and `download.log` shows `download complete`, run in this worktree:
   `TRADEBOT_DATA=/Users/danwakeem/projects/trade-bot-5000/data scripts/calibrate freeze` (fits B4, computes thresholds, writes M0 once).
3. Verify from the main checkout:
   `uv run python -c 'from pathlib import Path; from tradebot.gate import load_m0; load_m0(Path("data")); print("M0 ok")'`
4. Write the final result (per-model counts, statuses, spend, M0 hash only), run `scripts/work-check lint` and `scripts/ci-local`, set `in-review`, push and open the PR.
5. Delete the worktree's `data/runtime` and `data/download.sh` once the download is complete.

## Acceptance criteria

Not yet claimed. Last offline check, at 5d78278: 1,436 tests passed and `scripts/ci-local` passed.

## How to verify

```bash
uv run pytest && scripts/work-check lint && scripts/ci-local
```

## Founder actions

none

## Limitations and follow-ups

- **Sparse news.** 204 calibration headline pairs against about 4,200 assumed in plan §8.4. A few direct pre-window requests showed the source itself returns this little (for one sample day: 6 AAPL, 0 SPY, 0 GOOGL articles).
- **Quote windows, not full quote history** (accepted by the executive): only the 5 s before each decision and label time is fetched; a test shows the same `q_IEX` as the full stream. This code runs the download from a scratch merged copy in the worktree's `data/runtime`, started before T-0004 merged.
- **Warm-up and news range.** Bars include 25 full sessions before 2025-10-01 (feature inputs only); news starts 2026-10-09. The 2026-11-13 news request ends at 23:59:59Z, after that session's close, because of the 2026-11-14 request cutoff.
- **Pin rule not in M0.** Plan §3.4 says the listing, tag and rule are written to M0, but the gate's field sets are exact. M0 records the listing and tag; the rule is identified by `plan_commit`.
- **One lost-attempt window.** A call in flight when the machine stops is not recorded and is sent again on resume.
- **T-0004 files touched:** `store.py` gains `append_line` and `read_lines`, and `test_findings_round2.py`'s list of writers includes `append_line`.

## Proposals

none
