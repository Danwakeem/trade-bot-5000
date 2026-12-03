---
name: Work contract
description: Create, execute or verify a trade-bot-5000 task contract in work/tasks/ (contract.md, result.md, verification.md). Use when delegating, implementing or reviewing a task.
---

# Work contracts

Every delegated task lives in `work/tasks/T-NNNN-short-slug/` (IDs are sequential, zero-padded to four digits). See `work/README.md` for the lifecycle. Three files, three owners:

| File | Written by | Purpose |
| --- | --- | --- |
| `contract.md` | executive | What to do and how success is judged. Immutable once `in-progress` except for `status`; changes to scope need a note under "Changes". |
| `result.md` | assignee (worker/architect) | What was done, evidence, limitations, founder actions, proposals. |
| `verification.md` | reviewer | Independent verdict with evidence. |

## contract.md template

```markdown
---
id: T-NNNN
title: <short imperative title>
status: ready            # proposed | ready | in-progress | in-review | done | blocked | escalated | cancelled
objective: <initiative ID from work/LOG.md, e.g. INIT-001>
assignee: worker         # worker | architect | executive
reviewer: reviewer       # reviewer | founder | none
decisions: [D-0001, D-0006]
---

## Objective
<the outcome, in one or two sentences>

## Rationale
<why now; how it serves the initiative>

## Relevant decisions
- D-00XX <name>: <one-line quote or summary of the part that applies>

## Scope
- <what is in>

## Non-goals
- <what is explicitly out>

## Acceptance criteria
1. <observable, checkable criterion>

## Dependencies
- <tasks, decisions or access required; "none" if none>

## Founder actions (optional)
<anything only the founder can do: commands that need keys, estimated OpenRouter spend, a tunnel, a merge>

## Threat model (optional; required for order, risk, key and evaluation work)
<failure modes in scope, e.g. live endpoint reached, risk limit bypassed, look-ahead bias, headline injection, key leak; and what is out of scope>

## Reviewer definition of done (optional)
<what the reviewer must establish to pass; which findings block and which are suggestions>

## Budget / stopping condition
<step budget, time box, or the point at which to stop and report>

## Changes
<dated notes if scope changes after work starts; otherwise "none">
```

`reviewer` values:

- `reviewer`: the reviewer agent verifies; the assignee merges after a passing verdict.
- `founder`: the reviewer agent still verifies, and the founder merges. Required for anything D-0015 reserves for the founder: order placement, broker or endpoint configuration, risk limits, the kill switch, keys, the tunnel or dashboard login, governance files and decisions.
- `none`: only for non-novel, deterministic changes.

## result.md template

```markdown
---
task: T-NNNN
author: <agent>
---

## Summary
## Acceptance criteria
<criterion → how it is met → evidence>
## How to verify
<exact commands>
## Founder actions
<exact commands the founder must run (keys, paid calls, tunnels), with expected cost; "none" if none>
## Limitations and follow-ups
## Proposals
<gaps in decisions, harness limitations, decisions the founder may need; "none" if none>
```

## verification.md template

```markdown
---
task: T-NNNN
reviewer: <agent or founder>
verdict: pass            # pass | pass-with-notes | fail
---

## Criteria
<criterion → verdict → evidence (command + output, or file:line)>
## Adversarial checks
<what you tried beyond the author's tests, and what happened>
## Alignment
<fit with objective and quoted decisions>
## Blocking issues
## Suggestions
```

Review rounds: from round 3, the executive narrows review scope to open findings; a second instance of the same defect class gets a class-level fix with generated tests.

A task may move to `done` only when `verification.md` has `verdict: pass` or `pass-with-notes`, or when the contract says `reviewer: none`.
