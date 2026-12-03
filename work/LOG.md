# Executive log

Initiatives, proposals awaiting the founder, and lessons. Founder decisions themselves live in `docs/decisions/`. Public: never write keys, account details, balances or tunnel URLs here.

## Initiatives

| ID | Initiative | Status | Notes |
| --- | --- | --- | --- |
| INIT-001 | Find out whether decision models have any edge on recorded data | In progress | D-0001, D-0017, D-0018. No paper orders until a model passes. T-0001 (edge-test plan, architect) and T-0002 (offline harness, worker) started 2026-12-02; both founder-merged. |

## Proposals awaiting the founder

None yet. T-0001 will propose stop-loss and take-profit distances and the threshold method. Open questions are in `docs/decisions/OPEN.md`.

## Lessons

- 2026-12-02: A one-off setup job submitted with `launchctl submit` is restarted by launchd every time it exits, so a job ending in `opencode service start` restarted the OpenCode server about every 10 seconds (1,810 runs) and cut off every session. Symptom: "Interaction cancelled because the location shut down" and repeated "server restarted" messages; `shutdown started signal=SIGTERM` every ~10 s in `~/.local/share/opencode/log/opencode.log`. Fix: `launchctl remove <label>`. Never use `launchctl submit` for one-off jobs.
- 2026-12-02: When recreating `~/.config/trade-bot-5000/github-app.json` on a new machine, it needs `app_id` and `slug` (`agent-git` reads the slug; `bot_user_id` is filled in automatically). Check every field the wrappers read before asking the founder to write the file.
- 2026-12-02: `scripts/agent-identity.live-check` takes a *different* repository on purpose (it proves the token cannot reach it); `Danwakeem/spectral-plane` is the right argument.
