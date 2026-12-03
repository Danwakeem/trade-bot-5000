# Executive handoff

Last updated: 2026-12-03 (before the founder's macOS upgrade tonight).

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

| Task | Assignee | Worktree / branch | State |
| --- | --- | --- | --- |
| T-0003 Implement the pre-registered simulator and strategies offline | worker | `.worktrees/T-0003` / `t-0003-plan-simulator` | PR #9, fixing round-1 findings |
| T-0004 Record live sessions in shadow mode (critical path) | worker | `.worktrees/T-0004` / `t-0004-shadow-recorder` | in progress |
| T-0005 Clarify the edge-test plan before any evaluation data (v1.1) | architect | `.worktrees/T-0005` / `t-0005-plan-clarifications` | in progress |

Both push work in progress at least every 45 minutes, so a restart loses little. If their sessions were lost, resume each with a fresh worker on the same worktree and branch: "continue from result.md and the branch".

## Next actions

1. **After the macOS upgrade**, in order:
   - `scripts/doctor` (git now comes from Homebrew, so a missing Xcode Command Line Tools doesn't break it; reinstall with `xcode-select --install` if doctor says so);
   - `scripts/with-keys true` and `uv run pytest`;
   - check the OpenCode server isn't restart-looping (`grep -c 'shutdown started' ~/.local/share/opencode/log/opencode.log`; see the launchd lesson in `work/LOG.md`);
   - resume T-0003 and T-0004 if their sessions ended.
2. Review and merge T-0003 and T-0004 as they report.
3. Contract **T-0006: calibration and M0** (after T-0005 merges, so it uses plan v1.1). Pre-window calibration calls (about $2.45, plan §8.4), thresholds, B4-no-news fit, endpoint pins and identities, news entitlement → `data/manifest/M0.json`. M0 must exist before the first shadow snapshot and before any window download.
4. Once T-0004 is merged and M0 exists: schedule `scripts/shadow-session` for each regular session (start 08:50 ET), plus the post-close check from D-0028 (an automation that reports coverage counts or a missed session). The Mac stays awake (HDMI dummy plug, D-0028).
5. Then: replay (sensitivity), M1 training headlines on 2027-01-01 to 2027-01-04, M2 (CAT rate), readiness evaluations, the run.

## Working from more than one machine

On a new machine, run `scripts/doctor` first and follow README, "Set up a machine". Only one executive session at a time, and only one running bot against the paper account. Hand off through this file before switching.

## Running automations

None yet. The post-close check (D-0028) is created once the shadow runner exists.
