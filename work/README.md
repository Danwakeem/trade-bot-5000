# Work tracking

Durable task state for the trade-bot-5000 agent factory. It lives in the repository so that any harness (OpenCode, Codex, Claude Code) or human can resume work from git alone. OpenCode session history is a local database and is not a durable record.

- Founder decisions: `docs/decisions/` (open questions in `docs/decisions/OPEN.md`).
- Executive log (initiatives, proposals awaiting the founder, lessons): `work/LOG.md`. Tasks reference their initiative ID.
- Executive handoff (current state, read by `/resume`): `work/HANDOFF.md`.

The repository is public. Never write keys, account numbers, balances, order IDs, tunnel URLs or raw market data into these records.

## Layout

```text
work/tasks/T-NNNN-slug/
  contract.md       # executive: objective, decisions, scope, acceptance criteria, budget
  result.md         # assignee: what was done and evidence
  verification.md   # reviewer: independent verdict and evidence
```

Templates and field definitions: `.opencode/skills/work-contract/SKILL.md`.

## Lifecycle

```text
proposed → ready → in-progress → in-review → done
                         ↘ blocked / escalated / cancelled
```

- `proposed`: drafted, waiting on a decision or prioritization.
- `ready`: unblocked and fully specified.
- `in-progress`: delegated to an assignee.
- `in-review`: result written; independent verification under way.
- `done`: verified (or `reviewer: none`), integrated and committed.
- `escalated`: waiting on a founder decision recorded in `work/LOG.md`.

The `status` field in `contract.md` frontmatter is the source of truth.

## Delivery: one task, one branch, one PR

The assignee owns its PR from opening to merge, responds to review and CI feedback, and merges when everything is green, except PRs that D-0015 reserves for the founder (`reviewer: founder`), which the founder merges. Nobody pushes to `main`.

Agents act on GitHub as `trade-bot-5000-agents[bot]`, never as the founder:

- `scripts/agent-git` instead of `git` for every commit and push (and fetch): the bot authors and commits.
- `scripts/agent-gh` instead of `gh` for every call.

Both fail rather than fall back to another identity. The founder's own `git` and `gh` setup is unchanged. See [Agent identity](#agent-identity).

1. **Executive** creates the task branch and worktree, then commits the contract with `status: in-progress`:
   `scripts/agent-git fetch origin && git worktree add .worktrees/T-NNNN -b t-nnnn-slug origin/main`, committing with `scripts/agent-git commit`
2. **Assignee** (worker or architect) works only inside `.worktrees/T-NNNN/`. It commits with the task ID in the message, writes `result.md`, sets `status: in-review`, pushes (`scripts/agent-git push -u origin t-nnnn-slug`) and opens a PR (`scripts/agent-gh pr create`). The PR body links the contract and summarizes the result.
3. **Reviewer** verifies in the same worktree and writes `verification.md` there without committing. It also posts a summary with `scripts/agent-gh pr comment`.
4. **Assignee** handles feedback. On `fail` or a failed CI run (`scripts/agent-gh pr checks`, `scripts/agent-gh run view --log-failed`) it fixes, commits, pushes and asks for re-verification. After `pass` or `pass-with-notes`, it commits `verification.md` unchanged, sets `status: done`, and pushes.
5. **Merge** when CI is green and the verdict passes. With `reviewer: reviewer` or `none`, the assignee merges: `scripts/agent-gh pr merge N --squash --delete-branch --repo Danwakeem/trade-bot-5000` (`--repo` makes `gh` skip local git). With `reviewer: founder`, the assignee reports "ready for founder merge" and the founder merges. The executive then removes the worktree (`git worktree remove .worktrees/T-NNNN`) and updates `work/LOG.md`.

Record-only changes by the executive (`work/LOG.md`, `work/HANDOFF.md`) go on a `records/YYYY-MM-DD` branch; the executive merges that PR once CI is green. New decision files are merged by the founder.

### Founder actions

Agents never read keys or run anything that needs them. Recording market data, calling paid models, and shadow or paper trading are founder actions (agents may start OpenTunnel tunnels, per D-0019): the assignee writes the exact commands in `result.md`, and the executive hands them to the founder.

### Outage procedure

`main` requires the check `work-check (ubuntu-latest)`. Push-triggered runs on the PR head satisfy it, so a broken `pull_request` trigger alone doesn't block a merge.

If no passing required checks appear for the PR head within 15 minutes, or githubstatus.com reports Actions as not operational:

1. The assignee runs `scripts/agent-git fetch origin && scripts/ci-local`, posts the full output as a PR comment (`scripts/agent-gh pr comment`), and reports to the executive. The `head:` line must match the PR head.
2. The executive logs the outage and asks the founder to merge with the repository-admin bypass.

Agents never use `--admin`. Never treat a local pass as overriding a failed GitHub run for the same head.

