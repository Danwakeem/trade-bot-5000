---
task: T-0012
author: worker
---

## Summary

`scripts/evaluate-sessions` replays every shadow session that after-close has recorded through the T-0003 simulator and writes two things:

1. **Counts** (stdout and `data/shadow/readiness.json`): qualifying trades per decision strategy, sample-day status, progress toward 300 and 20. Labelled "provisional counts, not readiness" until M2 exists; official readiness is refused before then.
2. **The founder's provisional page** (D-0031): one 0600 file at `~/.config/trade-bot-5000/provisional.json`, served by a new authenticated dashboard route and tab.

It was developed and tested on synthetic data only. **It has not been run on the real `data/` directory**, and no real session, log, manifest or provisional value was read. This file contains no value computed from real data.

Files:

- new: `src/tradebot/evaluate.py`, `sealed.py` (loader), `provisional.py` (exact schema), `scripts/evaluate-sessions`, `web/src/provisional.tsx`, `tests/test_evaluate.py`, `tests/study_helpers.py`;
- changed: `simulator.py`, `strategies.py` (B1, frozen scores), `b4.py` (load the frozen fit), `gate.py`, `store.py`, `dashboard/{allow,server,summary,__main__}.py`, `web/src/{App,pages,api}`, `README.md`, and tests.

Changes to existing behaviour that need review:

- **Per-model news bars.** Shadow news features come from each model's own judgments, but `simulator.Case.news_bar` was one flag for all models. Added `Case.news_models`; `None` keeps the old meaning.
- **Streamed ticks.** A day of SIP quotes is too large to hold, so `Simulator(stream=...)` takes ticks in time order. A test shows identical positions to held ticks. Step 7 also returns early when a timestamp has no case.
- `run_b2` gained an `accept` callback; `M0` carries its validated body.
- **Writer invariants extended.** The provisional file is the first write outside `data/`. It goes through `store.write_private(permit, content)`, which takes no path: `Permit.require_private_file` names the one fixed file (M0 required; refused if anything below home is a symlink, or inside a git work tree or `data/`). `tests/test_findings_round2.py` now lists that writer and pins its only caller.

## Review round 1: the five blockers

1. **File location.** The writer takes no path. It publishes only `~/.config/trade-bot-5000/provisional.json`, refuses a symlink at `.config`, the folder or the file, refuses a `.git` (directory or file) in any ancestor, and renames atomically inside a directory opened with `O_NOFOLLOW`, mode 0600. The dashboard's `--provisional` option is removed.
2. **S\* is fixed.** The first official evaluation that finds S\* creates `data/shadow/readiness-selection.json` once (`store.write_once`): M0 hash, CAT rate, counts, and each sample day's seal hash. Later runs report it and never recount or re-select. One that is unreadable, altered, or from another M0 or rate is refused, not replaced. `check_selected_seals` is the final run's integrity check over that sample. Before S\*, a mismatch excludes the session. Both sides are tested. Every exclusion decided before S\* (mismatch, unsealable, coverage or support; also before M2) is written once to a numbered hash chain, `data/shadow/readiness-exclusion-NNNN.json` (session, reason, seal hash seen), and holds even if the seal is restored byte for byte.
3. **Page and JSON.** The "Noise" column is gone; the noise note is fixed text. `tradebot.strictjson` refuses duplicate keys for the provisional file, the dashboard's coverage, model-status and readiness files (M0 already did), and M2, the B4 fit and the selection. The per-call `usage` cost is not parsed as JSON by the dashboard (SQL pattern match on our own recorder's column).
4. **Ties.** Replies are ordered by (run, recorded `seq`), as live processing orders them. Across runs the run ID, which starts with its start time, comes first. Tested over six insertion orders with the mismatch dispatched first or last, with send times opposing `seq`.
5. **`assert`.** M2 and the coverage record use explicit checks. A test runs the M2 check under `-O` and `-OO`, and another fails on any `assert` in `src/`.

## Review round 2: one record of state

This replaces round 1's selection file and the exclusion files described above (items 2 and the exclusion record).

