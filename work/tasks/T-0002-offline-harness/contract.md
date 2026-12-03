---
id: T-0002
title: Build the offline replay harness on fixtures and fakes
status: in-progress
objective: INIT-001
assignee: worker
reviewer: founder
decisions: [D-0003, D-0004, D-0005, D-0006, D-0007, D-0008, D-0010, D-0016, D-0018]
---

## Objective

A Python 3.13 / uv project that replays recorded 1-minute bars through one engine with a swappable clock, data source and broker, computes the D-0005 features, asks a fail-closed decision client, simulates orders on a fake broker and writes every decision to a DuckDB log. Everything runs offline on small committed fixtures; no keys and no network.

## Rationale

The edge test, shadow mode and paper trading all run on this one engine (D-0010). Building it on fakes now lets the founder record data and run the test as soon as the plan (T-0001) is approved, without anything in this task needing a key.

## Relevant decisions

- D-0003 Cadence: one decision per symbol after each 1-minute bar closes; the model call times out at 1,000 ms; the order is submitted within 1,500 ms of the bar close, otherwise skip the bar and log why. Log feature-build, model-call and order-submit latency for every decision.
- D-0004 Models: Decisions API `POST https://openrouter.ai/api/alpha/decisions`; pinned IDs `typesafe/jev-1.14`, `cloudflare/clef-flash`, `liquid/d1.2`, `perplexity/pplx-decider-v1.3:free`; never `-latest` aliases; record the `model` and `provider` returned with every answer, and a change is an alert; **no fallback**: error, timeout, refusal, missing or unexpected answer means no decision, so no trade.
- D-0005 Question: code computes returns over 1, 5 and 15 minutes, recent volatility, quoted spread, relative volume for the time of day, time of day and distance from VWAP; the model never does arithmetic; one `choice` question (up / down / flat over the next 5 minutes); code reads the probability of "up" and acts only above a per-model threshold; fixed-size limit entry with stop-loss, take-profit and a 5-minute time exit; long only.
- D-0006 Fail closed: market data older than 5 seconds, a model error, timeout, refusal or unknown answer means no new trades. (Risk-limit enforcement and the kill switch are a later task.)
- D-0007 Stack: Python 3.13 managed with uv; libraries beyond `alpaca-py` are proposed by the first task that needs them.
- D-0008 Spend: a `402` or `403` from OpenRouter means no decision, so no trade; it is logged.
- D-0010 Data: Parquet for bars and quotes, DuckDB decision log (timestamp, symbol, features, question hash, model ID and served version, probabilities, latency, cost, and what code did and why), all under gitignored `data/`; one engine for backtest, replay and paper with swappable clock, data source and broker; tests use small committed fixtures and fakes, never live services.
- D-0016 Public repo: fixtures must be small and synthetic or anonymized, never raw market data; nothing account-specific is committed.
- D-0018 News: headlines stored with both publication time and arrival time, and usable only from arrival; headline text is untrusted and goes in a field marked as third-party text; a refusal or unknown news answer means "no news feature", not "neutral".

## Scope

- uv project for Python 3.13 (package, `pyproject.toml`, lockfile, pytest). Keep dependencies minimal and list each one with its reason under Proposals in `result.md`.
- Data layout and loaders: Parquet schemas for bars, quotes and news (news with `created_at` and `received_at`), under gitignored `data/`; small synthetic fixtures under the test tree.
- Feature computation for the D-0005 features, using only data available at the bar close. Feature definitions may change once T-0001 lands; keep them in one module so they're easy to swap.
- Engine with injectable clock, data source, decision client and broker. Replay mode over fixtures. It enforces the D-0003 budgets against the injected clock, and skips and logs bars that miss them.
- Fake broker: fixed-size long limit entry, stop-loss, take-profit and 5-minute time exit, filled from 1-minute bars with a conservative rule (if stop and target are both inside one bar, the stop fills). Stop and target distances and thresholds are configuration, not constants; no real values are decided yet.
- Decision client for the OpenRouter Decisions API, behind an interface with an injectable HTTP transport: pinned model IDs only; 1,000 ms timeout; fails closed on error, timeout, refusal, non-2xx (including 402 and 403), malformed or unexpected answers; records served model and provider and flags a mismatch. The API key is read from an environment variable at call time and never logged, stored or included in errors. Base the request and response shape on OpenRouter's documentation and cite it; where the alpha docs are unclear, isolate the assumption in one place and note it in `result.md`.
- DuckDB decision log with the D-0010 columns, one row per decision including skipped and failed ones, with the reason.
- Add the Python checks (tests, plus a linter if you add one) to `scripts/ci-local` so CI runs them. If CI needs a workflow change (for example installing uv), keep it minimal; that change is why this PR is founder-merged.
- README section on running the tests and the replay locally.

## Non-goals

- No real Alpaca client, data recorder, WebSocket or REST calls, and no use of any key. Recording and the real broker are later tasks.
- No risk-limit enforcement, kill switch or HALT (later task, founder-merged).
- No edge-test statistics, baselines or thresholds (wait for T-0001).
- No dashboard.
- No network access in tests.

## Acceptance criteria

1. `uv run pytest` passes in a clean checkout with no network and no keys in the environment; `scripts/ci-local` and the GitHub `work-check (ubuntu-latest)` run include the Python tests and pass.
2. A test shows no feature uses data from after the bar close (for example, changing any later bar does not change the features).
3. Tests show the decision client returns "no decision" for each of: timeout, connection error, 402, 403, other non-2xx, malformed body, refusal, unknown choice, unpinned or unexpected served model; and that the API key never appears in logs, the decision log or exception text.
4. Tests show a news item is invisible to features before its `received_at`, and that an unknown news answer yields no news feature rather than neutral.
5. A replay over the fixtures produces a DuckDB log with one row per symbol per bar, including skipped bars with their reason and the served model fields, and fake-broker trades that follow the stop-first fill rule, which a test checks.
6. A test shows a bar whose decision exceeds the 1,500 ms budget on the injected clock is skipped and logged.
7. No raw market data, keys or account details are committed; `data/` is gitignored.
8. `scripts/work-check lint` passes.

## Dependencies

None. T-0001 runs in parallel; a follow-up task aligns features, question wording and fill rules with the approved plan.

## Founder actions (optional)

Founder merges the PR (it handles the OpenRouter key and may change `.github/workflows`). No OpenRouter spend: nothing in this task calls a real API.

## Threat model (optional; required for order, risk, key and evaluation work)

In scope: look-ahead bias in features and news; a failure or unknown answer turned into a trade; silent model substitution; the key leaking into logs, errors or the decision log; headline text treated as instructions; tests that pass by touching the network. Out of scope: the live or paper broker, risk limits, the kill switch.

## Reviewer definition of done (optional)

The reviewer runs the tests and the replay, then probes the fail-closed paths and the look-ahead guard with its own adversarial inputs. Blocking: any path where an error or unknown answer can produce a trade; any look-ahead; any key exposure; network access in tests; CI not running the Python tests. Suggestions: structure, naming, dependency choices.

## Budget / stopping condition

About 150 tool calls. If the scope will not fit, deliver in this order and list what is left as follow-ups in `result.md`: project and CI, features, decision client, engine and fake broker, decision log, README.

## Changes

none
