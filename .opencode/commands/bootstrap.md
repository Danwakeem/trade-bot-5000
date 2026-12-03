---
description: Set up the software factory in this repo, starting with an architecture interview
agent: build
---

Set up the software factory for this project. Read `AGENTS.md` first. Work through the phases in order and say which phase you are in.

## Phase 1: read the source factory

Read, without modifying, `/Users/danwakeem/projects/spectral-plane`: `AGENTS.md`, `opencode.jsonc`, `.opencode/`, `work/README.md`, `scripts/`, `.github/workflows/`.

## Phase 2: architecture interview

Work out which decisions this project needs before it can be built, then ask me with the question tool. Do not answer them for me.

- Ask at most 4 questions per round, most consequential first. Later rounds depend on earlier answers.
- For each, give your recommendation first, marked "(Recommended)", with the tradeoff in plain English.
- "Decide later" is a valid answer. Record it as open, with what it blocks.
- Check current docs before offering options, and say what you could not verify.
- Cover at least these, and add any others you find:
  - Goal and success measure: how we will know a model has an edge, and against which baselines.
  - Market: stocks or crypto, which symbols, how often a decision is made, what "high speed" must mean in milliseconds.
  - Decision models: which OpenRouter models, version pinning, fallback, timeout, how to compare models, monthly spend cap.
  - What the model is asked (question types, input features) and how its answer becomes an order.
  - Risk limits: position size, daily loss limit, kill switch, behaviour on errors or stale data.
  - Language and runtime.
  - Where the bot runs.
  - Market data plan, storage of data and decision logs, replay and backtesting.
  - Monitoring and how I see what it is doing.
  - Where decisions and handoff notes live (files in this repo, or Notion).
  - Factory setup: which model providers the agents use, how independently they merge, what stays public.
- Finish with a summary of decided and open items, and ask me to confirm it.

Starting facts, checked 2026-12-02; re-verify before relying on them:

- OpenRouter has a Decisions API (`POST https://openrouter.ai/api/alpha/decisions`, marked alpha) that serves Jev and other decision models: https://openrouter.ai/docs/guides/features/decisions
- Jev latency has been reported at roughly 175–600 ms, which rules out high-frequency trading: https://ankush.one/blogs/jev-ai-agents/
- No evidence has been found that these models can predict prices. Treat that as the first thing to test.
- Alpaca's free data plan streams the IEX exchange only, for 30 symbols: https://docs.alpaca.markets/us/docs/about-market-data-api
- Alpaca paper trading ignores latency slippage, market impact, queue position and regulatory fees: https://docs.alpaca.markets/docs/paper-trading
- A model's training data may include the period used to test it. Evaluate on data newer than the model.

## Phase 3: build the factory

After I confirm the summary:

1. Write one short file per decision in `docs/decisions/`, with open ones listed in `docs/decisions/OPEN.md`.
2. Copy the generic parts from the source: `.opencode/agents/`, `.opencode/commands/resume.md`, `.opencode/skills/work-contract/`, `work/README.md`, `scripts/work-check`, `scripts/work-check.test.sh`, `scripts/ci-local`, `scripts/ci-local.test.sh`, `.github/workflows/work-check.yml`. Create `work/tasks/.gitkeep`.
3. Adapt every copied file to this project. Remove all Spectral Plane names, Notion URLs, principle and decision IDs, and its cloud and budget choices. Merge the permission rules into the existing `opencode.jsonc`; keep every deny rule already there. Update `AGENTS.md` and write `README.md`.
4. Keep the rule that the executive asks me about open architectural decisions before planning.
5. Finish with a search for "spectral" and "Danwakeem/spectral-plane"; there must be no leftover references apart from the source path in `AGENTS.md`.

## Phase 4: agent GitHub identity

Load the skill `github-agent-identity` and follow it. Repository `Danwakeem/trade-bot-5000`, app name `trade-bot-5000-agents`, config name `trade-bot-5000`. Tell me exactly what to click.

## Phase 5: hand over

Run `scripts/work-check lint` and every `scripts/*.test.sh`, and report the real output. Then give me:

- the commands for the first commit and push to `main`, which I run myself;
- the branch protection settings to apply on GitHub;
- which keys I need to create (Alpaca paper-only, OpenRouter with a credit limit) and where to put them;
- the first task you propose. I suggest testing whether a decision model has any edge on recorded data before placing paper orders.

Then tell me to start a new session so the new agents and permissions load.