- **One ledger** (`ledger.py`): `data/shadow/readiness-ledger.jsonl`, each entry hashing the previous one, extended atomically through `store.extend_file`. Created only by `--init`. Holds genesis (M0), M2's rate, each session's state, and the trigger, after which nothing may be appended. Every status comes from it. `readiness.json` carries its own hash and the ledger's length and head; it only detects a shortened ledger.
- **Refusal:** ledger or checkpoint missing, altered, duplicate-keyed, broken chain or shorter than published; M0 or M2 missing or different; a coverage record, a once-sealed log, the shadow log or a sample day's quotes missing.
- **Mismatch:** a coverage record or seal that is present but wrong distrusts the session for good. It stays unresolved until at least the 5th later close and until after-close is done with it (retries used up or one succeeded; an unreadable record: the closes alone). After S\* nothing is appended; `check_selected_seals` raises `IntegrityFailure`.
- **One reader** (`strictjson.loads`): duplicate keys, malformed text and wrong shape raise `IntegrityError` only. Used for M0, M2, the B4 fit, coverage records, seals, the ledger, the checkpoint, the provisional file, the dashboard's files, and the JSON columns of the shadow log. Not routed: API response bodies, calibration, and the recorder's own `model_status.json` read, which neither the evaluator nor the dashboard performs.
- Tests delete, alter, duplicate-key and garble each persisted file before and after a trigger, and run the real after-close retries.

## Review round 3: frozen inputs and final evaluations

This supersedes round 2's description where they differ.

- **Frozen inputs.** `sealed.evidence` reads a session's coverage record and seal once each; the entries, the named hash and the hashes of the bytes all come from those reads. The ledger, B4 fit and coverage listing are read once per run. Each evaluation entry stores every covered session's input hashes; `check_selected_seals` compares the seal bytes with the hash stored there.
- **Final evaluations.** Each §7.6 evaluation is one ledger entry, appended in session order and never recomputed. S\* is the entry marked `triggers`. A resolved session found wrong later stays resolved and is excluded from later evaluations only. An unresolved one keeps the five-close wait.
- **Complete inputs.** A record that is resolved or a sample day without naming a seal is rejected. A named seal, a genesis-listed file, a file the ledger holds, the shadow log or a sample day's quotes missing refuses the run, the first run included. (The seal-hash condition on S\* described here earlier is replaced by round 4.)
- **`--init`** refuses if any ledger, checkpoint, selection or exclusion file exists, and lists the sessions already recorded in the genesis entry.

Judgement calls for review:

- The shadow log and quote files are checked for presence and read from one copy, but their hashes are not stored: after-close seals only the completion log.
- The after-close job still stops on a damaged older coverage record (review suggestion, not changed).

## Review round 4: one status function

This supersedes rounds 2 and 3 where they differ. `status.session_status(Inputs)` is the only place a session's status is decided. S\* selection reads nothing else: `pending` and `refuse` block it; `excluded` and `unsealable` need no seal hash.

**Inputs**, all recomputed in `evaluate.inputs_of`: what the ledger holds; the record's form (absent, unreadable, sealing-time, finished); the seal file against the named and relied-on hash; downloads (all units; only quote files count as evidence, since the next morning's warm-up fetches bars); execution coverage (`afterclose.execution_coverage`); support (`afterclose.case_status` on the sealed entries, at least half the eligible cases); the calendar window. No stored `sample_day`, `execution_ok`, `support_ok`, `seal_ok`, `download_complete`, `resolved` or `unsealable` is believed: `status.contradicts` compares each with the recomputation. The record's `unsealable` and retry list are the only job history taken from it, and both are also bounded by the calendar.

**Decision table** (first row that holds):

