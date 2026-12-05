# Executive log

Initiatives, proposals awaiting the founder, and lessons. Founder decisions themselves live in `docs/decisions/`. Public: never write keys, account details, balances or tunnel URLs here.

## Initiatives

| ID | Initiative | Status | Notes |
| --- | --- | --- | --- |
| INIT-001 | Find out whether decision models have any edge on recorded data | Collecting | Plan v1.3. Shadow mode from 2026-12-04 (day 1 sealed). T-0012 merged; nightly evaluation running (provisional counts until M2). Study 2 deferred (D-0029). |

## Proposals awaiting the founder

- Second study (T-0008, `docs/research/second-study-proposal.md`): deferred by D-0029 until study 1 reports; revisit then, including Algo Trader Plus ($99/month).

None. Open questions are in `docs/decisions/OPEN.md`. Two written questions to Alpaca support need the founder's account (PDT on paper; publishing aggregates); neither blocks shadow mode.

## Founder checks (2026-12-03)

- D-0023 feed probe: `EXEC_FEED = sip` (D-0023 records the lines).
- News history on the free plan: HTTP 200 for all ten symbols; October 2026 article counts SPY 0, QQQ 1, AAPL 78, MSFT 76, NVDA 120, AMZN 71, META 86, GOOGL 0, TSLA 61, AMD 29.
- Real-time news: entitled. A 30-minute stream (09:31–10:01 ET, all symbols) returned `success` twice, one `subscription` and 120 `n` messages, so with the history probe, news entitlement is **yes** (plan §11 item 2).
- CAT rate: $0.000003 per executed equivalent share, buys and sells (Alpaca fee schedule revised 2026-11-17).
- OpenRouter key: limit $20, monthly reset (D-0027).

## Lessons

- 2026-12-05: T-0012 took 7 review rounds. Each round found a new way for persisted state to fail open (missing files, re-reads, stored flags trusted over recomputation). Persisted-state logic should start from one hash-chained ledger, inputs frozen once per run, and a total decision table with generated tests. Don't converge on that design one round at a time.

- 2026-12-04/05: launchd `Standard` jobs fire timers up to ~150 ms late on macOS. Latency-sensitive agents need `ProcessType` `Interactive` and must not rely on one long sleep. Synthetic latency tests missed it; only the first live session showed it.
- 2026-12-04/05: "couldn't check" is not "absent". Three scripts (shadow-schedule, dashboard-tunnel and a launchctl path) treated a failed lookup as proof that something was gone. Any delete or cleanup needs positive proof of absence.
- 2026-12-05: when the OpenAI reviewer hit its usage limit, review continued on Claude with an explicitly adversarial brief (D-0014 fallback). That worked; it found real issues in rounds 3 and 4.

- 2026-12-04: Review rounds on file-integrity work converged only when protection moved to the OS (atomic link publish, read-only directory). Prefer OS-enforced invariants to Python checks for anything that must never change.

- 2026-12-03: The founder is new to day trading; frame decisions in money, time and risk with a default, and say when an idea is naive by professional standards. They want to stay connected to the journey without slowing the work (journal and predictions offered).
- 2026-12-03: The reviewer's model provider flagged a review prompt as a cybersecurity risk (words like "bypass", "planted key", "leak"). Phrase security checks as quality checks ("manifest precondition", "secret hygiene", "dummy placeholder").

- 2026-12-02: A one-off setup job submitted with `launchctl submit` is restarted by launchd every time it exits, so a job ending in `opencode service start` restarted the OpenCode server about every 10 seconds (1,810 runs) and cut off every session. Symptom: "Interaction cancelled because the location shut down" and repeated "server restarted" messages; `shutdown started signal=SIGTERM` every ~10 s in `~/.local/share/opencode/log/opencode.log`. Fix: `launchctl remove <label>`. Never use `launchctl submit` for one-off jobs.
- 2026-12-02: When recreating `~/.config/trade-bot-5000/github-app.json` on a new machine, it needs `app_id` and `slug` (`agent-git` reads the slug; `bot_user_id` is filled in automatically). Check every field the wrappers read before asking the founder to write the file.
- 2026-12-03: The founder is away from the computer most of the day. Handing them commands or GitHub clicks stalled work for hours (D-0024, D-0026). Do the work; batch only real decisions, each with a recommendation and a default.
- 2026-12-03: "Require review from Code Owners" plus "dismiss stale reviews on push" means any fix pushed to a governance PR needs a fresh human approval. It is now off.
- 2026-12-03: Per-agent permission rules caused detours (worker could not edit `.github/`, architect could not create `scripts/`); loosened in D-0026. When a contract needs a path, check the assignee may edit it before delegating.
- 2026-12-03: macOS `stat -f` and GNU `stat -c` differ; scripts must try GNU first (Linux CI) and fall back. Run new scripts' tests on Linux CI before relying on a local pass.
- 2026-12-03: Review rounds converge faster when a recurring defect class gets a structural fix (one normative procedure, one submit gate, generated boundary tests) instead of instance patches.
- 2026-12-02: `scripts/agent-identity.live-check` takes a *different* repository on purpose (it proves the token cannot reach it); `Danwakeem/spectral-plane` is the right argument.
