---
id: T-0004
title: Record live sessions in shadow mode
status: in-progress
objective: INIT-001
assignee: worker
reviewer: reviewer
decisions: [D-0001, D-0003, D-0004, D-0006, D-0008, D-0009, D-0010, D-0016, D-0017, D-0018, D-0021, D-0023, D-0025, D-0026]
---

## Objective

Everything needed to collect the edge test's primary sample: a historical downloader and a live shadow runner that, on each regular session, records IEX bars and quotes and Alpaca news with arrival times, takes each case's snapshot, asks the four panel models exactly as the pre-registered plan specifies, and logs every answer and the served identity. No orders are ever placed.

## Rationale

The approved plan (D-0025) makes **shadow sessions the only primary sample**, and its timeline assumes shadow mode from 2026-12-07; every missed session delays the earliest run (2027-01-05). This task is the critical path.

## Relevant decisions

- D-0001 / D-0025: the plan in `docs/research/edge-test-plan.md` is pre-registered and normative. Implement it as written; never choose a parameter it fixes. Where it is silent or ambiguous, stop and report rather than decide.
- D-0003: one decision per symbol per closed 1-minute bar; model timeout 1,000 ms; answers due by bar close + 1.5 s.
- D-0004 / D-0021: panel `typesafe/jev-1.14`, `cloudflare/clef-flash`, `liquid/d1.2`, `perplexity/pplx-decider-v1.2`, pinned, no fallback; record served `model` and `provider` with every answer.
- D-0006: paper only. Shadow mode places **no orders**; nothing in this task talks to a trading endpoint except, at most, the paper calendar/clock.
- D-0008 / D-0025: OpenRouter spend within the plan's §8.4 estimates (about $0.334 per full shadow session); check `GET /api/v1/key` before each session; 402, 403 and 429 are model-local failures.
- D-0009: runs on the founder's Mac.
- D-0010: Parquet for bars, quotes and news; DuckDB decision log; under gitignored `data/`; one engine.
- D-0016: never commit raw market data, decision logs or account details.
- D-0017 / plan §6.2: **no evaluation-window data download (2026-11-17 onward) and no shadow snapshot before M0 exists.** M0 is produced by T-0005; this task must enforce the gate, not create M0.
- D-0018: headline text is untrusted (third-party field); news stored with publication and arrival time; a failed news judgment never becomes "neutral".
- D-0023: `EXEC_FEED` = SIP (probe passed 2026-12-03); execution quotes are downloaded from SIP after each session; features use IEX (plan §1.1).
- D-0026: run anything that needs keys through `scripts/with-keys`; never print, log or commit a key.

## Scope

- Use `alpaca-py` (D-0007) for Alpaca market data; keep HTTP to OpenRouter in the existing `decision.py` client, updated to the plan.
- **Historical downloader**: bars, quotes (IEX and SIP) and news for given symbols and dates into `data/`, resumable and idempotent. It refuses any date on or after 2026-11-17 unless a valid M0 file exists (define the M0 file path and minimal format check with T-0005 in mind: `data/manifest/M0.json`, hash-checked).
- **Plan §2–§3 in code**: features (§2), headline judgments and news features (§2.1–2.2), price and news request bodies (§3.1–3.2), response classification (§3.3), endpoint pin and identity (§3.4). Replace T-0002's versions where they differ; keep them in one module each so T-0003 can import them.
- **Live shadow runner** for one regular session: IEX bar and quote stream for the D-0002 symbols, news stream connected from 08:55 ET (plan §2.1), receipt timestamps on everything, snapshot at bar close + 0.5 s, dispatch and eligibility per plan §4.1 steps 1 and 6, a separate news worker per model, decision log rows for every case including failures and reasons. Refuses to start without M0, outside a regular session, or if `GET /api/v1/key` shows the remaining limit below the session's estimate.
- **After-session job**: download that session's SIP and IEX execution quotes and the final bars; write a per-session coverage summary (counts only, plan §6.2 "internal P&L vs exposure").
- **One entry point** `scripts/shadow-session` (bash, runs through `scripts/with-keys`, keeps the Mac awake with `caffeinate` for the session, exits cleanly at the close) that the executive can schedule. Do not install schedules, launchd jobs or automations yourself.
- Offline tests with fakes and synthetic fixtures for the gate, snapshot timing, eligibility, identity, news arrival, failure logging and the after-session job.
- **Live smoke test** through `scripts/with-keys`, kept tiny: one symbol, a few bars of the current session (or a pre-window historical replay of the request path if the market is closed), at most $0.05 of OpenRouter spend, with M0 checks bypassed only by an explicit `--smoke` flag that writes to a separate smoke directory and never into the evaluation log. Report counts, latencies and served identities only.
- README section on running a session and where data lands.

## Non-goals

- The simulator, strategies, baselines and statistics (T-0003, later tasks).
- Calibration runs, thresholds, B4 fits and writing M0 (T-0005).
- Scheduling the runs, alerts, any order placement, any live endpoint.

## Acceptance criteria

1. `uv run pytest` and `scripts/ci-local` pass with no network and no keys; the GitHub check passes.
2. Tests show the downloader and the runner refuse window dates and shadow snapshots without a valid M0, and that `--smoke` cannot write into the evaluation log.
3. Tests show snapshot contents use only data received by bar close + 0.5 s, that late or unsent calls are ineligible per §4.1, that identity mismatches are logged and handled per §3.4 / §4.1, and that a failed news judgment is never neutral.
4. Request bodies match plan §3.1–3.2 exactly (tests compare against the plan's text), with headline text in the third-party field.
5. A live smoke test ran through `scripts/with-keys`: result.md reports counts, latencies, served identities and spend (no keys, prices or account details).
6. No raw data, logs or keys are committed.
7. `scripts/work-check lint` passes.

## Dependencies

T-0005 writes M0; this task only checks it. T-0003 runs in parallel on the simulator; do not edit its modules (`broker.py`, `engine.py`, `config.py`) beyond what the runner strictly needs, and say so in result.md if you must.

## Founder actions (optional)

None. Spend: at most $0.05 for the smoke test.

## Threat model (optional; required for order, risk, key and evaluation work)

In scope: data snooping (window data before M0), look-ahead in snapshots (data received after the cutoff), silent model substitution, key leakage into logs or errors, headline injection, a failure turned into a decision, overspend, the Mac sleeping mid-session, accidental order placement. Out of scope: the statistics.

## Reviewer definition of done (optional)

The reviewer runs the tests and probes the M0 gate, snapshot cutoff, eligibility, identity, news handling and key hygiene with its own inputs, and checks the smoke-test report. Blocking: any path to window data or a shadow snapshot without M0; any look-ahead; any key in output; any order path; request bodies that differ from the plan.

## Budget / stopping condition

About 200 tool calls. If the scope will not fit, deliver in this order and list the rest as follow-ups: plan §2–§3 modules, M0 gate and downloader, live runner, after-session job, `scripts/shadow-session`, smoke test.

## Changes

none
