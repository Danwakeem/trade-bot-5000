# D-0020 No project-wide harness permission rules

Status: decided by the founder, 2026-12-02

## Decision

- `opencode.jsonc` is removed, with every project-wide permission rule in it:
  - the denies on raw `git commit`, `git push` and `gh` (agents act through `scripts/agent-git` and `scripts/agent-gh`);
  - the denies on reading, editing or running commands against `~/.config/trade-bot-5000/` and `.env` files;
  - the denies on the live Alpaca host `api.alpaca.markets`;
  - the denies on the globally connected AWS, Cloudflare, Notion and PostHog tools;
  - `default_agent: executive` (`/resume` still selects the executive agent).
- The rules in `AGENTS.md` still bind every agent: act on GitHub only as the bot, never read keys or `.env` files, paper trading only, no spending without approval. They are now enforced by instruction, not by the harness.
- Per-agent rules in `.opencode/agents/*.md` are unchanged.

## Why

The rules were text matching, not a sandbox, and caused friction out of proportion to their value: they blocked the founder-requested key install on a new machine and rejected ordinary commands whose text happened to match (for example source code containing `os.environ`).

## What still protects the project

- GitHub's ruleset on `main` (PR, required checks, Code Owners review, linear history, no force pushes or deletions) and the bot App's lack of administration permission (D-0015).
- `.gitignore` excludes `.env` files, `data/` and the keys live outside the repository (D-0016).
- The bot refuses to start unless the trading endpoint is paper (D-0006); the OpenRouter key is capped at $15 per month (D-0008).

## Accepted risks

- An agent could run raw `git` or `gh` under the founder's identity, including the founder's admin bypass of branch protection.
- An agent could read a key into its context, which is sent to its model provider.
- A shell command could reach the live Alpaca host or a billable connected tool (AWS, Cloudflare).

Re-adding harness rules is a founder decision.