| # | Condition | Outcome | Plan |
| --- | --- | --- | --- |
| 1 | no coverage, but the ledger or genesis knows it | refuse (coverage missing) | §1.7 sealed log |
| 2 | no coverage, but something of the session exists | refuse (coverage missing) | §1.7, §7.6 rule 3 |
| 3 | no coverage, nothing, still inside the retry window | pending | §7.6 rule 3 |
| 4 | no coverage, nothing, window over | refuse (coverage missing) | §7.6 rule 3 |
| 5 | terminal unsealable, retries over: any seal hash left in the record is ignored | excluded; unsealable | §1.7 permanent seal failure; §7.6 |
| 6 | a seal that is named or relied on has no file | refuse (seal missing) | §1.7 hash check |
| 7 | already excluded: for good | excluded | §1.7 excluded from then on |
| 8 | already unsealable: terminal | unsealable | §1.7 permanent seal failure |
| 9 | record unreadable or not a written form | refuse (coverage record unreadable) | §1.7; C8.5 |
| 10 | completed sample day, seal now wrong: excluded, still resolved | excluded (sealed log does not match its hash) | §1.7 hash check |
| 11 | completed sample day whose execution data is gone | refuse (execution data of a sample day is missing) | §1.7 execution coverage |
| 12 | mismatch, retries over: excluded | excluded (sealed log does not match its hash) | §1.7 hash check; §7.6 rule 3 |
| 13 | mismatch, retries still due | pending (sealed log does not match its hash) | §7.6 rule 3 |
| 14 | finished record disagrees with the files | refuse (stored flags contradict the files) | §1.7 sample day |
| 15 | completed sample day, all as before | sample_day | §1.7 sample day |
| 16 | completed sample day that no longer computes as one | refuse (stored flags contradict the files) | §1.7 sample day |
| 17 | after-close sealed and has not finished | pending | §1.7 sealed before download |
| 18 | claims unsealable too early | refuse (stored flags contradict the files) | §1.7 permanent seal failure |
| 19 | claims unsealable before the fifth later close | pending | §7.6 rule 3 |
| 20 | no verified seal yet: being retried | pending | §1.7 a seal that fails is retried |
| 21 | no verified seal, retries used, no terminal record | refuse (stored flags contradict the files) | §1.7 permanent seal failure |
| 22 | sealed, downloaded, covered and supported | sample_day | §1.7 sample day |
| 23 | sealed and downloaded, below a threshold | excluded (execution coverage); excluded (support below half) | §1.7 execution coverage, sample day |
| 24 | download incomplete after every retry | excluded (download incomplete) | §7.6 rule 3 |
| 25 | download incomplete, retries still due | pending | §7.6 rule 3 |

Tests enumerate all 53,760 input combinations against a second, independently written version of the table, and every present/absent/true/false combination of the stored flags.

After S\* the ledger's statuses are final; only a missing coverage, seal or sample-day data stops a run.

Round 5 rules (replacing the round-4 notes on behaviour):

