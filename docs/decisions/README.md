# Founder decisions

Each file records one decision the founder made. Agents recommend; only the founder decides architecture, core technology, spending and live trading (see `AGENTS.md`).

- One file per decision: `D-NNNN-short-slug.md`. IDs are sequential and never reused.
- A decision is changed only by a new founder decision: write a new file that says which one it replaces, and mark the old one `superseded by D-NNNN`.
- Undecided questions live in [`OPEN.md`](OPEN.md) with what each one blocks.
- Task contracts list the decisions they depend on in their `decisions:` field and quote the relevant part.

Facts in these files were checked on the date shown. Re-verify them before relying on them for new work.

| ID | Decision |
| --- | --- |
| [D-0001](D-0001-edge-test.md) | Pre-registered net-edge test before any paper orders |
| [D-0002](D-0002-market-and-symbols.md) | Ten liquid US stocks and ETFs, regular hours |
| [D-0003](D-0003-decision-cadence.md) | One decision per 1-minute bar, 1,500 ms budget |
| [D-0004](D-0004-decision-models.md) | Pinned panel of four decision models, no fallback |
| [D-0005](D-0005-model-question-and-order-rule.md) | One `choice` question on computed features; code places orders |
| [D-0006](D-0006-risk-limits.md) | Conservative risk limits, kill switch, fail closed |
| [D-0007](D-0007-language-and-runtime.md) | Python 3.13 with uv; repository tooling in Bash |
| [D-0008](D-0008-openrouter-spend-cap.md) | OpenRouter key capped at $15 per month |
| [D-0009](D-0009-where-it-runs.md) | Runs on the founder's Mac |
| [D-0010](D-0010-market-data-and-storage.md) | Free Alpaca data, Parquet and DuckDB, one engine |
| [D-0011](D-0011-dashboard-stack.md) | Vite, React, shadcn/ui on UI SDK, served by Python |
| [D-0012](D-0012-remote-access.md) | OpenTunnel, app password, read-only plus HALT (tunnel rule superseded by D-0019) |
| [D-0013](D-0013-records-in-repo.md) | Decisions, tasks and handoff notes live in this repo |
| [D-0014](D-0014-agent-model-providers.md) | Claude authors, OpenAI reviewer |
| [D-0015](D-0015-merge-policy.md) | Agents merge, except risk-sensitive PRs |
| [D-0016](D-0016-public-and-private.md) | Code and process public, data local |
| [D-0017](D-0017-evaluation-window.md) | Common window after the newest model, plus forward shadow |
| [D-0018](D-0018-news.md) | Headline judgments as features, tested with and without news |
| [D-0019](D-0019-agents-may-open-tunnels.md) | Agents may start OpenTunnel tunnels, and remove them after |
| [D-0020](D-0020-no-project-harness-rules.md) | No project-wide harness permission rules; `AGENTS.md` rules bind by instruction |
| [D-0021](D-0021-replace-free-panel-model.md) | Replace the free panel model with `perplexity/pplx-decider-v1.2` (amends D-0004) |
| [D-0022](D-0022-fills-simulated-from-quotes.md) | Simulate fills from quotes, not 1-minute bars (refines D-0003) |
| [D-0023](D-0023-execution-feed-rule.md) | Execution and cost feed: SIP if available, else IEX |
| [D-0024](D-0024-agents-merge-when-green.md) | Agents merge every PR once CI is green and the reviewer passes it (supersedes the founder-merge part of D-0015) |
| [D-0025](D-0025-edge-test-plan-defaults.md) | Approve the edge-test plan's 18 defaults (stop and target, thresholds, paper-order gate, run timing, publication) |
| [D-0026](D-0026-agents-do-the-work.md) | Agents do the work, including work that needs keys (through `scripts/with-keys`); the founder only decides |
| [D-0027](D-0027-openrouter-cap-20.md) | OpenRouter cap raised to $20 per month (amends D-0008) |
| [D-0028](D-0028-unattended-monitoring.md) | Unattended shadow sessions: no third-party alerts, a scheduled check after each close |
| [D-0029](D-0029-second-study-deferred.md) | Second study deferred until study 1 reports; no overlap; proposal defaults accepted |
| [D-0030](D-0030-study-dashboard.md) | Study dashboard: activity only until the run, password, always-on OpenTunnel during study 1 |
| [D-0031](D-0031-founder-provisional-view.md) | Founder-only provisional view of running bps per trade; nothing decided from it (plan v1.3) |
