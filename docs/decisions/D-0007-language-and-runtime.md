# D-0007 Python 3.13 with uv; repository tooling in Bash

Status: decided by the founder, 2026-12-02

## Decision

- The bot, backtests and analysis: Python 3.13, managed with uv. Broker and data access through `alpaca-py`, Alpaca's official Python SDK.
- Repository tooling (`scripts/`): Bash targeting Linux (bash 5, as on the CI runners), POSIX utilities plus `git`. It should also work with Homebrew bash on macOS.
- The dashboard is TypeScript (D-0011); TypeScript is used nowhere else.

## Why

Python has the strongest data and statistics tools for the edge test, and Alpaca's best-maintained SDK. Asyncio is fast enough for a 1,500 ms budget; the model call dominates latency.

## Not yet decided

Libraries beyond these (for example, dataframe, HTTP and test libraries) are proposed in the first tasks that need them and recorded here or in a new decision if they are foundational.
