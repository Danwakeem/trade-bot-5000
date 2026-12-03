---
task: T-0007
author: executive
---

## Summary

`scripts/shadow-schedule install|status|remove` manages two per-user LaunchAgents on the founder's Mac:

- `com.tradebot5000.shadow-session` runs `scripts/shadow-session` at 08:25 ET.
- `com.tradebot5000.after-close` runs `scripts/shadow-session after-close` at 16:25 ET.

Both run Monday to Friday, at local times converted from ET. The conversion is supported only for America/Chicago and America/New_York, and the script refuses any other zone. Logs append to `data/shadow/logs/DATE.log` and `DATE-after.log`. The jobs have no `KeepAlive` and no `RunAtLoad`. The runner already refuses non-session days, a missing M0 and a low OpenRouter balance.

## Acceptance criteria

1. Offline tests and shellcheck: `bash scripts/shadow-schedule.test.sh` passes 19 checks, shellcheck is clean, and `scripts/ci-local` passes.
2. Times and paths: the generated plists are tested for both zones (07:25/15:25 local in Chicago, 08:25/16:25 in New York), five weekdays, absolute paths and `plutil -lint`.
3. Clean removal: after `remove`, no plists remain and `status` reports both jobs as not loaded.

## How to verify

```bash
bash scripts/shadow-schedule.test.sh
shellcheck scripts/shadow-schedule scripts/shadow-schedule.test.sh
scripts/ci-local
```

## Founder actions

None.

## Limitations and follow-ups

- **Install timing:** the executive runs `install` only after T-0006's M0 is reviewed and merged.
- **Post-close check:** the D-0028 check is a separate OpenCode automation.
- **Mac availability:** launchd runs a missed calendar job when the Mac wakes. A Mac that is off at 08:25 ET misses that session. That is acceptable: it is a missed session, not a wrong one.

## Proposals

None.
