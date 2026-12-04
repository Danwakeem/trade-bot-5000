---
task: T-0011
author: worker
---

## Summary

A password-protected study dashboard that shows activity only (D-0030).

- `src/tradebot/dashboard/`: a separate Python process (stdlib HTTP server, no new Python dependencies), listening on 127.0.0.1 only: login, `GET /api/summary`, `GET /api/events` (SSE) and the built frontend.
- `web/`: Vite 8 + React 19.3.1, UI SDK `0.1.0-beta.23` (Tabs, Progress), shadcn-style components, pages Today, Models, News, Coverage, Spend, History. All versions exact; `pnpm-lock.yaml` committed.
- **Charts:** every chart is TanStack Charts (`@tanstack/charts` 1.5.0, exact), chosen by the founder. It worked with React 19 and the build; definitions are memoized.
- **Tunnel ownership:** `dashboard-tunnel` records a route only when opentunnel reports it has just added it, refuses `up` if another route already targets the port, and The state file records profile, tunnel ID (OpenTunnel has no per-route ID beyond its name), route name, hostname and target. `status` and `down` pass the recorded profile explicitly and act only on an exact match; otherwise they report "not found, state kept", exit non-zero and leave the file, which is deleted only after the route is confirmed gone. Offline tests include a pre-existing same-target route, a profile switch before `down`, a same-name same-port route in another profile, and a changed hostname or tunnel ID. Every presence check goes through one helper, `route_state` (present, absent or unknown): a failed, timed-out (30 s) or unparsed listing is unknown, never absent, with tests for each after removal and before it. A route removed by hand therefore leaves the file for someone to delete.
- **Trades toward 300:** deferred to T-0012 (session replay through the simulator), which provides a count-only readiness source; the page says "available once replay is wired (T-0012)".
- The test `test_one_session_end_to_end_with_real_threads` failed before 08:55 ET, also on `main`; fixed here with executive approval, with a second fixed-clock test.
- `scripts/dashboard` (serve, build, supervise, install, status, remove), `scripts/dashboard-tunnel` (up, status, down), `scripts/dashboard.test.sh`, a new `ci-local` step 7, README.

Other files: `tests/test_shadow.py`, `tests/test_dashboard_data.py`, `tests/test_dashboard_server.py`, `tests/dashboard_helpers.py`.

**It never opens or locks the recorder's database.** Even a read-only DuckDB open would hold a lock that makes the recorder's own open fail. The dashboard clones `decisions.duckdb` and its WAL (APFS `clonefile`, else a plain read) into a private temporary directory and opens the copy, at most once a minute and only while someone is looking. A torn copy keeps the last good view and sets `data_ok: false`.

## Acceptance criteria

1. **Tests and CI:** Python, frontend and shell tests pass offline and `scripts/ci-local` passes. GitHub checks: see the PR head.
2. **No results reach a response:** every outgoing JSON and SSE payload passes `allow.sanitize` at the server boundary: fixed fields; non-negative bounded integers; bounded finite floats; fixed words; real ISO dates and times; and a served identity only if it is exactly the (served model, provider) pair M0 pinned for that model, else `mismatch` or `unknown`. Anything else is dropped and counted (`dropped`, shown on the page). Per-call latency above 10 s or cost above $0.01 is left out of every figure and counted. Tests: a generated test sets every string and numeric column of every log table, every usage cost, and every leaf of the coverage and model-status files to result-like values (signed, huge, text) and checks none comes out; the reviewer's name-shaped identity on both endpoints; unlisted fields and out-of-type values. **Limit:** a number that lies inside an activity field's own range cannot be told from activity.
3. **Login:** constant-time compare of SHA-256 digests; after each attempt that is not a success the next is refused for 1 s, doubling to 60 s, per peer address (through the tunnel all visitors share one, so it is then global; no forwarding header is trusted); nothing is compared while waiting, refused attempts do not extend the wait, and 20 simultaneous attempts get one comparison. `__Host-session` cookie with HttpOnly, Secure, SameSite=Strict; 12 paths × 7 methods refused without a session or with a forged one; logout and expiry. Only `GET`/`POST /login` are public.
4. **Never blocks the recorder:** `test_reading_during_a_live_session_never_blocks_the_recorder` runs a fake recorder in another process that commits continuously and closes and reopens the database while the dashboard reads for 3 s. `test_the_shadow_directory_is_never_opened_by_duckdb_or_written` checks every `duckdb.connect` path and file hashes.
5. **Real data:** run through `scripts/dashboard` and `scripts/with-keys` (a dummy env file) against the main checkout's `data/`: unauthenticated API 401, login 303, summary and index 200, bound to 127.0.0.1, lowered priority; `data/shadow` and `data/manifest` unchanged. No shadow log exists there yet, so it shows today "waiting", no history and zero counts for the four models. After the review changes, a read-only summary of the real `data/` loads four pinned identities from M0, drops nothing and shows the same. Separately checked in headless Chrome at phone width with invented data: login, all six pages, charts render under the CSP; and a synthetic 168,000-call log summarises in under 0.1 s.
6. Only a dummy password and invented data are used; no URL, key or market data is committed. No tunnel was started and no launchd job installed.

