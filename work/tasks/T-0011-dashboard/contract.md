---
id: T-0011
title: Build the study dashboard (activity only) behind a password
status: in-review
objective: INIT-001
assignee: worker
reviewer: reviewer
decisions: [D-0010, D-0011, D-0012, D-0016, D-0019, D-0026, D-0030]
---

## Objective

A password-protected web dashboard, served by the Python bot, that lets the founder follow study 1 from a phone through an OpenTunnel link. Before the run it shows activity only.

## Rationale

The founder wants to follow the experiment while it runs (D-0030).

## Relevant decisions

- **D-0011.** Vite + React 19 + shadcn/ui on Vercel's UI SDK (`@ui-sdk/react`, `@ui-sdk/core`), built with pnpm and pinned. The Python bot serves the built files plus a read-only JSON and SSE API, on one process and one port. The frontend holds no keys.
- **D-0012.** The dashboard has its own password and rate-limited logins. TLS ends on the Mac. HALT is not part of this task (D-0030).
- **D-0030.** Before the run, show only:
  - session status and recorded or missed days;
  - per-model decision counts, latency, timeouts, refusals and served identity;
  - headline judgment counts;
  - coverage toward 20 sample days and 300 trades;
  - OpenRouter spend.

  Never show P&L, returns, test statistics or p-values. Plan §6.2 forbids exposing these before the run.
- **D-0016 / D-0019.** The tunnel URL is a secret and is never committed or written to records. Never commit raw data.
- **D-0026.** The password lives in `~/.config/trade-bot-5000/bot.env` as `DASHBOARD_PASSWORD`, loaded through `scripts/with-keys`.

## Scope

- **Read-only server.** A separate process from the shadow runner, so the dashboard can never block or slow study 1.
  - It reads `data/shadow/` (DuckDB opened read-only, or the coverage JSON and logs) without taking the recorder's write lock. While a session is running, it reads the live counts the recorder exposes, or snapshots, without contending.
  - It runs at low CPU priority.
- **API.** Counts and statuses only. Enforce this with an allow-list of fields, so P&L and similar values cannot leak through.
- **Login.**
  - Password check in constant time, with rate limiting.
  - Secure session cookie (HttpOnly, Secure, SameSite=Strict).
  - Every route is unauthenticated-deny by default.
  - No password, key or account detail is ever sent to the browser.
- **Frontend.** Mobile-friendly pages covering today, models, news, coverage, spend and history.
- **Commands.**
  - `scripts/dashboard` starts the server.
  - A launchd job keeps it up during the study, with restart on failure and backoff. It must not loop like the 2026-12-02 incident: use `ThrottleInterval` and give up after repeated failures.
  - `scripts/dashboard-tunnel up|down|status` manages the OpenTunnel route and stores the URL only in a local file under `~/.config/trade-bot-5000/`, never printed into logs or records.
- **CI.** Add the frontend build and tests to `scripts/ci-local`. Add tests for:
  - the allow-list;
  - the login, including rate limit and cookie flags;
  - the dashboard never opening the shadow database for writing;
  - concurrency with a running recorder, using a fake.

## Non-goals

- P&L or results views (after the run, in a later task).
- HALT.
- Any change to the recorder, the simulator or plan rules.

## Acceptance criteria

1. Python and frontend tests pass offline, and `scripts/ci-local` and the GitHub checks pass.
2. Tests show that no P&L, return, statistic or threshold can reach any API response.
3. Tests show the login protections, and that every route requires a session.
4. A test shows that the dashboard reading during a simulated live session never blocks the recorder's writes.
5. It runs locally against today's real `data/shadow/` (read-only), and result.md reports only that it works and what it shows, not the data.
6. No secret, URL or raw data is committed.

## Dependencies

- The founder's dashboard password arrives through a 1Password share. The executive stores it.
- Build and test with a dummy password.

## Founder actions (optional)

None. The executive installs the launchd job and the tunnel after review.

## Threat model (optional; required for order, risk, key and evaluation work)

In scope:
- results exposed before the run;
- login brute force and session theft;
- the password or keys reaching the browser or logs;
- the dashboard slowing or locking study 1's recorder;
- a restart loop;
- the tunnel URL being committed.

## Budget / stopping condition

About 150 tool calls. If over budget, deliver in this order and list the rest: API with allow-list and login, minimal frontend, launchd and tunnel scripts.

## Changes

- 2026-12-04 (founder): charts use TanStack Charts (`@tanstack/charts`, MIT, version pinned), not Recharts or the shadcn chart components.
- 2026-12-04 (executive): fix the existing time-of-day-dependent end-to-end test, which failed on main before 08:55 ET.
- 2026-12-04 (executive): progress toward 300 qualifying trades is deferred to T-0012, which replays sessions through the simulator and gives a count-only readiness source. Until then the page says it becomes available once replay is wired.
