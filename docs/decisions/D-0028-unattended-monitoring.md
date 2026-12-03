# D-0028 Unattended shadow sessions: no third-party alerts, a scheduled check

Status: decided by the founder, 2026-12-03. Settles the "alerts" question in `OPEN.md`.

## Decision

- No push, email or chat alerts through third-party services.
- After each regular session closes, a scheduled agent check confirms that the session was recorded (coverage counts only, never P&L, per the plan's §6.2) and reports missed or degraded sessions to the founder in the executive session.
- The bot runs on the founder's Mac (D-0009), which stays plugged in and awake (an HDMI dummy plug keeps it from sleeping). The session runner still asks macOS not to sleep while it runs, as a harmless safeguard.

## Why

The founder is away from the computer most of the day, and sending trading activity to a third party was the open concern. A missed session delays the edge test but costs nothing else, so a report after the close is enough.
