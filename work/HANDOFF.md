# Executive handoff

Last updated: 2026-12-04 (shadow mode scheduled).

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

Done: T-0001 to T-0009 (plan v1.2 pre-registered; simulator; shadow recorder; calibration and M0; scheduler; flaky-test fix; second-study proposal). D-0029 deferred study 2 until study 1 reports, with no overlap.

**Shadow mode is live from Friday 2026-12-04.**
- **M0:** `data/manifest/M0.json`, canonical sha256 `1b465082…`, read-only. Backups are in `~/trade-bot-5000-backups/`.
- **launchd jobs:** `com.tradebot5000.shadow-session` at 08:25 ET and `com.tradebot5000.after-close` at 16:25 ET, weekdays (`scripts/shadow-schedule status`).
- **Logs:** `data/shadow/logs/`.

| Task | Assignee | Worktree / branch | State |
| --- | --- | --- | --- |
| T-0010 Test that a headline reply before κ reaches the snapshot | worker | `.worktrees/T-0010` / `t-0010-headline-before-snapshot` | in progress |

## Next actions

1. Follow the two automations below each session day. On the first sessions, check closely: `price:used` against `price:timeout` and `price:unsent_late`, `event:news_connected`, and that `internal_error:*` and the stream and frame errors are zero.
2. Review and merge T-0010.
3. **January:** M1 training headlines on 2027-01-01 to 2027-01-04. `write_manifest` must accept the M1 and M2 file names. Then M2 (CAT $0.000003/share, both sides), readiness evaluations in session order, and the final run, which must stop with "integrity failure" on any sealed-log hash mismatch.
4. Replay sensitivity (no news strategies).
5. When study 1 reports: bring the founder the result and the study 2 decision (D-0029).
6. Founder interest (not started): a weekly plain-English journal and a few predictions written before results.

## Working from more than one machine

On a new machine, run `scripts/doctor` first and follow README, "Set up a machine". Only one executive session at a time, and only one running bot against the paper account. Hand off through this file before switching.

## Running automations

- `aut_23f5c4693001nuFXVk2S6F2HTf` trade-bot: morning session check, weekdays 09:15 ET.
- `aut_23f5c469500123x40A4lJBaE0W` trade-bot: after-close coverage check (D-0028), weekdays 17:00 ET.
- launchd (not OpenCode): the two `com.tradebot5000.*` jobs above.
