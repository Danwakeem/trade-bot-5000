---
task: T-0010
reviewer: reviewer
verdict: pass-with-notes
---

## Criteria

1. **Pass — strict `u < τ`, wait before snapshot, and mutation coverage.** On unmodified production code, `uv run --locked pytest -q tests/test_news_cutoff.py` passed all 7 cases, and `uv run pytest` passed all 1,581 tests. The contract's Changes entry (line 53) agrees with plan v1.2 on `origin/main`: §2.2 (lines 184–197) sets `u < τ`; §4.1 step 1 (lines 361–376) handles receipts and classification before step 6 (lines 407–409), which sets the inclusive send deadline of `κ + 100 ms`.
   - `tests/test_news_cutoff.py:136–175`: `τ − 1 µs` and `τ − 1 ms` produce the expected new feature vector and change the posted request relative to a no-reply control. At `τ`, `κ − 1 µs`, `κ`, and `κ + 1 µs`, the current case retains the control features and the entire control request body; the next case's features and posted news include the positive judgment.
   - `tests/test_news_cutoff.py:178–236`: a real classifier validates the pre-`τ` reply; its wrapped future remains pending through `κ`. The snapshot and posted body must include the judgment, and all five wire sends must fall in `[κ + 40 ms, κ + 100 ms]` on the simulated clock. This checks event ordering and the send deadline for the modeled delay, not real classifier performance.
   - `result.md:24–33` describes all four required mutations. Independent results below. The T-0009 edit is docstrings only and correctly distinguishes classifying a reply before the snapshot from using a post-`τ` receipt as a feature (`tests/test_findings_round2.py:1060–1062,1092–1097`).
2. **Pass — local CI and GitHub checks.** `scripts/ci-local` reported `ci-local: PASS` on base `851440f` and head `0af4103`, including Ruff, 1,581 pytest passes, shell tests, ShellCheck and contract-diff (optional Bash 3.x step N/A). `scripts/agent-gh pr checks 21 --repo Danwakeem/trade-bot-5000` reported both `work-check (ubuntu-latest)` jobs passing (Actions runs `47270347846` and `47270353085`); `pr view` confirmed both completed successfully on head `0af4103f4ee7b620919cfd31bbd1ca6ba1dfc07f`.

## Adversarial checks

I exported `git archive HEAD` to scratch under `$TMPDIR/trade-bot-5000/T-0010/`. For each independent edit below, `uv run --locked pytest -q tests/test_news_cutoff.py` exited 1; the unchanged baseline exited 0.

| Scratch edit | Observed failure |
| --- | --- |
| In `shadow.drive`, keep `("result", "news")` out of `due`, retaining it in `later` until the final drain | 7 failed; early replies missed the current snapshot, and the later replies missed the next snapshot |
| In `shadow.drive`, defer news only through the first snapshot, then let it process normally | 3 failed (both early cases and pending classification); all 4 later-receipt cases still passed |
| In `shadow.drive`, change `block=wait < 0` to `block=False` | 1 failed (pending classification): the wait eventually occurred, but the snapshot still had only the earlier judgment |
| In `news.plan_news_features`, use `u < τ + 500 ms` | 2 failed (`at_tau`, `before_kappa`) |
| In `news.plan_news_features`, use `u <= τ` | 1 failed (`at_tau`) |

Two additional scratch cases (`uv run --locked pytest -o addopts= -q tests/test_reviewer_scratch.py`) passed: a valid reply at `τ + 1 µs` was excluded from the current case and included in the next, and an early invalid reply with a refusal marker produced no judgment and left both cases with only the earlier negative judgment. A request-only mutation in `runner._price_jobs` zeroed the positive count in the serialized body without changing the case features. Both pre-`τ` cases failed specifically at the wire-body assertion (`tests/test_news_cutoff.py:138`), not the in-memory assertion.

## Alignment

- The shortcuts preserve the path that matters. Calling `Dispatcher._publish` skips the news worker and real receipt stamping but still submits classification when configured and inserts the exact stamped outcome into the real inbox (`shadow.py:130–142`, `stream.py:58–71`). The driver and result application remain real (`shadow.py:198–227,240–264`). `runner._cases` is read-only observation of the case that also feeds request construction (`runner.py:366–371,400–404,446–475`), and the test separately inspects the body sent by the real `PersistentCaller` to the fake wire (`decision.py:753–758`, `tests/test_news_cutoff.py:49–51,77–81,92–114`). The future wrapper changes readiness and simulated time, not the classifier's output.
- `git fetch origin`, `git status --short --branch` and `git diff --check origin/main...HEAD` confirmed a clean starting tree at the requested head and no diff-check findings. The three-dot diff and the prospective merge tree (`git merge-tree --write-tree origin/main HEAD`) contain only the two test files and the task contract/result. No production, strategy, risk, decision or plan changes. The tests use synthetic fixtures and fake transport, do not place orders, and provide no new evaluation or spending claims. No trading keys, main-checkout `data/`, or launchd were used.

## Blocking issues

None.

## Suggestions

- The new test module and result summary say “only the connection is fake” (`tests/test_news_cutoff.py:4–5`, `result.md:9`). Say instead that the tests use stamped synthetic outcomes and a stepped inbox, with a wrapped classifier future in the pending case. The detailed limitations already say this (`result.md:47–50`); this is a wording note, not a coverage gap.
