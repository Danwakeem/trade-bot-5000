---
task: T-0011
author: worker
---

## Summary

A password-protected study dashboard that shows activity only (D-0030).

- `src/tradebot/dashboard/`: a separate Python process (stdlib HTTP server, no new Python dependencies), listening on 127.0.0.1 only: login, `GET /api/summary`, `GET /api/events` (SSE) and the built frontend.
- `web/`: Vite 8 + React 19.3.1, UI SDK `0.1.0-beta.23` (Tabs, Progress), shadcn-style components, pages Today, Models, News, Coverage, Spend, History. All versions exact; `pnpm-lock.yaml` committed.
- **Charts:** every chart is TanStack Charts (`@tanstack/charts` 1.5.0, exact), chosen by the founder. It worked with React 19 and the build; definitions are memoized.
- `scripts/dashboard` (serve, build, supervise, install, status, remove), `scripts/dashboard-tunnel` (up, status, down), `scripts/dashboard.test.sh`, a new `ci-local` step 7, README.

Other files: `tests/test_dashboard_data.py`, `tests/test_dashboard_server.py`, `tests/dashboard_helpers.py`.

**It never opens or locks the recorder's database.** Even a read-only DuckDB open would hold a lock that makes the recorder's own open fail. The dashboard clones `decisions.duckdb` and its WAL (APFS `clonefile`, else a plain read) into a private temporary directory and opens the copy, at most once a minute and only while someone is looking. A torn copy keeps the last good view and sets `data_ok: false`.

## Acceptance criteria

1. **Tests and CI:** dashboard Python, frontend and shell tests pass offline. **`ci-local` does not fully pass at the time of writing**, because of one existing test that is not part of this task (below). GitHub checks will fail the same way until it is fixed or the time passes.
2. **No results reach a response:** `allow.py` lists every field and value kind; `build` enforces it and the server sends nothing if it refuses. Tests: poison values in every forbidden column and in extra coverage fields; hostile served/provider names; unlisted fields at seven depths; values of the wrong kind; no listed field name matches result, statistic, threshold, score or price words; a refused summary yields 500 on both API routes.
3. **Login:** constant-time compare of SHA-256 digests; 5 attempts per 15 minutes, global, nothing compared while locked, holds under 20 simultaneous attempts; `__Host-session` cookie with HttpOnly, Secure, SameSite=Strict; 12 paths × 7 methods refused without a session or with a forged one; logout and expiry. Only `GET`/`POST /login` are public.
4. **Never blocks the recorder:** `test_reading_during_a_live_session_never_blocks_the_recorder` runs a fake recorder in another process that commits continuously and closes and reopens the database while the dashboard reads for 3 s. `test_the_shadow_directory_is_never_opened_by_duckdb_or_written` checks every `duckdb.connect` path and file hashes.
5. **Real data:** run through `scripts/dashboard` and `scripts/with-keys` (a dummy env file) against the main checkout's `data/`: unauthenticated API 401, login 303, summary and index 200, bound to 127.0.0.1, lowered priority; `data/shadow` and `data/manifest` unchanged. No shadow log exists there yet, so it shows today "waiting", no history and zero counts for the four models. Separately checked in headless Chrome at phone width with invented data: login, all six pages, charts render under the CSP; and a synthetic 168,000-call log summarises in under 0.1 s.
6. Only a dummy password and invented data are used; no URL, key or market data is committed. No tunnel was started and no launchd job installed.

## How to verify

```bash
uv run --locked pytest tests/test_dashboard_data.py tests/test_dashboard_server.py -q
bash scripts/dashboard.test.sh
(cd web && pnpm install --frozen-lockfile && pnpm typecheck && pnpm test && pnpm build)
scripts/ci-local            # after scripts/agent-git fetch origin
```

## Test output

`scripts/ci-local` at about 00:40 ET:

```text
PASS  1 lint (default bash)
PASS  2 tests (default bash)
N/A  3 lint and tests (/bin/bash 3.x)
PASS  4 shellcheck
PASS  5 contract-diff
FAIL  6 python (ruff, pytest)
PASS  7 dashboard frontend (types, tests, build)

FAILED tests/test_shadow.py::test_one_session_end_to_end_with_real_threads
1 failed, 1704 passed
dashboard.test.sh: 27 passed, 0 failed
web: Test Files 1 passed (1), Tests 5 passed (5)
```

**The one failure is pre-existing and depends on the time of day.** It fails the same way on unmodified `origin/main` (723127b). The test builds a session around the current time, but stamps the news "subscription" message at `session.news_connect` (08:55 ET of that day). Before 08:55 ET that is in the future, so news is not covered and 4 of 8 price calls are made. In a throwaway checkout of `origin/main`, changing that stamp to `min(session.news_connect, clock.now())` (`tests/test_shadow.py`, one line) made it pass. Not applied here: outside this contract.

## Founder actions

None. The executive, after merge, from the main checkout: add `DASHBOARD_PASSWORD` (8+ characters) to `bot.env`, then `uv sync --locked` is **not** needed (no new Python packages), then `scripts/dashboard build`, `scripts/dashboard install`, `scripts/dashboard-tunnel up`. No model spend.

## Limitations and follow-ups

- **Qualifying trades toward 300 are not shown.** Nothing records them: readiness evaluations are not built. The page says so.
- **Refusals are undercounted.** The recorder stores a refusal inside `answers` as `invalid_answer`; only a top-level refusal or error body is counted as "refusal". The page says so.
- Holidays and half days are a fixed list in `summary.py` (no Alpaca key in the dashboard).
- The lockout is global (all visitors arrive from the tunnel), so someone with the URL can lock the founder out for 15 minutes at a time, or tie up the 32 connection slots. Neither affects the recorder. A restart signs everyone out.
- Passwords under 8 characters are refused at start-up.
- Keys loaded by `with-keys` are removed from the dashboard's environment at start-up, but macOS still shows a process's initial environment to the same user.
- The log is copied and aggregated in full on each refresh; on APFS the clone is instant, and queries are capped at 1 thread and 256 MB.
- UI SDK `0.1.0-beta.24` was under a day old; pnpm's release-age policy flags it, so `beta.23` is pinned rather than exempting it. shadcn components are hand-written in its style; the shadcn CLI was not used.
- Without `pnpm` (GitHub runners), `ci-local` runs the pinned version through `npx`. This is untested on GitHub until the PR runs; if the runner's Node is too old, the workflow needs a `setup-node` step (a governance file, not changed here).
- The Mac must be awake to be reached; only the shadow job keeps it awake.
- No in-app handling of a tunnel that stops; `dashboard-tunnel status` reports only whether the route is listed.

## Proposals

- Allow the one-line fix to `tests/test_shadow.py` (here or as its own task): until then every CI run between 00:00 and 08:55 ET fails.
- Have the recorder store refusals inside `answers` distinctly (a later recorder task; not during study 1 without the founder's agreement).
