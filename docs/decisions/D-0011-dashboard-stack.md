# D-0011 Vite, React, shadcn/ui on UI SDK, served by Python

Status: decided by the founder, 2026-12-02

## Decision

- A CLI `status` command comes first: positions, P&L, halt state, last decision, model latency and spend.
- The web dashboard is a static app: Vite + React 19 + shadcn/ui built on Vercel's UI SDK (`@ui-sdk/react`, `@ui-sdk/core`), with pnpm. Docs: https://ui-sdk.dev/docs.
- The Python bot serves the built files and a read-only JSON and server-sent-events API over the decision log. One process, one port.
- The frontend holds no keys and talks only to the bot's own API.

## Notes

- UI SDK is in public beta (checked 2026-12-02); APIs may change. Pin versions.
- The dashboard shows positions, P&L against baselines, decisions, latency, refusals and timeouts, spend and drift alerts.
- The only action is HALT (D-0012).