## How to verify

```bash
uv run --locked pytest tests/test_dashboard_data.py tests/test_dashboard_server.py -q
bash scripts/dashboard.test.sh
(cd web && pnpm install --frozen-lockfile && pnpm typecheck && pnpm test && pnpm build)
scripts/ci-local            # after scripts/agent-git fetch origin
```

## Test output

`scripts/ci-local`:

```text
PASS  1 lint (default bash)
PASS  2 tests (default bash)
N/A  3 lint and tests (/bin/bash 3.x)
PASS  4 shellcheck
PASS  5 contract-diff
PASS  6 python (ruff, pytest)
PASS  7 dashboard frontend (types, tests, build)
ci-local: PASS

python: 1795 passed
dashboard.test.sh: 130 passed, 0 failed
web: Tests 6 passed (6)
```

## Founder actions

None. The executive, after merge, from the main checkout: add `DASHBOARD_PASSWORD` (8+ characters) to `bot.env`, then `uv sync --locked` is **not** needed (no new Python packages), then `scripts/dashboard build`, `scripts/dashboard install`, `scripts/dashboard-tunnel up`. No model spend.

## Limitations and follow-ups

- **Qualifying trades toward 300 are not shown** until T-0012.
- **Refusals are undercounted.** The recorder stores a refusal inside `answers` as `invalid_answer`; only a top-level refusal or error body is counted as "refusal", so that bucket means top-level errors and refusals. The page notes the former.
- The dashboard now reads `data/manifest/M0.json` (read-only) and keeps only the pinned identities. Without a readable M0 every served identity shows as `unknown`.
- History starts at the first recorded data, so a study whose first days were all missed does not show them.
- Holidays and half days are a fixed list in `summary.py` (no Alpaca key in the dashboard).
- Through the tunnel the login backoff is global: someone with the URL who keeps guessing can still make the founder wait, and may win each 60 s window; or tie up the 32 connection slots. Neither affects the recorder. Existing sessions are unaffected. A restart signs everyone out.
- Passwords under 8 characters are refused at start-up.
- Keys loaded by `with-keys` are removed from the dashboard's environment at start-up, but macOS still shows a process's initial environment to the same user.
- The log is copied and aggregated in full on each refresh; on APFS the clone is instant, and queries are capped at 1 thread and 256 MB.
- UI SDK `0.1.0-beta.24` was under a day old; pnpm's release-age policy flags it, so `beta.23` is pinned rather than exempting it. shadcn components are hand-written in its style; the shadcn CLI was not used.
- Without `pnpm` (GitHub runners), `ci-local` runs the pinned version through `npx`. It passed on GitHub with no workflow change.
- The Mac must be awake to be reached; only the shadow job keeps it awake.
- No in-app handling of a tunnel that stops; `dashboard-tunnel status` reports only whether the route is listed.
- `scripts/dashboard status` (the launchd job) prints "not loaded" for any `launchctl` failure, not only when the job is absent. It only displays; `dashboard remove` tells the two apart. Follow-up: report "unknown" there.

## Proposals

- Have the recorder store refusals inside `answers` distinctly (a later recorder task; not during study 1 without the founder's agreement).
