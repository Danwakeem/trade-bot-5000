---
task: T-0004
author: worker
---

## Summary

WORK IN PROGRESS. A fresh session can continue from this file and the branch.

Done:
- `gate.py` (M0 format and gate, smoke/evaluation separation)
- plan §2-§3 code appended to `features.py`, `news.py`, `question.py`, `decision.py`
  (classification, pin, eligibility, key check, persistent caller; `PINNED_MODELS` per D-0021)
- `alpaca-py` added

The T-0002 harness functions are kept unchanged above the new code, because `engine.py`
belongs to T-0003.

Next, in order:
1. calendar + historical downloader (`download.py`), gated by `gate.require_dates`
2. live runner (`runner.py`, `shadowlog.py`, `stream.py`, `shadow.py`)
3. after-session job (`afterclose.py`)
4. `scripts/shadow-session`
5. tests for all of it, then smoke test (pre-window replay of the request path only, plus the
   Alpaca test stream, so that no window data is touched without M0), README, PR

Facts: D-0023 gives EXEC_FEED = SIP. Smoke spend limit $0.05; none spent yet.

## Acceptance criteria

Not yet assessed.

## How to verify

    uv run pytest && scripts/ci-local

## Founder actions

none

## Limitations and follow-ups

Not yet written.

## Proposals

Not yet written.
