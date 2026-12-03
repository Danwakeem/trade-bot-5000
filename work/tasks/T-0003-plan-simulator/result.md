---
task: T-0003
author: worker
---

## Summary

**WORK IN PROGRESS** (checkpoint before a machine restart).

Done: new modules `sessions.py`, `costs.py`, `support.py`, `strategies.py` (decision, B3,
B2, thresholds), `simulator.py` (§4.1), `schedule.py` (§6.2 M1 sealing, §7.6, needed for
fixtures 18-24); `PINNED_MODELS` per D-0021 (one-constant edit of `decision.py`).

Next, in order: add numpy to `pyproject.toml`; tests for fixtures 1-24 and Appendix A;
property tests; mark `broker.py`/`engine.py` unused per §4.5; README; ci-local; PR.

Findings so far, to report (do not "fix" the plan):
- A10: offline 10:01-13:30 gives 1,390 (or 1,400) of 3,490 cases in support, not 1,340.
- A6: a fill quote with bid 50.02 cannot have filled at an ask of 50.00 (crossed, invalid).
- B2: the plan doesn't say whether replicate `r` starts at 0 or 1 (`first_replicate` is required).

## Acceptance criteria

Not yet verified.

## How to verify

Not yet written.

## Founder actions

none

## Limitations and follow-ups

See Summary.

## Proposals

See findings in Summary.
