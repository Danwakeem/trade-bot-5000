---
task: T-0007
reviewer: reviewer
verdict: fail
---

## Criteria

1. **Pass — local and GitHub checks.** `bash scripts/shadow-schedule.test.sh`: 19 passed, 0 failed. `shellcheck scripts/shadow-schedule scripts/shadow-schedule.test.sh`: exit 0, no diagnostics. `scripts/ci-local`: PASS, including 1,404 Python tests; optional Bash 3.2 step not enabled. `scripts/agent-gh pr checks 14 --repo Danwakeem/trade-bot-5000`: both `work-check (ubuntu-latest)` jobs passed; `pr view` confirmed both `SUCCESS` for reviewed head `ba70616b3cfa35acbc4a4ddc4f4360931789ea68`. `git status -sb` was clean before review. `git diff --check origin/main...HEAD` was clean; the diff adds only the script, test, contract, and result.
2. **Partial — schedule and plist validity.** With an independent fake and temporary HOME, parsed both jobs in both zones with Python `plistlib` and ran `plutil -lint` (all four `OK` with ordinary paths, including spaces). Both arrays had exactly weekdays 1–5 at minute 25: Chicago 07:25/15:25; New York 08:25/16:25. Compared the local job times to ET with `zoneinfo` on the Friday, Sunday, and Monday around both changeovers in 2026 and 2027; all matched. With the zone override unset, the script detected this Mac's `/etc/localtime` (`America/Chicago`); with injected London, Los Angeles, and UTC it returned 2 without writing files. The parsed working directory was the absolute test checkout, and the plist's standalone PATH resolved `/opt/homebrew/bin/uv`. XML validity fails for some legal paths (below).
3. **Fail — removal.** With a stateful fake, two installs left exactly two loaded jobs; status showed `loaded, last exit 7` for both. Ordinary `remove` cleared both loaded jobs and both plists, status printed `not loaded` twice, and a second remove also succeeded. Injected `bootout` failure left both jobs loaded while `remove` returned success (below).

## Adversarial checks

- **Decoded commands and logs.** Inspected `&amp;&amp;`, `&gt;&gt;`, and literal `$(date +%F)` in XML (`scripts/shadow-schedule:54–65`). Ran the decoded `/bin/bash -c` argument twice per job in a scratch checkout with a fake `shadow-session` that wrote to both streams and exited 7. Both streams appended to the expected `data/shadow/logs/DATE.log` and `DATE-after.log`; the exit code propagated. `git check-ignore data/shadow/logs/fixture.log` confirmed logs are ignored. The plists contained only `PATH` and `HOME` as environment variables and omitted a synthetic credential sentinel set in the installer environment.
- **launchd semantics.** `man launchctl` documents `gui/<uid>` as the GUI login domain and `bootstrap` with a domain and plist, `bootout` with a service target. The fake enforced those forms. Neither plist contained `KeepAlive`, `RunAtLoad`, `StartInterval`, or another automatic trigger besides the calendar. `man launchd.plist` confirms the two omitted options default to false; an exit therefore does not trigger a restart loop. A missed event can fire on wake. No real job was installed, removed, or started.
- **Failure injection.** The independent fake kept both registered labels when `bootout` returned 5 and continued to report them through `print`. `remove` returned `0`, printed `removed`, deleted both plists and left `loaded=2`. Separately, with `Research & Tests` as checkout or `First & Last` as HOME, the fake validated the generated plist with `plistlib` and rejected it as `not well-formed (invalid token)` at the inserted path, before accepting a job.

## Alignment

- The task confines itself to local Mac jobs (D-0009), an agent-operated install (D-0026), and local logs. The separate D-0028 coverage check remains out of scope (`contract.md:35–38`); no third-party alerting was added. Both runner entry points still require M0 (`src/tradebot/shadow.py:520–532,552–561`); real installation is deferred until the contract's T-0006 dependency is met.
- The plist arguments are static `run`/`after-close` calls (`scripts/shadow-schedule:75–80`); no input from news or models becomes shell code. `scripts/shadow-session:49–51` invokes the unchanged runner through `scripts/with-keys`, which requires a paper URL and a paper key (`scripts/with-keys:18–36`). The runner uses data clients and a paper calendar (`src/tradebot/alpaca_data.py:154–190`); `git grep -nEi 'submit_order|cancel_order|replace_order|TradingClient|/v2/orders|close_position' -- src scripts` found no hits. The schedule adds no live endpoint, order path, credential, or tunnel URL.

## Blocking issues

1. **`remove` can report success while the jobs are still scheduled.** `scripts/shadow-schedule:100–106` ignores all `bootout` errors, removes the plists and prints `removed` regardless. The injected failure above directly violates criterion 3. Distinguish already absent from failed removal, and do not claim success if a job remains loaded or its absence cannot be verified.
2. **Legal absolute paths can produce invalid XML.** `scripts/shadow-schedule:60,64` interpolates `$repo` and `$HOME` without XML escaping. Both ampersand cases above failed to install. Escape the dynamic strings or generate the plist with a serializer, and test that parsed paths round-trip.

## Suggestions

- Tighten the stock tests: `scripts/shadow-schedule.test.sh:62` counts unique labels and misses duplicate loads; line 83 accepts even one `not loaded`; lines 66–69 do not verify the New York after-close time. Assert exact state and both decoded schedules, and add the failure cases above.
- Update the README's shadow-session section (`README.md:85–103`) to distinguish the manual runner from the new scheduler, document `install|status|remove` and the log paths, and explain that the absolute working directory means installing from a durable checkout, not the review worktree. Reinstall after moving between supported time zones: the offsets are baked in at install, and `TRADEBOT_TZ` is a test seam (`scripts/shadow-schedule:24–38,75–80`), not a production setting.
