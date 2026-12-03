# Executive handoff

Last updated: 2026-12-02 (end of bootstrap).

## Current focus

INIT-001: test whether decision models have any edge on recorded data, before any paper orders.

## Done during bootstrap

- Founder decisions D-0001 to D-0019 recorded in `docs/decisions/`; open questions in `OPEN.md`.
- Factory files adapted: agents, `/resume`, skill `work-contract`, `work-check`, `ci-local`, CI workflow, `CODEOWNERS`.
- GitHub App `trade-bot-5000-agents` created and installed on this repository only. The live check passed except for the two checks that need a non-empty repository; re-run `scripts/agent-identity.live-check Danwakeem/spectral-plane` after the first push.
- The setup tunnel was deleted.
- The bot pushed the first commit to `main` at the founder's request, before branch protection existed (D-0015).

## In-flight work

None. No task contracts exist yet.

## Pending founder actions

1. Branch protection ruleset on `main`, as given in the bootstrap summary: PR required, Code Owners review, required check `work-check (ubuntu-latest)`, linear history, no force pushes or deletions, only Repository admin may bypass and only for PRs, and the App is never a bypass actor.
2. Keys in `~/.config/trade-bot-5000/bot.env` (Alpaca paper, OpenRouter with a $15 monthly limit). On another machine, also a separate App private key in `~/.config/trade-bot-5000/github-app.pem` and a copy of `github-app.json`.

## Pending founder decisions

From `docs/decisions/OPEN.md`, the one that matters next: stop-loss and take-profit distances (T-0001 proposes them; the founder approves before the test runs).

## Next actions

1. After the push, re-run the live check and confirm the first CI run is green.
2. Ask the founder to approve, then contract:
   - **T-0001 (architect):** pre-registered edge-test plan. Features, question wording, trade rules, cost model, the four baselines including a fitted statistical model, threshold method, statistic, multiple-comparison correction, sample size, and the news arrival-time rule. Propose stop-loss and take-profit distances. Verify: whether paper accounts still apply the pattern-day-trader rule; whether the free plan includes news, and headline volume; the free model's daily cap.
   - **T-0002 (worker):** offline harness on fixtures and fakes. Python/uv skeleton, bar and news recorder, replay engine with a fake broker, fail-closed OpenRouter decision client that logs the served model version, DuckDB decision log. No keys.

## Working from more than one machine

On a new machine, run `scripts/doctor` first and follow README, "Set up a machine". Only one executive session at a time, and only one running bot against the paper account. Hand off through this file before switching.

## Running automations

None.
