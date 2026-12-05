# trade-bot-5000

A day-trading research bot on [Alpaca](https://docs.alpaca.markets/us/) **paper trading**. It asks fast decision models, reached through [OpenRouter's Decisions API](https://openrouter.ai/docs/guides/features/decisions), whether a stock is likely to rise over the next few minutes. Ordinary code decides whether to trade and enforces the risk limits.

**Status:** an offline replay harness (fake model, fake broker, synthetic data), the test plan's offline simulator and a shadow recorder exist. The recorder records live sessions and asks the panel models, placing **no orders**. The D-0006 limits are enforced in the simulator only: nothing places orders, and there is no kill switch. The first job is to test whether decision models have any edge at all.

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
| Spend | OpenRouter key capped at $20/month (D-0027) |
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
| `decision.py` | OpenRouter Decisions: §3.3 classification, endpoint pin, caller; and the harness client |
| `features.py`, `news.py`, `question.py` | the pre-registered features, news rules and requests (the harness's older placeholders sit above them) |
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

The replay reads `bars.parquet`, `quotes.parquet` and `news.parquet` from one directory; recorded data uses the layout under "Shadow sessions". The threshold, stop-loss and take-profit values in `tests/fixtures/replay.toml` are placeholders, not decisions. Regenerate the fixtures with `uv run python tests/fixtures/make_fixtures.py`.

## Shadow sessions (no orders)

The edge test's primary sample ([plan](docs/research/edge-test-plan.md)) is recorded live. Nothing here can place an order: the only trading-API request is the paper calendar.

```bash
scripts/shadow-session                        # today's session: start before 08:55 ET; exits at the close
scripts/shadow-session after-close            # at least 16 minutes after the close
scripts/shadow-session after-close --date 2026-12-07
scripts/shadow-session download --start 2026-10-01 --end 2026-10-15
scripts/shadow-session smoke --smoke          # tiny live check on pre-window data, about 5 minutes
```

- Every command runs through `scripts/with-keys`, and under `caffeinate` on macOS so the Mac does not idle-sleep. Keep it on power with the lid open. Nothing installs a schedule.
- **The M0 gate.** `run` and `after-close` refuse to start without a valid `data/manifest/M0.json` (written by a later task; format in `src/tradebot/gate.py`). It must be a plain file there, not a link. `download` refuses any date from 2026-11-17 without it. Every writer asks the same gate.
- Prices are exact decimals and sizes and volumes Python integers: parsed from the API's JSON text and stored as text, never through float.
- `run` also refuses a day that is not a regular session, a session that has closed, and an OpenRouter key without enough of its limit left for the session.
- `smoke` replays a pre-window day (default 2026-10-15) with assumed receipt times, calls the real models and checks the stream code against Alpaca's test stream. `--smoke` never unlocks window dates.

**Send timing** (plan §4.1 step 1.1: price calls leave within 100 ms of κ). The driver sleeps up to an event in 1 ms slices (macOS under launchd fires long timers up to 150 ms late) and only queues each model's calls. A sender thread per model writes them without blocking on connections that are already warm; a socket that cannot take its request by κ+100 ms is `unsent_late` and a model with no warm connection left is `unsent_no_connection`, for those calls alone. Each connection has its own thread for connecting, TLS and reading the answer; readiness is checked at κ−8 s and again at κ−2 s. In a session, automatic garbage collection is off and a full one runs at :30 of each minute. `tests/dispatch_load.py` measures the real path under load, using only loopback and no key, from synthetic quotes or a **copy** of a recorded day; it exits 1 if a call is missing, unsent or over its budget:

```bash
uv run --locked python tests/dispatch_load.py --bars 10 --recorded COPY/recorded/date=D --scale 2
```

The session job is also installed with `ProcessType` `Interactive`, which fires timers about 8 ms late instead of 140 ms; after a change to `scripts/shadow-schedule`, reinstall with `scripts/shadow-schedule install`. A run from a terminal does not show launchd's timer or CPU behaviour; judge timing changes by running it as a temporary launchd job with `ProcessType` `Standard` (the worse case) and `Interactive`.

Data lands under `data/` (gitignored, never commit it; `--data DIR` before the command, or `TRADEBOT_DATA`, moves it). Run it from the checkout whose `data/` you want to keep.

| Path under `data/` | What it holds |
| --- | --- |
| `market/{bars,quotes}/feed=*/date=*/SYM.parquet` | historical, final and execution (SIP, IEX) bars and quotes; a `.json` beside each marks it complete |
| `market/news/date=*/SYM.parquet` | historical headlines |
| `shadow/decisions.duckdb` | tables `runs`, `snapshots`, `calls`, `decisions`, `judgments`, `events` |
| `shadow/recorded/date=*/` | bars, quotes and headlines as the live streams delivered them, with receipt times |
| `shadow/coverage/DATE.json` | counts and coverage after the close, the hash of the sealed completion log (or `unsealable`, terminal after five retries); no prices, no P&L |
| `shadow/seals/DATE.completions.json` | the completion entries, sealed once before the execution download; outages are decided from this file only |
| `shadow/model_status.json` | which models are active, frozen or not tested, kept across sessions |
| `smoke/` | everything a smoke run writes; never part of the evaluation |

| Module in `src/tradebot/` | What it holds |
| --- | --- |
| `gate.py` | the M0 gate (`Permit`) and the smoke/evaluation separation |
| `redact.py` | removes credentials from everything printed, logged or stored |
| `shadow.py`, `runner.py` | the commands and the live session (plan §4.1 steps 1 and 6) |
| `stream.py`, `alpaca_data.py`, `download.py`, `store.py` | Alpaca streams and REST, Parquet files |
| `afterclose.py`, `shadowlog.py` | execution coverage and the decision log |

## Evaluating the sealed sessions (no orders)

```bash
scripts/evaluate-sessions          # after after-close; recomputes everything, safe to repeat
```

It replays every shadow session that after-close has recorded through the plan's simulator, reading outage status only from each session's sealed completion log (checked by hash). It needs M0 and uses the paper key for Alpaca's calendar. Run it outside session hours.

- **Counts** are printed and written to `data/shadow/readiness.json`: qualifying trades per decision strategy and sample-day status, toward 300 and 20. Until `data/manifest/M2.json` records the CAT fee they are labelled **provisional counts, not readiness**; official readiness evaluations (plan §7.6) are refused before then. B4-news is pending M1.
- **The founder's provisional page** ([D-0031](docs/decisions/D-0031-founder-provisional-view.md)) goes to `~/.config/trade-bot-5000/provisional.json` (owner-only). **Agents must never read, print or copy that file**, nor compute its values from real data in any other way. It holds only the D-0031 fields (`src/tradebot/provisional.py`), and only the dashboard reads it. Its values feed no rule, count or decision. The path is fixed: it is refused if anything below your home directory is a symbolic link or if it would lie in a git work tree. `--data` does not move it, so set `HOME` too for any run on synthetic data.
- **Start once.** `scripts/evaluate-sessions --init` creates `data/shadow/readiness-ledger.jsonl` before the first evaluation. Its first entry lists every session already recorded, with the hashes of its coverage record and seal. It refuses if any evaluation output already exists.
- **One ledger.** The ledger is a hash chain that is only ever extended: M0, M2, each session's retry or resolved state, and every readiness evaluation with its counts, sample and input hashes. An evaluation is never run again; S\* is the one that triggers, and nothing follows it. `data/shadow/readiness.json` (the counts) also records how long the ledger was. If either, or an expected input, is missing or altered, the command refuses. Never delete or edit them. **Recovering from having deliberately deleted all of them is a founder decision**, not something to run `--init` for.
- **Statuses.** Each session is pending, a sample day, excluded, unsealable or a refusal, by one table (`src/tradebot/status.py`) over recomputed coverage and support. A refusal means the files disagree or are missing. A day on which after-close never ran needs `scripts/shadow-session after-close --date D`.
- **A seal that stops matching** excludes its session from the evaluations not yet run; completed ones stand. A session not yet resolved also waits out the plan's retries. After S\* nothing changes; the final run's check fails instead.

The statistics and the final run (plan §7) are not built yet.

## Study dashboard

A password-protected page for following the shadow sessions ([D-0030](docs/decisions/D-0030-study-dashboard.md)). Before the final run it shows **activity only**: session status and recorded or missed days, per-model call and decision counts, latency, timeouts, refusals, served identity, headline judgment counts, sample days toward 20, qualifying trades toward 300 (counts only), and OpenRouter spend. Apart from the founder's page below, it never shows P&L, returns, statistics, thresholds, scores or prices. Every JSON and SSE summary payload passes the typed allow-list in `src/tradebot/dashboard/allow.py`; whatever fails is dropped and counted on the page. A served identity is shown only if it is exactly the one M0 pinned (otherwise `mismatch` or `unknown`).

```bash
scripts/dashboard build            # frontend into web/dist (pnpm); rebuild after changing web/
scripts/dashboard                  # serve on 127.0.0.1:8787; needs DASHBOARD_PASSWORD (8+ characters) in bot.env
scripts/dashboard install          # launchd job that keeps it up (also: status, remove)
scripts/dashboard-tunnel up        # one OpenTunnel route (also: status, down)
```

- It is a separate, low-priority process. It never opens or locks `data/shadow/decisions.duckdb`: it clones the file into a private temporary directory, at most once a minute and only while someone is looking, and opens the copy. Counts can lag a session by about a minute.
- The tunnel URL is a secret. It is stored only in `~/.config/trade-bot-5000/dashboard-tunnel`, never printed. `up` records the route's profile, tunnel ID, name and hostname; `status` and `down` use that profile, not the active one, and act only on an exact match, otherwise they report "not found, state kept" and fail. If opentunnel fails, times out or prints something unexpected, the answer is "unknown": nothing is added or removed and the state is kept. `up` refuses if another route already points at the port.
- Sessions are held in memory (a restart signs you out) and last 7 days. After a wrong password the next attempt is refused for 1 s, doubling to at most 60 s; through the tunnel this is shared by all visitors.
- If the server fails five times in a row the job gives up instead of looping; see `~/.config/trade-bot-5000/dashboard.log`.
- The **Provisional** tab is the founder's D-0031 view, behind the same password: per strategy and baseline, trade count and mean gross, spread, fee, model-cost and net bps per trade, labelled "not the test". It is served by its own route from the file `scripts/evaluate-sessions` writes; a file with any other field is refused whole. Agents never open this tab or call that route on the real dashboard.
- The Mac must be awake. The shadow job keeps it awake only during sessions.

## Calibration and the freeze manifest (no orders)

`scripts/calibrate` produces `data/manifest/M0.json`, which the shadow recorder requires (edge-test plan §6.2). It uses data from before the evaluation window only and refuses any request time at or after 2026-11-14T00:00:00Z.

```bash
scripts/calibrate download            # bars, news and quote windows; resumes; several hours
scripts/calibrate calls               # paid model calls (D-0008 cap; stops above $4)
scripts/calibrate freeze              # thresholds, the B4-no-news fit, then M0 (written once)
scripts/calibrate                     # all three; add --data DIR or set TRADEBOT_DATA
```

Re-running is safe: finished downloads and recorded calls are not repeated, and an existing M0 is never replaced. The operating system enforces that: files in `data/manifest/` are `0444` and the directory `0555`, and only `store.write_manifest` unlocks it, briefly, to add a file. If it finds the directory unlocked it refuses. It prints counts, statuses, spend and hashes only; thresholds, coefficients and call logs stay under `data/` (D-0016). Quotes are not downloaded in full: only the 5 seconds before each decision and label time, which gives the same `q_IEX`.

## Keys (never committed)

The bot will read its keys from `~/.config/trade-bot-5000/bot.env` (mode 600), outside the repository. Agents create it from sources the founder points to and load it only through `scripts/with-keys`, which refuses anything but the paper endpoint (D-0026). Keys are never printed or committed.

```bash
APCA_API_KEY_ID=...          # Alpaca *paper* account key
APCA_API_SECRET_KEY=...
APCA_API_BASE_URL=https://paper-api.alpaca.markets
OPENROUTER_API_KEY=...       # key with a $20 monthly credit limit (D-0027)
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
