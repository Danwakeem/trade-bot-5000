# Executive handoff

Last updated: 2026-12-03 evening (founder's macOS upgrade imminent).

## Current focus

INIT-001: collect the edge test's primary sample. The pre-registered plan (`docs/research/edge-test-plan.md`, D-0025) counts **shadow sessions only**, and its timeline assumes shadow mode from **Monday 2026-12-07** (earliest qualifying run 2027-01-05).

## How we work now

- The founder directs and is mostly away from the computer. Agents do all the work, including key-needing work through `scripts/with-keys` (D-0026). Ask the founder only for decisions, batched, with recommendations.
- Agents merge every PR once CI is green and the reviewer passes it (D-0024). The `main` ruleset no longer requires Code Owners review.
- `opencode.jsonc` is gone (D-0020); the per-agent rules let the worker edit `.github/` and the architect edit `scripts/`.

## State

- Done: T-0001 (plan, pre-registered), T-0002 (offline harness). Decisions up to D-0028.
- `~/.config/trade-bot-5000/bot.env` exists (paper Alpaca keys, OpenRouter key with a $20 monthly limit, D-0027); `scripts/with-keys true` works.
- Founder checks done 2026-12-03:
  - D-0023 feed probe: both feeds pass, **`EXEC_FEED = sip`** (lines recorded in D-0023).
  - News history on the free plan: HTTP 200; October 2026 articles: SPY 0, QQQ 1, AAPL 78, MSFT 76, NVDA 120, AMZN 71, META 86, GOOGL 0, TSLA 61, AMD 29.
  - Real-time news: entitled (120 headlines across all symbols in 30 minutes). **News entitlement = yes.**
  - CAT rate: $0.000003 per executed equivalent share, buys and sells (Alpaca fee schedule revised 2026-11-17). Goes into M2.
- Still open, not blocking: PDT rule on paper, and permission to publish aggregates. Both need a written question to Alpaca support; agents cannot send it (it needs the founder's account). Nothing derived from the run is committed until permission is recorded.

## In-flight work

Done since the last handoff: T-0003 (simulator, #9), T-0004 (shadow recorder, #12), T-0005 (plan v1.1, #11), plan v1.2 (#13), T-0007 (`scripts/shadow-schedule`, #14). Main is at 925e2eb or later.

| Task | Assignee | Worktree / branch | State |
| --- | --- | --- | --- |
| T-0006 Run calibration, fit B4-no-news and write M0 | worker | `.worktrees/T-0006` / `t-0006-calibration-m0` | real run in progress (2026-12-03 evening) |

T-0006's two background jobs write to the main checkout's `data/` and resume where they stopped. If the Mac restarted, restart them from `/Users/danwakeem/projects/trade-bot-5000`:

```bash
# pre-window download (bars, news done; training quote windows resume by day)
nohup .worktrees/T-0006/data/download.sh >> data/calib/download.log 2>&1 < /dev/null &
# calibration model calls (resume by call; spend gate $4, about $1.24 projected)
TRADEBOT_DATA=$PWD/data nohup scripts/with-keys caffeinate -i -m -s uv run --project .worktrees/T-0006 --locked python -m tradebot.calibrate calls >> data/calib/calls.log 2>&1 < /dev/null &
```

Then resume the T-0006 worker ("continue from result.md and the branch"); it fits B4-no-news, computes thresholds, writes M0, verifies it with `tradebot.gate.load_m0` and opens the PR.

## Next actions

1. **After any restart:** `scripts/doctor`; `scripts/with-keys true`; `grep -c 'shutdown started' ~/.local/share/opencode/log/opencode.log` is not climbing (see the launchd lesson); restart T-0006's jobs as above if `pgrep -fl tradebot.calibrate` shows nothing.
2. Review and merge T-0006. M0 must be reviewed before the first shadow session, since it can't change afterwards.
3. Then `scripts/shadow-schedule install` (session 08:25 ET, after-close 16:25 ET, weekdays) and create the D-0028 post-close automation: after each after-close run, read `data/shadow/coverage/DATE.json` (counts only) and report a missed or degraded session. First live day: check `price:used` vs timeouts, `event:news_connected`, and that `internal_error:*`, `event:classifier_failed`, `event:bad_frame`, `*_stream_error` are zero.
4. Later: replay sensitivity; M1 training headlines 2027-01-01 to 2027-01-04; M2 (CAT $0.000003/share, both sides); readiness evaluations; the final run, which must stop with "integrity failure" on any sealed-log hash mismatch (follow-up from T-0004).

## Working from more than one machine

On a new machine, run `scripts/doctor` first and follow README, "Set up a machine". Only one executive session at a time, and only one running bot against the paper account. Hand off through this file before switching.

## Running automations

None yet. The post-close check (D-0028) is created once the shadow runner exists.
