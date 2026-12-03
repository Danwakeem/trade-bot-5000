# D-0024 Agents merge every PR once it is green

Status: decided by the founder, 2026-12-02. Supersedes the founder-merge part of D-0015, and the merge clauses in D-0006 and D-0012.

## Decision

- Agents merge **every** PR, including those that touch order placement, the broker, endpoints, risk limits, the kill switch, keys, the tunnel, authentication, governance files and decisions, once:
  - every CI check on the PR passes; and
  - the independent reviewer's verdict is `pass` or `pass-with-notes` (task PRs), or, for decision records and record-only changes, CI passes.
- Nobody waits for the founder to merge. Decisions are still the founder's: a decision PR records what the founder decided, and the executive merges it.
- Unchanged from D-0015: nobody pushes to `main`; agents never use `--admin` or force-push; agents modify governance files only when a contract or the founder asks.
- `CODEOWNERS` stays, so GitHub requests the founder's review on sensitive paths for visibility, but merges do not wait for it.
- Contracts no longer use `reviewer: founder`. Existing contracts that say `founder` are treated as `reviewer`.

## Founder action

The `main` ruleset's "Require review from Code Owners" must be turned off, or every PR touching a `CODEOWNERS` path stays blocked: the bot cannot approve on the founder's behalf, and repository settings are the founder's alone.

## Why

Waiting for the founder to merge slowed every risk-sensitive and governance change, although the independent reviewer and CI had already passed them.

## Accepted risks

- Changes to order, risk, key and governance code reach `main` without a human reading them. The reviewer agent and CI are the only gates.
- A wrong merge is fixed by a new PR; `main`'s history stays linear and protected against force pushes and deletion.
- Paper trading only (D-0006) and the $15 OpenRouter cap (D-0008) still bound the damage.