Rules:
- In a PR, assignees may change only the `status:` line of an existing `contract.md`. Scope changes go back to the executive.
- Never use `--admin`, force-push, or merge a PR with failing or pending checks (if runs never appear, see Outage procedure).
- "Green" means every CI check on the PR passes (see CI below), in addition to the task's own test commands. Push and `pull_request` runs both include `contract-diff`.

## Agent identity

The GitHub App `trade-bot-5000-agents` is installed on this repository only, with contents, pull requests and workflows (write) and checks, actions and metadata (read). It has no administration permission and is never a branch-protection bypass actor. Its credentials are `~/.config/trade-bot-5000/github-app.json` and `github-app.pem` (owner-only; never print, copy or commit the key or a token).

- `scripts/gh-agent-token` mints a one-hour installation token restricted to this repository and caches it (0600) next to the key. The wrappers call it; agents never run it.
- `scripts/agent-git` runs `push`, `fetch` and `ls-remote` in an isolated git configuration against `https://github.com/Danwakeem/trade-bot-5000.git`, so stored credentials, helpers, remotes and URL rewrites don't apply. Forced and deleting pushes are refused; `pull` and `clone` are disabled (fetch, then merge).
- Needs `openssl`, `curl`, `jq`, `git` and `gh`.
- `bash scripts/agent-identity.test.sh` tests the wrappers offline (also part of `ci-local`). `scripts/agent-identity.live-check OWNER/OTHER-REPO` checks by hand that the token cannot reach another repository.

## Tooling

```bash
scripts/doctor                   # tools and local files this machine needs (reads no secrets)
scripts/work-check lint [DIR]    # validate task records
scripts/work-check board [DIR]   # list tasks by status: id, status, assignee, title
scripts/work-check contract-diff BASE_REF   # guard existing contracts against edits
scripts/work-check --help
bash scripts/work-check.test.sh  # test the tool itself (also run with /bin/bash)
scripts/ci-local [--base REF] [--no-merge [--context CONTEXT]]   # run every CI check
```

`DIR` defaults to `work/tasks` at the repository root.

`lint` reports every violation, one `file: problem` line each. It checks that each task directory has a `contract.md` with:

- frontmatter with non-empty `id`, `title`, `status`, `objective`, `assignee`, `reviewer` and `decisions`;
- a unique `T-NNNN` `id` matching the directory name;
- a known `status`, and a `reviewer` of `reviewer`, `founder` or `none`;
- every required `##` section of the contract template (all except the optional ones and `Changes`).

It also requires `result.md` for `in-review` and `done` tasks, and a `verification.md` with verdict `pass` or `pass-with-notes` for `done` tasks unless `reviewer: none`.

Frontmatter support is limited to single-line `key: value` pairs (lists inline as `[A, B]`, optional trailing `# comment`).

`contract-diff` compares every `work/tasks/*/contract.md` that exists at `BASE_REF` with the working tree of the current repository. It fails, naming `file:line`, if one differs in anything but its frontmatter `status:` line, or was deleted, renamed or replaced by a symlink. New contracts are allowed. Locally, use `git merge-base origin/main HEAD` as `BASE_REF` so that later changes on `main` are not reported.

Exit codes: 0 ok, 1 lint or contract-diff violations, 2 usage error (including no command, a missing `DIR` or an unknown `BASE_REF`). `board` does not validate; run `lint` for that.

The test suite's final count is a number of checks (assertions), not of test cases.

## CI

`scripts/ci-local` is the single definition of the checks. `.github/workflows/work-check.yml` runs `scripts/ci-local --no-merge` on every push and pull request, on `ubuntu-latest` only. The check name `work-check (ubuntu-latest)` is required on `main`: renaming the job or matrix blocks every merge. Steps:

1. `work-check lint` under the default bash.
2. Every `scripts/*.test.sh` under the default bash.
3. Lint and tests under `/bin/bash` 3.x: opt-in with `CI_LOCAL_BASH32=1` (macOS only), otherwise reported as N/A.
4. `shellcheck scripts/*` (a missing shellcheck is a failure).
5. `work-check contract-diff` against the base. With `--no-merge` the base follows the context: `HEAD^1` for `pull_request` and for `main` (the previous `main`); the merge-base with `origin/main` for any other branch (CI checks out full history for this). The context comes from `GITHUB_EVENT_NAME` and `GITHUB_REF_NAME`, else the checked-out branch; `--context pull_request|main|branch` overrides it.
6. When the tree has Python: `ruff check`, `ruff format --check` and `pytest`, through `uv run --locked` (a missing `uv`, a missing `pyproject.toml` or an outdated `uv.lock` is a failure). On GitHub, the workflow has to install a pinned `uv` before running `ci-local`.

Without `--no-merge`, it merges `HEAD` into `--base` (default `origin/main`) in a temporary worktree and runs the same steps there. It tests committed changes only and does not fetch. The temporary checkout is removed on success, failure and interrupt; if it cannot be removed, the run fails.

As more product code arrives (for example the dashboard), its checks are added to `scripts/ci-local` so CI and local runs stay identical.
