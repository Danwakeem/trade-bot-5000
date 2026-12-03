# Executive handoff

Last updated: 2026-12-02 (INIT-001 started).

## Current focus

INIT-001: test whether decision models have any edge on recorded data, before any paper orders.

## State

- Bootstrap is complete. Branch protection on `main` is active (PR, required checks, linear history, no force pushes or deletions); CI on `main` is green.
- This Mac has the bot's GitHub App credentials (its own key), `shellcheck` and `uv`. `scripts/doctor` passes with warnings only (`opentunnel`, `bot.env`). The live identity check passed 7/7 on 2026-12-02.
- A leftover launchd job that restarted the OpenCode server every 10 seconds was removed (see Lessons in `work/LOG.md`).

## In-flight work

| Task | Assignee | Worktree / branch | Reviewer | State |
| --- | --- | --- | --- | --- |
| T-0001 Write the pre-registered edge-test plan | architect | `.worktrees/T-0001` / `t-0001-edge-test-plan` | founder | in progress |
| T-0002 Build the offline replay harness on fixtures and fakes | worker | `.worktrees/T-0002` / `t-0002-offline-harness` | founder | in progress |

Both are founder-merged (D-0015): T-0001 proposes founder-reserved values; T-0002 handles the OpenRouter key and may change `.github/workflows`.

## Pending founder actions

- `bot.env` in `~/.config/trade-bot-5000/` (Alpaca paper, OpenRouter with the $15 monthly limit) before any recording or model calls.

## Pending founder decisions

- From T-0001 (when it reports): stop-loss and take-profit distances, the threshold method, and a replacement for the free model if its cap is too low. Record the approval as a new decision.

## Next actions

1. When an assignee reports a PR, send it to `reviewer` in the same worktree; relay the verdict; then hand the PR to the founder to merge.
2. After T-0001 merges: record the founder's approvals as a decision; contract a follow-up aligning T-0002's features, question and fill rules with the plan.
3. Then: the data recorder (bars, quotes, news with arrival time) as a founder-run task, and shadow mode (D-0017).

## Working from more than one machine

On a new machine, run `scripts/doctor` first and follow README, "Set up a machine". Only one executive session at a time, and only one running bot against the paper account. Hand off through this file before switching.

## Running automations

None.
