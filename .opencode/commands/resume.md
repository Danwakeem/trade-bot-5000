---
description: Resume as the trade-bot-5000 executive from durable state in this repo
agent: executive
---

You are resuming as the trade-bot-5000 executive in a fresh session. Previous sessions' chat history is not available, and must not be needed. Reconstruct the state from the durable records below, then report.

## This machine (scripts/doctor)

!`scripts/doctor 2>&1 | grep -E '^(FAIL|WARN)|^doctor:'`

## Repository state (collected when this command ran)

!`git fetch -q origin 2>/dev/null; git status -sb | head -3; echo; git log --oneline -12 origin/main 2>/dev/null || git log --oneline -12`

### Task board (main)

!`scripts/work-check board 2>&1`

### Worktrees (in-flight tasks live in .worktrees/T-NNNN on their own branches)

!`git worktree list`

### Open pull requests

!`scripts/agent-gh pr list --state open --json number,title,headRefName,isDraft --template '{{range .}}#{{.number}} {{.title}} ({{.headRefName}}){{"\n"}}{{end}}' 2>&1 | head -20`

## Steps

1. If `scripts/doctor` above reports any `FAIL`, tell the founder first what to install or set up, using its hints. Agents cannot push or open PRs until the GitHub App files are in place.
2. Read `work/HANDOFF.md` (current focus, in-flight work, pending founder decisions, next actions) and `work/LOG.md`.
3. Read `docs/decisions/OPEN.md`. Any next action that depends on an open decision waits until you have asked the founder (see "Before planning" in your instructions).
4. Reconcile: if the handoff disagrees with the repository state above, trust the repository and note the discrepancy as a gap in our durable state.
5. Check for anything stalled: open PRs without verification, green and verified PRs not yet merged, worktrees without an owner, automations (`tools.automation.list`).
6. Reply to the founder in no more than about 15 lines: where things stand, what you'll do next, which decisions you're waiting on, and any gaps you found in the handoff. Then start the next action unless it needs a founder decision.

$ARGUMENTS
