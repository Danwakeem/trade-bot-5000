# D-0014 Claude authors, OpenAI reviewer

Status: decided by the founder, 2026-12-02

## Decision

- Executive and architect: `claude-agent/opus`. Worker: `claude-agent/sonnet`. Reviewer: `openai/gpt-6.2-sol`.
- Reviewer and author stay on different model families when both have capacity. If one provider is rate-limited, delegate to the other with the subagent `model` override rather than waiting.
- Only subscription-backed providers. No pay-per-token API-key providers for the factory without founder approval.

These are the agents that build the bot. The bot's own trading models are in D-0004.
