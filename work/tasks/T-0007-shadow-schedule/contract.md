---
id: T-0007
title: Schedule shadow sessions and the after-close job
status: in-progress
objective: INIT-001
assignee: executive
reviewer: reviewer
decisions: [D-0009, D-0026, D-0028]
---

## Objective

A repository script that installs, checks and removes two per-user launchd jobs on the founder's Mac. One runs `scripts/shadow-session` before each regular session; the other runs `scripts/shadow-session after-close` after the close. Each job logs to `data/shadow/logs/`.

## Rationale

Shadow sessions are the edge test's only primary sample, and the founder is away from the computer (D-0026). The runner already refuses non-session days, a missing M0 and a low OpenRouter balance, so a weekday schedule is safe.

## Relevant decisions

- D-0009: the bot runs on the founder's Mac.
- D-0026: agents do the work, including scheduling it.
- D-0028: no third-party alerts. A scheduled check after each close reports missed sessions. The Mac stays awake.

## Scope

- `scripts/shadow-schedule install|status|remove`, which writes two LaunchAgents to `~/Library/LaunchAgents/`:
  - session at 08:25 ET;
  - after-close at 16:25 ET.

  Each uses `StartCalendarInterval` on weekdays, in the Mac's local time zone converted from ET, with no `KeepAlive` and no `RunAtLoad`. It refuses to install unless the local zone is America/Chicago or America/New_York, so the conversion is never guessed.
- `install` is idempotent and `remove` unloads and deletes both. `status` prints whether each job is loaded and its last exit code.
- Offline tests with a fake `launchctl` and a temporary HOME.

## Non-goals

- The D-0028 post-close check. That is an OpenCode automation the executive creates separately.
- Any change to the runner.

## Acceptance criteria

1. `bash scripts/shadow-schedule.test.sh` passes offline, shellcheck is clean, and `scripts/ci-local` passes.
2. The generated plists have the right times for both supported zones, absolute paths, and no `KeepAlive` or `RunAtLoad`.
3. `remove` leaves nothing behind.

## Dependencies

T-0006 (M0) must be merged before `install` is run for real. Installing earlier is harmless but noisy, since the runner refuses without M0.

## Budget / stopping condition

Small: about 30 tool calls.

## Changes

none
