# D-0015 Agents merge, except risk-sensitive PRs

Status: decided by the founder, 2026-12-02; founder-merge rule superseded by D-0024

## Decision

- Default: the assignee merges its own PR when every CI check is green and the independent reviewer's verdict is `pass` or `pass-with-notes`.
- **The founder merges** any PR that touches:
  - order placement, the broker client or endpoint configuration;
  - risk limits, the kill switch or HALT;
  - key or secret handling;
  - the tunnel, dashboard login or authentication;
  - governance files (`AGENTS.md`, `opencode.jsonc`, `.opencode/**`, `.github/**`, `docs/decisions/**`).
- Such tasks set `reviewer: founder` in the contract. The independent reviewer still reviews them first; the founder merges.
- GitHub enforces this through `.github/CODEOWNERS` and the "Require review from Code Owners" branch rule. Paths for risk-sensitive code are added to `CODEOWNERS` when that code is created.
- Nobody pushes to `main`. Agents never use `--admin` or force-push.
- Enforcement is GitHub's ruleset on `main`, not the OpenCode harness: on 2026-12-02 the founder removed the harness rules that blocked the bot from pushing to `main`, and had the bot push the repository's first commit before the ruleset existed.
