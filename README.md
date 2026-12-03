# trade-bot-5000

A day-trading research bot on [Alpaca](https://docs.alpaca.markets/us/) **paper trading**. It asks fast decision models, reached through [OpenRouter's Decisions API](https://openrouter.ai/docs/guides/features/decisions), whether a stock is likely to rise over the next few minutes. Ordinary code decides whether to trade and enforces the risk limits.

**Status:** an offline replay harness (fake model, fake broker, synthetic data) and the test plan's offline simulator exist. Nothing calls Alpaca or OpenRouter yet. The D-0006 limits are enforced in the simulator only: nothing places orders, and there is no kill switch. The first job is to test whether decision models have any edge at all.

## The question

Can a decision model, given a few price features and headline judgments, pick 5-minute trades in liquid US stocks better than:

1. buy-and-hold,
2. random entries,
3. a simple momentum rule,
4. a fitted statistical model on the same features,

after spread and fees, on data newer than the model? The test plan is written before the test runs. "No" is a likely and acceptable answer. Details: [D-0001](docs/decisions/D-0001-edge-test.md).

## Decisions at a glance

| | |
| --- | --- |
| Market | SPY, QQQ, AAPL, MSFT, NVDA, AMZN, META, GOOGL, TSLA, AMD, regular hours |
| Speed | one decision per 1-minute bar; order out within 1,500 ms or skip |
| Models | `typesafe/jev-1.14`, `cloudflare/clef-flash`, `liquid/d1.2`, `perplexity/pplx-decider-v1.2`, pinned, no fallback |
| Risk | 2% per position, 5 positions, 10% total exposure, 1% daily loss halts trading, long only, kill switch |
| Spend | OpenRouter key capped at $15/month |
| Stack | Python 3.13 + uv; dashboard in Vite + React + shadcn/ui on UI SDK |
| Runs on | the founder's Mac; remote view through OpenTunnel with a password |

All decisions: [`docs/decisions/`](docs/decisions/README.md). Open questions: [`docs/decisions/OPEN.md`](docs/decisions/OPEN.md).

## Set up a machine

```bash
git clone https://github.com/Danwakeem/trade-bot-5000.git && cd trade-bot-5000
scripts/doctor
```

`scripts/doctor` lists every tool and local file this repository needs, with an install hint for anything missing. `FAIL` means agents or the CI tooling won't work yet; `WARN` means it is only needed later (dashboard, tunnels). It reads no secrets: it checks only that the credential files exist and are owner-only.

On a new machine you also need:

1. **The agents' GitHub key.** Generate a separate one for each machine so you can revoke it on its own: GitHub → Settings → Developer settings → GitHub Apps → `trade-bot-5000-agents` → Private keys → Generate a private key. Save it as `~/.config/trade-bot-5000/github-app.pem` (`chmod 600`). Copy `github-app.json` from a machine that has it; it holds the App ID, nothing secret.
2. **The bot's keys** in `~/.config/trade-bot-5000/bot.env` (see below).
3. **OpenCode signed in** to the `claude-agent` and `openai` providers.

Then open OpenCode in the repository and run `/resume`. Run only one executive session and one bot at a time across all machines; hand off through `work/HANDOFF.md`. Market data and decision logs (`data/`) stay on the machine that recorded them; copy them over if needed.

## Replay offline

Needs [uv](https://docs.astral.sh/uv/) (it fetches Python 3.13 if needed). No keys, and no network once the packages are installed.

```bash
uv sync
uv run pytest
uv run tradebot replay --data tests/fixtures/market --config tests/fixtures/replay.toml
```

The replay uses a **fake model** (a toy momentum rule) and a **fake broker** on invented prices, so its trades mean nothing. It appends to `data/decisions.duckdb` (gitignored; change with `--log`), tables `decisions` (one row per symbol per minute, including skipped bars and why), `trades` and `news`.

With `use_news = true`, a failed, refused or unknown headline judgment means no trade for that symbol while the headline is within 60 minutes. Budgets, timeouts and data ages are measured on a monotonic clock; if the wall clock moves more than 250 ms from where it was at start-up, every bar is skipped (`clock_drift`) until the process is restarted or the clock returns. A bar that fails validation (future, more than 5 s old, drifted or mismatched) never reaches the broker, and orders go through one gate (`Engine._submit_gate`). The fake broker fills nothing from a minute that was already under way when the order was submitted.

| Module in `src/tradebot/` | What it holds |
| --- | --- |
| `engine.py` | the decision loop, the 1,500 ms budget and the 5 s staleness check |
| `decision.py` | fail-closed OpenRouter Decisions client; assumptions about the alpha API are marked there |
| `features.py`, `news.py`, `question.py` | features and question wording (placeholders until the test plan) |
| `broker.py` | T-0002's fake broker with bar-based fills: **not** used by the test plan (§4.5) |
| `market.py`, `datasource.py` | Parquet schemas (`bars`, `quotes`, `news`) and the replay data source |
| `declog.py` | DuckDB decision log |

### The test plan's simulator

[`docs/research/edge-test-plan.md`](docs/research/edge-test-plan.md) §4.1 is implemented, offline, by modules that take recorded or synthetic events as input. There is no command for it yet, and it prints no P&L (plan §6.2). The replay command above does **not** use it.

| Module in `src/tradebot/` | What it holds |
| --- | --- |
| `simulator.py` | the event procedure (§4.1): quote fills, stops, targets, exits, daily-loss halt, freezes, limits |
| `strategies.py` | decision-model and momentum (B3) strategies, the threshold rule, random entries (B2) |
| `sessions.py`, `support.py`, `costs.py` | timeline, support and sample days (§1.7), fees (§4.3) |
| `schedule.py` | when M1 is sealed and when the test runs (§6.2, §7.6), as rules over counts |

Recorded data goes in `data/` as `bars.parquet`, `quotes.parquet` and `news.parquet`; there is no recorder yet. The threshold, stop-loss and take-profit values in `tests/fixtures/replay.toml` are placeholders, not decisions. Regenerate the fixtures with `uv run python tests/fixtures/make_fixtures.py`.

## Keys (never committed)

The bot will read its keys from `~/.config/trade-bot-5000/bot.env` (mode 600), outside the repository. Agents create it from sources the founder points to and load it only through `scripts/with-keys`, which refuses anything but the paper endpoint (D-0026). Keys are never printed or committed.

```bash
APCA_API_KEY_ID=...          # Alpaca *paper* account key
APCA_API_SECRET_KEY=...
APCA_API_BASE_URL=https://paper-api.alpaca.markets
OPENROUTER_API_KEY=...       # key with a $15 monthly credit limit
DASHBOARD_PASSWORD=...
```

The bot refuses to run against any endpoint other than `https://paper-api.alpaca.markets`.

## How it is built

The code is written by a small factory of AI agents in [OpenCode](https://opencode.ai), adapted from an existing setup:

- **executive** (default agent) plans work, asks the founder about open decisions and keeps the records;
- **architect** researches and designs evaluations;
- **worker** implements one task per branch and PR;
- **reviewer**, from a different model family, verifies each PR independently.

Agents act on GitHub as `trade-bot-5000-agents[bot]`. Nobody pushes to `main`; agents merge every PR once CI is green and the independent reviewer passes it (D-0024). See [`work/README.md`](work/README.md).

Start a session with `/resume`.

## Checks

```bash
scripts/doctor                # what this machine is missing
scripts/work-check lint       # validate task records
scripts/ci-local              # every CI check, on the merge with origin/main
bash scripts/work-check.test.sh
bash scripts/ci-local.test.sh
uv run pytest
```

Requires `bash` 5, `git`, `shellcheck` and `uv`.

## Not financial advice

This is a research project on simulated money. Paper fills ignore slippage, market impact, queue position and regulatory fees.
