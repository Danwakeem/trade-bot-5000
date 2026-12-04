---
task: T-0010
author: worker
---

## Summary
Tests only; no production code changed and no production bug found.

- `tests/test_news_cutoff.py` (new, 7 cases): production `SessionRunner`, `Dispatcher`, `PersistentCaller` and `drive` on simulated time. The harness simulates more than the connection: the clock, a stepped inbox that advances it, synthetic reply outcomes with set receipt stamps entered through `Dispatcher._publish` (not the news worker), and, in the pending case, a wrapper around the classifier's future that fakes classification timing (the classification itself is real). It therefore does not test the news worker, real receipt stamping, the network or how long classification takes. Every snapshot has a with-news request (from an earlier negative judgment), so a leaked or missing reply changes a body that was actually posted.
- `tests/test_findings_round2.py`: docstrings only. T-0009's reply arrives after τ and cannot feed that bar's features.

The original contract used κ as the cutoff, contradicting plan §2.2. This was reported before any code was written, and the executive corrected the contract (see its Changes).

## Acceptance criteria

**1. New tests pass on main's code, mutations make them fail.** Production sources on this branch equal main's. 7 passed, in 10 repeated runs.

| Scope item | Test |
| --- | --- |
| u = τ − 1 µs and τ − 1 ms change features and posted body | `test_a_reply_before_tau_changes_that_bars_features_and_request` |
| u = τ, κ − 1 µs, κ, κ + 1 µs leave them equal to a no-reply control; next bar includes the reply | `test_a_reply_from_tau_on_waits_for_the_next_bar` |
| Valid, expensive reply received τ − 1 ms, unfinished when κ is due: included; all 5 sends within κ + 40…100 ms simulated | `test_a_reply_still_being_classified_at_kappa_is_waited_for` |

Mutations, each applied alone to a scratch copy:

| Mutation | New tests that fail | Rest of the suite |
| --- | --- | --- |
| Defer headline replies until after `drive`'s actions: `due` excludes `("result", "news")` | all 7 | 1 failure: `test_one_session_end_to_end_with_real_threads` (1573 passed) |
| Snapshot without waiting for classification: `process(runner, due, block=False)` in `drive` | `..._still_being_classified_at_kappa_is_waited_for` | passes |
| Cutoff u < κ: `usable_at < tau + 500 ms` | `from_tau_on[at_tau]`, `[before_kappa]` | fails `test_a_judgment_is_usable_only_strictly_before_tau` |
| Cutoff u ≤ τ: `usable_at <= tau` | `from_tau_on[at_tau]` | fails the same test |

The first row shows that the contract's "passed every existing test" holds for the two tests T-0009's reviewer ran, but not for the whole suite as it stands: the real-threads end-to-end test also catches this version of the mutation. The second mutation is caught only by the new test.

**2. `scripts/ci-local` and GitHub checks.** See the PR: `ci-local` output for the committed head is in a comment, and the checks run on the PR.

## How to verify
```
uv run --locked pytest tests/test_news_cutoff.py -v
scripts/ci-local
```
For a mutation, make the edit in the table in `src/tradebot/shadow.py` or `news.py` of a scratch copy and run the first command there.

## Founder actions
none

## Limitations and follow-ups
- Classification still running at κ is modelled by a wrapper: the real classifier process does the work, but its future reports unfinished until waited for, and waiting moves simulated time to κ + 40 ms. The test does not show how long real classification takes; if it ran past κ + 100 ms, calls would be `unsent_late`.
- Replies are published through `Dispatcher._publish`, not produced by the news worker thread, so that receipt stamps are exact.
- The tests read `runner._cases` to see the news features of each snapshot, since the snapshot record does not store them.

## Proposals
none
