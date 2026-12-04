# D-0030 Study dashboard: activity only until the run, always-on tunnel

Status: decided by the founder, 2026-12-04. Refines D-0011 and D-0012 for the shadow phase; amends D-0019's "remove as soon as no longer needed" for this one tunnel.

## Decision

- Agents build the web dashboard (D-0011 stack) now, for following study 1 while it runs.
- **Before the run it shows activity only**, per plan §6.2: session status and recorded or missed days, per-model decision counts, latency, timeouts, refusals, served identity, headline judgments, coverage toward the sample targets, and OpenRouter spend. It never shows P&L, returns, test statistics or p-values. The results view is enabled only after the final run.
- No HALT button during shadow mode, since there are no orders to halt. HALT is added with paper trading (D-0012).
- One OpenTunnel route stays up while study 1 runs, so the founder can check from anywhere. Agents remove it when the study ends. The URL is a secret and is never committed or written to records (D-0016, D-0019).
- The dashboard has its own password, chosen by the founder and shared through 1Password. Agents store it in `bot.env` without printing it. Logins are rate-limited (D-0012).

## Why

The founder wants to follow the experiment as it runs. Showing results before the run would undermine the pre-registered test.
