# D-0026 Agents do the work, including work that needs keys

Status: decided by the founder, 2026-12-03. Supersedes the "founder action" rule for keys in `AGENTS.md` and the agent definitions.

## Decision

- The founder directs; agents do all the work. Agents ask the founder only for decisions (architecture, spending beyond what is approved, risk limits, live trading, symbols, models), never to run commands, copy files or click buttons that an agent can do.
- Agents set up the bot's keys in `~/.config/trade-bot-5000/bot.env` (mode 600) from sources the founder points to, and run work that needs them: probes, recording market data and news, calls to the panel models, and shadow mode. Paper trading follows only after the edge test passes (D-0001).
- Keys reach a command only through `scripts/with-keys`, which loads `bot.env` into that one command's environment and refuses anything but the paper endpoint and a paper key.
- Unchanged: keys are never printed, logged, pasted into chat, committed or sent anywhere except the service they belong to; paper trading only (D-0006); OpenRouter spend stays within the approved cap and the contract's estimate (D-0008, D-0025); nothing in D-0016's local-only list is committed.
- Per-agent rules no longer block routine work: the worker may edit `.github/`, and the architect may edit `scripts/`.

## Why

The founder is away from the computer most of the day. Handing commands to the founder stalled the work for hours on actions an agent could do safely.

## Accepted risks

- Keys sit on disk where agents can load them. A model provider sees commands that use the keys, not the key values, as long as agents follow the rules above.
- An agent mistake could spend OpenRouter credit, bounded by the key's monthly limit.
