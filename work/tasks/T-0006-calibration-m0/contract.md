---
id: T-0006
title: Run calibration, fit B4-no-news and write M0
status: in-progress
objective: INIT-001
assignee: worker
reviewer: reviewer
decisions: [D-0001, D-0004, D-0008, D-0016, D-0017, D-0018, D-0021, D-0023, D-0025, D-0026, D-0027]
---

## Objective

Produce the M0 freeze manifest the plan requires before any evaluation-window download or shadow snapshot (`docs/research/edge-test-plan.md` v1.1, §6.2). That means downloading the pre-window training and calibration data, running the calibration model calls, computing every M0 threshold, fitting B4-no-news, and writing `data/manifest/M0.json` in the format the shadow recorder's gate checks.

## Rationale

Shadow mode cannot start without M0, and the plan's timeline assumes the first shadow session on Monday 2026-12-07. This is the last step before the primary sample starts.

## Relevant decisions

- D-0001 / D-0025 / plan v1.1 (pre-registered at main 017d96c): implement §3, §3.4, §5.5, §6.1 and §6.2 exactly. Never choose a parameter the plan fixes. If something is ambiguous, stop and report; don't decide it.
- D-0017: use only pre-window data. Training covers 2025-10-01 to 2026-10-15 and calibration covers 2026-10-16 to 2026-11-13. Nothing from 2026-11-17 onward may be touched, and the gate must keep enforcing that.
- D-0004 / D-0021: the panel is `typesafe/jev-1.14`, `cloudflare/clef-flash`, `liquid/d1.2` and `perplexity/pplx-decider-v1.2`. Calls are ordered as in §3.4, and `I_m` is recorded from the first class-2 or class-3 response.
- D-0008 / D-0027 / plan §8.4: the OpenRouter cap is $20 a month. The calibration estimate is about $2.45 (no-news $1.769, news bars $0.531, headlines $0.151). Check `GET /api/v1/key` before each batch, and re-project tokens after the first 1,000 calls per model. Stop if the projection exceeds $4.
- D-0018: news is available on the free plan (entitlement **yes**, verified 2026-12-03). Calibration headline judgments follow §2.1–2.2 and rule C7.
- D-0023: `EXEC_FEED = sip`, with the probe lines recorded in D-0023.
- D-0016: raw data, logs and M0's data-derived contents stay under gitignored `data/`. Commit only code, and a public summary with counts and statuses only (no thresholds, coefficients, prices or P&L) in result.md.
- D-0026: run key-needing work through `scripts/with-keys`. Never print a key.

## Scope

- Download the training and calibration data (bars, quotes and news for the D-0002 symbols) with T-0004's downloader. Resume after any interruption.
- Run the calibration calls for the 24,570 no-news cases, the news-bar calls and the calibration headline pairs, using T-0004's decision client and request bodies. Keep the call order and concurrency within OpenRouter's limits.
- Record endpoint listings and pinned tags, plus `I_m` per model (§3.4). A model whose identity fails is "not tested (identity)".
- Compute thresholds and comparators (§6.1) for the 8 decision strategies and B3, flagging any as degenerate or calibration-failed.
- Fit B4-no-news (§5.5): choose `C` by the block procedure, refit, and set its threshold. Add scikit-learn at a pinned version.
- Write M0 with every §6.2 M0 field: the plan commit, the `EXEC_FEED` outcome and probe lines, the panel, endpoint pins, `I_m`, news entitlement, thresholds and comparators, and the B4-no-news fit (`C`, a coefficient hash and the threshold). The format must pass T-0004's gate (`src/tradebot/gate.py`). Append-only; record the hash.
- Make one entry point, `scripts/calibrate`, that can be re-run and resumes. Add tests on synthetic data for the threshold rules, the B4 block procedure and M0 validity.

## Non-goals

- M1 (B4-news training on 2027-01-01 to 2027-01-04) and M2 (the CAT rate, recorded later).
- Any evaluation-window data, shadow sessions, the simulator run or statistics.

## Acceptance criteria

1. `uv run pytest` and `scripts/ci-local` pass offline, and the GitHub check passes.
2. `data/manifest/M0.json` exists and passes the recorder's gate. Its hash is recorded in result.md; its data-derived contents are not.
3. result.md reports, per model: call counts, valid-score counts, failures by class, served identities, and threshold status (ok, degenerate, or calibration failed). It also gives B4-no-news status and the chosen `C`, plus the total OpenRouter spend. It contains no thresholds, coefficients, prices or P&L.
4. Tests show nothing from 2026-11-17 onward was downloaded or read.
5. Spend stays within the gates above.
6. `scripts/work-check lint` passes.

## Dependencies

T-0004 (PR #12) must be merged first, for the downloader, decision client, request bodies and gate. T-0003 (PR #9) is also needed if B3 scores use its strategy code. Start by building and testing offline, then run with keys once both are merged.

## Founder actions (optional)

None. Estimated spend is about $2.45, with a hard stop at $4.

## Threat model (optional; required for order, risk, key and evaluation work)

- Window data touched before M0.
- Outcomes used for thresholds (§6.1 uses scores only).
- A label leaking into B4 from the calibration or evaluation periods.
- Silent model substitution during calibration.
- Overspend.
- Key leakage.
- Data-derived values committed to the public repository.

## Reviewer definition of done (optional)

The reviewer checks the threshold and B4 code against §5.5 and §6.1 with its own synthetic inputs. It confirms M0 is complete against §6.2 and passes the gate, that no window data was touched (file dates and logs), and that nothing data-derived was committed.

## Budget / stopping condition

About 120 tool calls. Stop and report if spend projects over $4, if any model fails identity, or if calibration fails for more than one decision strategy.

## Changes

none
