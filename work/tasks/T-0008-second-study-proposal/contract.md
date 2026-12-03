---
id: T-0008
title: Propose a second study on mid-cap, news-driven stocks
status: in-progress
objective: INIT-001
assignee: architect
reviewer: reviewer
decisions: [D-0001, D-0002, D-0004, D-0008, D-0010, D-0016, D-0017, D-0018, D-0021, D-0025, D-0026, D-0027]
---

## Objective

A decision-ready proposal for a second pre-registered study, run alongside the first. It tests the same four decision models on a universe where an edge is more plausible: mid-cap stocks with real news flow, possibly limited to news or event moments. The founder decides from the proposal whether to start it, and when, possibly partway through the first study.

## Rationale

The first study (plan v1.2) uses ten of the most efficiently priced US stocks and ETFs. That makes it a clean but hard test, and "no edge" is the likely result. The founder wants to know whether these models could make money live. Less-efficiently priced, news-driven stocks are a more plausible place for an edge, but they cost more to trade (wider spreads) and the free data covers them less well.

## Relevant decisions

- D-0002: the symbols are the founder's decision. This task proposes; it does not decide.
- D-0001 / D-0025: any study is pre-registered, net of costs, against the same four baselines, with a written plan before any results.
- D-0017: evaluation data must be newer than every model; the window starts after the newest panel model's release.
- D-0010: the free Alpaca plan gives IEX-only real-time quotes and 30 WebSocket symbols. Algo Trader Plus ($99/month) is an open spending decision.
- D-0018: headline judgments become features, and every strategy is tested with and without news.
- D-0008 / D-0027: OpenRouter cap is $20/month. The first study uses about $0.16–0.33/day.
- D-0016: public repo. Don't commit raw market data or anything account-specific.
- D-0026: agents may run key-needing probes through `scripts/with-keys`.

## Scope

Write `docs/research/second-study-proposal.md` covering:

1. **Universe options.** Two or three candidate ways to pick about 10–20 symbols. Examples: mid-caps by market cap and volume band; names with the most Alpaca headlines; an earnings-day or news-triggered event design. Each rule must be mechanical and fixed in advance, and must not be chosen by looking at returns.
2. **Data feasibility on the free plan, measured.** For each candidate set, measure on **pre-window dates only** (on or before 2026-11-13): IEX quote density and staleness at 1-minute bar closes, typical IEX spread in basis points, and headlines per symbol per day. Use `scripts/with-keys`. Counts and summary statistics only; never prices or outcomes. Say whether the free data is good enough or whether Algo Trader Plus would be needed, and state that spending decision plainly.
3. **Costs and economics.** Expected spread cost per trade compared with the edge the test could detect at a realistic sample size; OpenRouter cost per day; whether $20/month covers both studies running together.
4. **Design.** What carries over unchanged from plan v1.2 (simulator, baselines, statistics, risk limits) and what must change: symbol list, possibly news-triggered decisions instead of every bar, the window start, and the sample size or timeline.
5. **Running alongside study 1.** How to start mid-study without disturbing study 1's pre-registration or sample: the 30-symbol WebSocket limit, shared API rate limits, OpenRouter budget, separate data and manifest directories, and separate plans and M0s.
6. **Recommendation.** One recommended option, plus alternatives, each with the tradeoff in plain English, and a short list of founder decisions with defaults.

## Non-goals

- No model calls (no OpenRouter spend).
- No data from 2026-11-14 onward. Don't look at returns or outcomes for any candidate symbols in any period. Selection must not be informed by performance.
- No changes to study 1, its plan or its code.
- This is not the pre-registered plan for study 2. That comes after the founder chooses.

## Acceptance criteria

1. The proposal covers items 1–6. Every measured number gives its method and date range and is pre-window only.
2. Every external fact has a source URL and check date, or is marked unverified.
3. No returns or outcomes were looked at. result.md states what was downloaded, which fields were read and confirms this.
4. Nothing data-derived beyond counts and summary statistics is committed.
5. `scripts/work-check lint` and `scripts/ci-local` pass.

## Dependencies

None. Study 1's calibration download is running; keep request rates low enough not to slow it (Alpaca allows 200 historical calls/minute in total, and study 1 uses about 175/min until about 02:00 UTC 2026-12-04). Defer heavy probes until after that, or stay under about 20 calls/minute.

## Founder actions (optional)

Choose an option, or "not now", after reading the proposal.

## Threat model (optional; required for order, risk, key and evaluation work)

- Selecting symbols by looking at past returns, which is data snooping.
- Contaminating study 1, through shared rate limits or by touching its data or manifest.
- Understating spread costs for less liquid names.
- Committing market data.
- Key leakage.

## Reviewer definition of done (optional)

The reviewer checks that the selection rules are mechanical and outcome-free, that the measurements are pre-window and reproducible from the stated method, that the cost-versus-detectable-edge reasoning is sound, and that the concurrency plan can't disturb study 1.

## Budget / stopping condition

About 60 tool calls. If data feasibility can't be measured within budget, say what's missing and how to measure it.

## Changes

- 2026-12-03 (founder): willing to buy tools and flexible on budget if something plausibly gives an edge with clear returns. Scope widened to include paid data, news, model and hosting options, each with cost, mechanism and how the study would show whether it paid for itself. Purchases remain founder decisions.
