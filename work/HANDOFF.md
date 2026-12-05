# Executive handoff

Last updated: 2026-12-05 (evaluation running).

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

Done: T-0001 to T-0013, plus plan v1.3 (D-0031). Shadow mode has been live since 2026-12-04, which was sample day 1 (sealed, 3,403 of 3,490 cases supported). T-0013 fixed whole-bar send misses (22 of 349 bars on day 1). The session job is now launchd `ProcessType` `Interactive`; reinstall with `scripts/shadow-schedule install` after any change to it.

**Dashboard:** launchd job `com.tradebot5000.dashboard` on 127.0.0.1:8787. The OpenTunnel route is managed by `scripts/dashboard-tunnel up|down|status`. The URL is kept only in `~/.config/trade-bot-5000/dashboard-tunnel` and is never recorded anywhere else. Remove the route when the study ends (D-0030).

No tasks in flight. T-0012 (session replay, readiness counts, provisional page) merged 2026-12-05. The readiness ledger was initialized with `--init` on 2026-12-05. **Never run `--init` again, and never delete or edit `data/shadow/readiness-ledger.jsonl`, `readiness.json` or `readiness-selection.json`.**

## Next actions

1. **Daily automations.** On Monday 2026-12-07, the first session on T-0013's code, check per model and bar: `unsent_late`, `unsent_no_connection` (watch for all 20 calls of one model failing together) and `client_error:*`; stderr lines like `price … error`; a worst send offset under about 60 ms.
2. `scripts/evaluate-sessions` runs from the 17:00 ET automation, only after after-close succeeds. Report its count lines only. **Never open `~/.config/trade-bot-5000/provisional.json`, the Provisional tab or `/api/provisional` (D-0031).**
3. **January:**
   - M1 training headlines 2027-01-01 to 2027-01-04; `write_manifest` needs to accept the M1 and M2 file names.
   - M2: CAT $0.000003/share, both sides.
   - Readiness evaluations, in session order.
   - The final run. It must stop with "integrity failure" on a sealed-log hash mismatch.
4. **Small follow-ups:**
   - `tests/test_news_cutoff.py` docstring wording.
   - The held-clock helper should count `select` timeouts.
   - `dashboard status` reports "not loaded" whenever launchctl fails.
5. **When study 1 reports:** the founder decides on study 2 (D-0029).

## Working from more than one machine

On a new machine, run `scripts/doctor` first and follow README, "Set up a machine". Only one executive session at a time, and only one running bot against the paper account. Hand off through this file before switching.

## Running automations

- `aut_23f5c4693001nuFXVk2S6F2HTf` morning session check, weekdays 09:15 ET.
- `aut_24593c9ef001AgKtFmRtzesIAG` after-close check plus `scripts/evaluate-sessions` (D-0028, D-0031), weekdays 17:00 ET.
- launchd: `com.tradebot5000.shadow-session` (Interactive, 08:25 ET), `com.tradebot5000.after-close` (16:25 ET), `com.tradebot5000.dashboard`.
- OpenTunnel: one dashboard route (D-0030).
