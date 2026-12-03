---
task: T-0005
reviewer: independent reviewer
verdict: pass-with-notes
---

## Criteria

Round 7, PR #11 at `4c2d72907b9a158a81a88428daad3088fb774a28`: restricted to the [round-6 failure paths](https://github.com/Danwakeem/trade-bot-5000/pull/11#issuecomment-7383975941) and material regressions. `scripts/agent-git fetch origin` succeeded; `git merge --ff-only origin/t-0005-plan-clarifications` → `Already up to date`; `git diff --check origin/main...HEAD` clean. `scripts/work-check lint` → `3 task(s) ok`; `scripts/ci-local` → `PASS`, including Python `214 passed` (optional Bash 3.2 N/A). `scripts/agent-gh pr checks 11 --repo Danwakeem/trade-bot-5000` → both work-check jobs passed; `pr view` confirmed the requested head and `CLEAN`.

1. **Permanent seal failure — pass.** §1.7 (`edge-test-plan.md:136–139`) disallows downloads before sealing and requires a terminal `unsealable` record after failed retries at the next five regular closes. §7.6 (`:774`) now explicitly runs the excluded session's readiness evaluation once that record exists, without waiting for either a successful seal or a download; §6.2 (`:713`) agrees. Fixture 32 (`:489`) covers progressing to subsequent evaluations and a terminal failure on session 60. It contributes no sample day or qualifying trades, but it is still `D60` on the calendar. This branch does not alter existing prerequisite gates for M2 or the preceding evaluation.
2. **Hash mismatch — pass.** §1.7 (`:140–142`) distinguishes readiness exclusion from final-run failure. Fixture 32 (`:490–492`) specifies that readiness exclusion persists; it is not a fresh sample-selection option at the run. Once `S*` fixes the sample, §7.6 (`:784–788`) verifies every sealed completion log in that fixed sample before computation. One failure stops the entire run with `integrity failure`; there are no p-values, no pass verdict, and no substitute or shrunken sample. §10 reports only the integrity failure/no result (`:887`), distinct from a valid negative edge result. C8.5 and §6.2 defer to the same phase-specific outcome (`:548,713`). I read the run preflight's “every” as every log in the fixed sample, as expressly defined in §7.6; the plan still requires a hash check before using any sealed log (§1.7).

## Adversarial checks

- **D60 retry boundary:** A scratch Python state trace gave `pending, ready-to-evaluate=False, download-started=False` at retries 1–4, then `unsealable, ready-to-evaluate=True, download-started=False` at retry 5, with M2 and the preceding evaluation satisfied. Output for terminal resolution: `calendar_session=60, sample_day=False, later_evals_blocked=False`. This distinguishes exclusion-and-advance from the old literal gate that waited indefinitely for a seal.
- **Previously counted day becomes unreadable:** With synthetic pinned bytes for a day that supplied the 20th sample day and trade 300, the pre-`S*` check passed. Replacing those bytes before final preflight gave `outcome=integrity failure, pvalues=None, pass=None, sample_unchanged=True`; removing the pinned file likewise failed verification. The readiness-phase variant instead excluded the day before settling `S*`. Appending a timely entry only to the working log did not alter the pinned file or its hash. These were reference probes of the prose, not integration tests of a recorder.

## Alignment

The two failure outcomes preserve the established day/trade minimums, the pre-registered sample and the regular-session deadline. No founder-set value changed in this diff. I used synthetic fixtures only; no keys, market/model APIs, orders or evaluation data. This verdict is on the plan, not production recorder readiness.

## Blocking issues

None.

## Suggestions

- In §7.6 rule 3, lead with the explicit alternative (“terminal `unsealable`, or successful seal plus a resolved download”) rather than attaching the exception after the normal prerequisite. The added exception and fixture 32 already settle the behavior.
- Remove the duplicated “For each of the 10 symbols” in §1.7. Keep implementation tests for permanent seal failure and for loss or corruption of a pinned sample log after `S*`.