- **Unsealable wins.** A terminal unsealable record (never completed, 5 retries, 5 later closes) is unsealable whatever seal hash it still names. A completed sample day is not reopened this way.
- **Prefix only.** Sessions are read and judged one at a time in order; evaluation N simulates sessions up to N. Nothing about a later session can affect it or S\* at N. After S\*, a missing file inside S\*'s prefix still stops a run; later sessions are ignored. A refusal before S\* ends the run with no counts and no page; evaluations already completed stay in the ledger.
- **Evidence** of a session: its coverage, seal, execution-quote files with or without sidecars, recorded stream files, or any shadow-log row. With any of them and no coverage, the run refuses. Bars are not counted (later sessions' warm-up downloads them). So a run between a close and the end of after-close refuses.
- **Catch-up** (`scripts/shadow-session after-close --date D`) is needed for an expected shadow day with no trace at all once five later sessions have closed; before that it is pending.
- A run that meets an after-close write refuses and commits nothing about that session.
- Sessions after the last one with any trace are not examined. Quote files alone do not start the study (history downloads create them).

## Review round 6: one list of what the writers write

`sealed.SESSION_FILES` is the single list of per-session files: recorded live stream parts, coverage, seals (all including partial files), and execution quotes with or without sidecars. Log rows of every `shadowlog.TABLES` table are the other evidence. `sealed.OTHER_FILES` lists what is written and proves no session (market bars, the log file itself, model status, markers). Files only a live session produces, and any log row, start the study; quote files alone do not (history downloads create them). `tests/test_evidence.py` runs the real shadow runner and after-close job on a synthetic session and fails on any file in neither list, or any listed pattern no writer exercised. A recorder-only first day now refuses before the first evaluation.

## Acceptance criteria

1. **Fixtures end to end.** Synthetic shadow-log rows, the real after-close seal and coverage code, then the evaluator reproduce Appendix A3+A4 (39 @ 50.02, stop 49.94, day −$3.17) and A6 / fixture 27 (imputed close, −$1.25, excluded by coverage). A round-trip uses rows written by the real `SessionRunner`. B1 reproduces the §5.2 example ($0.13). The frozen B4 fit scores bit-for-bit like the fit.
2. **Hash mismatch and unsealable.** Before the run a mismatch excludes the session; `session_status(final=True)` raises `IntegrityFailure`; unsealable is excluded in both; entries written after the seal are ignored. Excluded sessions are still simulated (every case an outage), so freezes carry on. Official evaluations stop at the first unresolved shadow session.
3. **Provisional containment.** `provisional.check` refuses the whole document for any extra, missing or mistyped field at encode and at read, including duplicate keys; the server then serves `null`. Tests check that no value reaches stdout, stderr, logs, any JSON or text file under the data directory, the summary or SSE payloads, or the repository. The file is 0600 and refused inside a checkout. A failure prints the exception type only. Counts are computed and written before the page and take nothing from it.
4. **Refused before M2.** `official_readiness` raises `GateError`; the output is labelled provisional. A present but wrong M2 is an error.
5. **CI.** Local output below; GitHub checks are on the PR.
6. This file holds synthetic and plan values only.

## How to verify

```bash
cd .worktrees/T-0012
scripts/ci-local
uv run --locked pytest tests/test_evaluate.py tests/test_dashboard_server.py tests/test_dashboard_data.py
```

Do not run `scripts/evaluate-sessions` on real data as part of verification, and do not open the real provisional file or route.

Synthetic volume benchmark (scratch script, not committed): 10 symbols with 500,000 invented quotes each per session. Simulating two sessions took 20 s, the provisional page 6 s, peak memory 1.3 GB.

## Test output

`uv run --locked pytest`: all passing. Web: `Tests 8 passed (8)`. The full `scripts/ci-local` result is in a PR comment.

## Founder actions

none

Executive actions after merge, outside session hours:

1. Update the main checkout, run `scripts/dashboard build`, restart the dashboard (`scripts/dashboard install`).
2. Run `scripts/evaluate-sessions --init` **once** (it lists the sessions already recorded, such as 2026-12-04).
3. Run `scripts/evaluate-sessions` after each after-close. It prints counts only. **Do not open, print or copy `~/.config/trade-bot-5000/provisional.json`**, and do not load the Provisional tab or `/api/provisional`.

## Limitations and follow-ups

- Unverified on the real log, M0 and B4 files. If the first real run fails it prints only the exception type, on purpose. Debug it without printing values (a traceback or a `repr` of a case, position or tick would contaminate the test).
- The §7 statistics and the final run are not built. B1 is implemented and wired (`evaluate.b1`) but nothing outputs it.
- The ledger and its checkpoint are local files. Someone who rewrites both consistently, or deletes both and runs `--init`, could restart readiness; recovering from a deliberate deletion is a founder decision.
- The §6.2 page's fees are not rounded up by day (the page says so).
- Every run recomputes from scratch. Run time grows with sessions; on guessed real quote volumes, 20 sessions could take tens of minutes. It runs niced and should not overlap a session. B2 grows faster than linearly with trades.
- Execution quotes are the feed M0 records (SIP). IEX execution quotes are used only if M0 says `iex`.
- If the bot stopped before writing a case's decision rows, whether it was a news bar is unknown; the news strategy then trades only on a recorded with-news answer.
- **Writer inventory (follow-up).** `tests/test_evidence.py` guards only the writes its synthetic run exercises; it is not proof that every writer branch is listed. Treat `sealed.SESSION_FILES` and `OTHER_FILES` as part of the writer contract: whoever adds a writer or an output path adds it there (or a fixture that exercises it), and the reviewer checks this.

## Proposals

Questions where the plan is silent or ambiguous. None changes a plan rule.

1. **B1 on the provisional page (open; step stopped).** §6.2 lists "each baseline" with per-trade figures, but B1 is a daily benchmark with no trades (§5.2). I did not invent a per-trade figure: B1 is not on the page, and the page says so. If wanted, the founder or a plan version has to define it.
2. **M2 file format.** The plan fixes M2's content, not its file. The evaluator reads `data/manifest/M2.json` as `{"manifest": "M2", "sha256": manifest_hash(body), "body": {"m0_sha256": ..., "cat_per_share": "<decimal text>"}}`. The task that records M2 should write this (or change the reader), through the manifest writer.
3. **B1's `e_0`, `e_1`.** §5.2 says "`t` of" the quote, so a fresh quote already in force at `σ_30` gives an `e_0` slightly before `σ_30`. I followed the words. The final-run task should confirm before any result.
4. **Provisional-page-only rules** (never used by the test):
   - CAT counts as 0 until M2.
   - Model cost: the recorded cost of every call a strategy depends on over its sample days (news: with-news calls, no-news calls where there was no with-news call, and headline calls), split equally over its trades. Baselines: 0.
   - Gross is mid to mid (fill quote to exit-reference quote), so gross − spread − fees − model = net. The imputation gap is not a separate column.
   - Fees are unrounded per trade, not rounded daily.
   - B2: Z's trade count, means over all trades of all accepted replicates.
   - B3 and B4 have one row per model's copy; nothing is aggregated across copies.
   - Only sample days count, as for qualifying trades.
5. **Alpaca calendar.** Session numbering uses Alpaca's paper calendar (§0), so the command needs `scripts/with-keys`.
