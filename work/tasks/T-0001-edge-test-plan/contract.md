---
id: T-0001
title: Write the pre-registered edge-test plan
status: in-progress
objective: INIT-001
assignee: architect
reviewer: founder
decisions: [D-0001, D-0002, D-0003, D-0004, D-0005, D-0006, D-0008, D-0010, D-0016, D-0017, D-0018]
---

## Objective

Write the pre-registered plan for the net-edge test (D-0001) in `docs/research/edge-test-plan.md`, precise enough that the test can later be run mechanically with no judgment calls left. Propose the stop-loss and take-profit distances and the per-model threshold method for the founder to approve, and verify the open facts the plan depends on.

## Rationale

D-0001 requires the plan to be committed before the test touches evaluation data. Every later piece (harness, recorder, shadow mode, the test itself) implements this plan, so it comes first. The founder's merge of this PR is the act of pre-registration.

## Relevant decisions

- D-0001 Edge test: the plan (features, question, threshold method, trade rules, costs, baselines, statistic) is committed **before** the test runs; results are net of the quoted spread at entry and exit and regulatory fees on sells; the model must beat four baselines (buy-and-hold, random entries with the same number and length of trades, a simple momentum rule, and a fitted logistic-regression or gradient-boosting model on the same features and trade rules, trained only on pre-window data); every strategy is scored with and without news; pass mark is a one-sided bootstrap p < 0.05 against every baseline over at least 300 qualifying trades per model, reported with and without a multiple-comparison correction.
- D-0002 Symbols: SPY, QQQ, AAPL, MSFT, NVDA, AMZN, META, GOOGL, TSLA, AMD; regular hours only. PDT removal not verified for paper accounts.
- D-0003 Cadence: one decision per symbol per closed 1-minute bar; model call timeout 1,000 ms; order within 1,500 ms of bar close, otherwise skip and log.
- D-0004 Models: `typesafe/jev-1.14`, `cloudflare/clef-flash`, `liquid/d1.2`, `perplexity/pplx-decider-v1.3:free` via `POST https://openrouter.ai/api/alpha/decisions`; pinned, no fallback; any error, timeout, refusal or unexpected answer means no trade. The free model's daily request cap is unverified.
- D-0005 Question and orders: code computes returns over 1, 5 and 15 minutes, recent volatility, quoted spread, relative volume for the time of day, time of day, distance from VWAP; one `choice` question (up / down / flat over the next 5 minutes); act only when P(up) clears a per-model threshold set on held-out data; fixed-size limit entry, stop-loss, take-profit, 5-minute time exit; long only.
- D-0006 Risk limits: at most 2% of equity per position, at most 5 open positions, total exposure at most 10%, daily loss halt at 1%, flat before the close. The plan's trade simulation must respect these.
- D-0008 Spend: OpenRouter key capped at $15 per month; estimate about $8 per full backtest pass over all four models.
- D-0010 Data: free Alpaca Basic plan (historical bars from all exchanges since 2016, latest 15 minutes excluded; real-time IEX only); record which feed each result used.
- D-0016 Public repo: commit plans and aggregate results, never raw market data.
- D-0017 Window: evaluation data must be newer than every panel model; the window starts 2026-11-16 (release of `liquid/d1.2`); forward shadow mode grows the sample; the test runs once each model has 300 qualifying trades.
- D-0018 News: each model answers `material` (`noul`) and `tone` (`choice`: positive / negative / neutral) per headline; code builds news features for both the decision model and the fitted baseline; a headline is usable only from the time it would have reached the bot, never from `created_at`; headline text is untrusted.

## Scope

- `docs/research/edge-test-plan.md` (version 1), covering at least:
  - exact feature definitions and lookback windows, including news features and the arrival-time rule;
  - the exact Decisions API request for the price question and the news questions, including how untrusted headline text is marked;
  - trade rules: entry price and order type, size, a **proposed** stop-loss and take-profit with reasoning, the 5-minute time exit, how fills are simulated from 1-minute bars (including the case where stop and target fall in the same bar), and how D-0006 limits apply;
  - cost model: spread source and current SEC and FINRA fee rates with sources;
  - the four baselines specified precisely enough to implement, including the fitted model's training data, features and hyperparameter procedure;
  - the per-model threshold method: which held-out data, how the threshold is chosen, and how contamination of pre-window data is handled;
  - what a qualifying trade is, the test statistic, the bootstrap method (accounting for dependence between trades), the multiple-comparison correction and the full count of comparisons (models x news variants x baselines);
  - expected qualifying trades per day and the resulting timeline to 300 per model, and the OpenRouter cost of the backtest and of shadow mode against the D-0008 cap;
  - the outputs to be reported, including the "no edge" outcome.
- Verify these facts and record each with source URL and date, or mark it **unverified** and say what would settle it: whether Alpaca paper accounts still apply the pattern-day-trader rule; whether the free Basic plan includes historical and real-time news, typical headlines per symbol per day, and publication-to-delivery delay; whether the Basic plan's historical quotes give a usable spread for the cost model; the free panel model's daily request cap; whether Alpaca's terms allow publishing derived metrics.
- Proposals for the founder in `result.md`: stop-loss and take-profit distances, the threshold method, a replacement for the free model if its cap is too low, and anything else the plan needs decided.

## Non-goals

- No code, no running of tests, no data download, no API keys, no paid or authenticated API calls.
- Do not look at any market data, prices or news from 2026-11-16 onward. Reasoning about stop and target distances must rest on public, pre-window information (for example typical intraday volatility from published sources), not on evaluation-window data.
- Do not edit `docs/decisions/**`; propose changes in `result.md` instead.

## Acceptance criteria

1. `docs/research/edge-test-plan.md` exists and covers every item listed under Scope; each item is specific enough that two independent implementers would compute the same numbers.
2. Every external fact in the plan has a source URL and check date, or is explicitly marked unverified with what would settle it.
3. The plan is consistent with every quoted decision; any place where it needs to deviate or a decision is silent is listed under Proposals instead of silently resolved.
4. The plan contains no evaluation-window data or results.
5. `result.md` lists the founder's decisions to make, each with a recommendation and the tradeoff in plain English.
6. `scripts/work-check lint` and `scripts/ci-local` pass.

## Dependencies

None. T-0002 is being built in parallel and will adopt this plan's definitions in a follow-up task.

## Founder actions (optional)

Founder merges the PR (pre-registration). Founder approves or changes the proposed stop-loss, take-profit and threshold method; the executive records that as a new decision. No OpenRouter spend in this task.

## Threat model (optional; required for order, risk, key and evaluation work)

In scope: look-ahead bias (features, news arrival, threshold fitting), data snooping (seeing evaluation data before the plan is frozen), costs understated by optimistic fill rules, too many comparisons for the sample size, contamination of pre-window data used for thresholds and the fitted baseline. Out of scope: implementation bugs (T-0002 and later tasks).

## Reviewer definition of done (optional)

The reviewer checks that the plan is complete against Scope, internally consistent, consistent with the quoted decisions, free of look-ahead, and that every fact is sourced or marked unverified. Blocking: any ambiguity that would let the implementer choose a parameter after seeing results; any unsourced fact presented as verified. Suggestions: clarity and simplifications.

## Budget / stopping condition

Research and writing only, about 80 tool calls. If a fact cannot be verified within a few searches, mark it unverified and move on. If a decision gap blocks a coherent plan, write the plan with the gap marked as a founder choice and report it, rather than stalling.

## Changes

none
