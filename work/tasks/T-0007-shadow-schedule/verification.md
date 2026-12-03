---
task: T-0007
reviewer: reviewer
verdict: fail
---

## Criteria

1. **Pass — local and GitHub checks, round 2.** Reviewed `5b91ad8e390c4e26d92a7657c848ef08c63385fd` after `scripts/agent-git fetch origin` and `git merge --ff-only origin/t-0007-shadow-schedule` (`Already up to date`). `git diff --check origin/main...HEAD` clean. `bash scripts/shadow-schedule.test.sh`: 26 passed, 0 failed; `/bin/bash scripts/shadow-schedule.test.sh`: also 26 passed. `shellcheck scripts/shadow-schedule scripts/shadow-schedule.test.sh`: exit 0. `scripts/ci-local`: PASS, including 1,404 Python tests. `scripts/agent-gh pr checks 14 --repo Danwakeem/trade-bot-5000`: both Ubuntu jobs passed (runs `47165166712` and `47165182824`).
2. **Pass — schedule and plist validity, round 2.** An independent fake validated both plists before accepting them. Both arrays had exactly weekdays 1–5 at minute 25: Chicago 07:25/15:25; New York 08:25/16:25. `zoneinfo` checks around both changeovers in 2026 and 2027 matched ET, actual `/etc/localtime` worked without the test override, and injected London returned 2. Plist PATH still resolved `/opt/homebrew/bin/uv`; neither job had `KeepAlive` or `RunAtLoad`. The special-character paths that blocked round 1 now pass, as detailed below.
3. **Partial — removal, round 2.** Two installs left exactly two jobs; status showed `loaded, last exit 7` for both. Ordinary removal left neither service nor plist, status said `not loaded` twice, and repeat removal succeeded. The original stuck-job reproduction now returns 1, keeps each stuck job's plist, and does not say `removed`, provided `print` can query the job. If that query itself fails, `remove` still falsely reports success (below).

## Adversarial checks

- **XML round trip and decoded commands.** Tested checkout `Research & <Tests> &lt; café "quotes"` and HOME `First & <Last> &amp; 日本` together. Both plists passed `plutil -lint`, `plutil -extract WorkingDirectory raw`, `plutil -extract EnvironmentVariables.HOME raw`, and Python `plistlib` exact path checks with Bash 5.3 `patsub_replacement` both on and off and with `/bin/bash` 3.2. `scripts/shadow-schedule:41–48,69–74` now escape the dynamic values. The serialized `&amp;&amp;`, `&gt;&gt;`, and literal `$(date +%F)` remained correct. Executed both decoded commands twice against a scratch fake runner; stdout and stderr appended to `data/shadow/logs/DATE.log` and `DATE-after.log`, exit 7 propagated, and the installer credential sentinel was absent from both plists.
- **launchd semantics.** `man launchctl` documents `gui/<uid>` as the GUI login domain and `bootstrap` with a domain and plist, `bootout` with a service target. The fake enforced those forms. Neither plist contained `KeepAlive`, `RunAtLoad`, `StartInterval`, or another automatic trigger besides the calendar. `man launchd.plist` confirms the two omitted options default to false; an exit therefore does not trigger a restart loop. A missed event can fire on wake. No real job was installed, removed, or started.
- **Remove failure injection.** Independently made `bootout` return 5 for both jobs, then for either job alone. When `print` succeeded on the stuck jobs, each run returned 1 with no success output, retaining exactly the matching loaded jobs and their plists. Then made `bootout` fail for both and `print` return 1 with `permission denied`. `remove` returned 0, stdout was `removed`, stderr was empty, two job records remained and zero plists remained. Pointing `LAUNCHCTL` at a nonexistent executable after a valid fake install produced the same result.

## Alignment

- The task confines itself to local Mac jobs (D-0009), an agent-operated install (D-0026), and local logs. The separate D-0028 coverage check remains out of scope (`contract.md:35–38`); no third-party alerting was added. Both runner entry points still require M0 (`src/tradebot/shadow.py:520–532,552–561`); real installation is deferred until the contract's T-0006 dependency is met.
- The plist arguments are static `run`/`after-close` calls (`scripts/shadow-schedule:84–89`); no input from news or models becomes shell code. `scripts/shadow-session:49–51` invokes the unchanged runner through `scripts/with-keys`, which requires a paper URL and a paper key (`scripts/with-keys:18–36`). The runner uses data clients and a paper calendar (`src/tradebot/alpaca_data.py:154–190`); `git grep -nEi 'submit_order|cancel_order|replace_order|TradingClient|/v2/orders|close_position' -- src scripts` found no hits. The schedule adds no live endpoint, order path, credential, or tunnel URL.

## Blocking issues

1. **Still open: failed lookup is mistaken for confirmed absence.** `scripts/shadow-schedule:109–124` suppresses the `bootout` result and treats every nonzero `print` status as proof that the job is gone. The injected lookup and missing-command failures above reproduce criterion 3's false success. Distinguish verified absence or successful unload from an unknown state; when neither can be established, retain the plist and report failure. The round-1 XML blocker is resolved.

## Suggestions

- Tighten the stock tests: `scripts/shadow-schedule.test.sh:62` counts unique labels and misses duplicate loads; line 83 accepts even one `not loaded`; lines 66–69 do not verify the New York after-close time. Assert exact state and both decoded schedules. The new path test at lines 96–109 extracts `WorkingDirectory`; also extract `EnvironmentVariables.HOME` to check the value, not just whether its XML parses.
- Update the README's shadow-session section (`README.md:85–103`) to distinguish the manual runner from the new scheduler, document `install|status|remove` and the log paths, and explain that the absolute working directory means installing from a durable checkout, not the review worktree. Reinstall after moving between supported time zones: the offsets are baked in at install, and `TRADEBOT_TZ` is a test seam (`scripts/shadow-schedule:24–38,75–80`), not a production setting.
