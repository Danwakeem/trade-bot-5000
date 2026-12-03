# D-0009 Runs on the founder's Mac

Status: decided by the founder, 2026-12-02

## Decision

During research and paper trading, the bot runs locally on the founder's Mac. No cloud resources.

## Consequences

- The Mac must be awake during market hours. Missed bars are logged as data gaps, never filled in silently.
- Keys stay on the founder's machine (see `README.md`).
- Always-on hosting is open (`OPEN.md`).
