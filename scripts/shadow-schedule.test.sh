#!/usr/bin/env bash
# Offline tests for shadow-schedule: fake launchctl, temporary HOME, no real jobs.
# ok and bad always return 0, so `test && ok || bad` cannot run both.
# shellcheck disable=SC2015
set -u

SCRIPT=$(cd "$(dirname "$0")" && pwd)/shadow-schedule
SCRATCH=${TMPDIR:-/tmp}/trade-bot-5000/shadow-schedule-test
mkdir -p "$SCRATCH" || exit 1
TMP=$(mktemp -d "$SCRATCH/t.XXXXXX") || exit 1
trap 'chmod -R u+rwx "$TMP"; rm -rf "$TMP"' EXIT

passed=0
failed=0
ok() { passed=$((passed + 1)); }
bad() {
  failed=$((failed + 1))
  echo "FAIL: $*"
}
has() { case $1 in *"$2"*) return 0 ;; *) return 1 ;; esac }

# Fake launchctl: records calls; `print` succeeds only for loaded labels.
mkdir -p "$TMP/bin"
cat >"$TMP/bin/launchctl" <<'EOF'
#!/usr/bin/env bash
echo "$*" >>"$FAKE_LOG"
case $1 in
  bootstrap) basename "$3" .plist >>"$FAKE_LOADED" ;;
  bootout)
    [ -n "${FAKE_STUCK:-}" ] && exit 5
    l=${2##*/}
    grep -qx "$l" "$FAKE_LOADED" 2>/dev/null || exit 3
    grep -vx "$l" "$FAKE_LOADED" >"$FAKE_LOADED.n" 2>/dev/null; mv "$FAKE_LOADED.n" "$FAKE_LOADED" ;;
  print)
    [ -n "${FAKE_PRINT_FAILS:-}" ] && exit 1
    l=${2##*/}; grep -qx "$l" "$FAKE_LOADED" 2>/dev/null || exit 113; echo "	last exit code = 0" ;;
esac
EOF
chmod +x "$TMP/bin/launchctl"

run() { # run ZONE ARGS...
  local zone=$1
  shift
  out=$(HOME="$TMP/home" LAUNCHCTL="$TMP/bin/launchctl" TRADEBOT_TZ="$zone" \
    FAKE_LOG="$TMP/calls" FAKE_LOADED="$TMP/loaded" "$SCRIPT" "$@" 2>&1)
  code=$?
}
: >"$TMP/loaded"
A=$TMP/home/Library/LaunchAgents

# Chicago: 07:25 and 15:25 local.
run America/Chicago install
[ "$code" -eq 0 ] && ok || bad "install exit $code: $out"
s=$(cat "$A/com.tradebot5000.shadow-session.plist" 2>/dev/null)
a=$(cat "$A/com.tradebot5000.after-close.plist" 2>/dev/null)
has "$s" "<key>Hour</key><integer>7</integer><key>Minute</key><integer>25</integer>" && ok || bad "Chicago session time"
has "$a" "<key>Hour</key><integer>15</integer><key>Minute</key><integer>25</integer>" && ok || bad "Chicago after-close time"
[ "$(grep -c '<key>Weekday</key>' <<<"$s")" -eq 5 ] && ok || bad "five weekdays"
has "$s" "<key>ProcessType</key><string>Interactive</string>" && ok || bad "session job not Interactive"
has "$a" "<key>ProcessType</key><string>Standard</string>" && ok || bad "after-close job type"
has "$s$a" "KeepAlive" && bad "KeepAlive present" || ok
has "$s$a" "RunAtLoad" && bad "RunAtLoad present" || ok
has "$a" "shadow-session after-close" && ok || bad "after-close subcommand"
has "$s" "<string>$(cd "$(dirname "$SCRIPT")/.." && pwd)</string>" && ok || bad "absolute working directory"
if command -v plutil >/dev/null; then plutil -lint "$A"/*.plist >/dev/null && ok || bad "plist lint"; fi

# Idempotent install, then status shows both loaded.
run America/Chicago install
[ "$code" -eq 0 ] && ok || bad "second install exit $code"
[ "$(sort -u "$TMP/loaded" | wc -l | tr -d ' ')" -eq 2 ] && ok || bad "loaded twice"
run America/Chicago status
has "$out" "com.tradebot5000.shadow-session: loaded" && has "$out" "com.tradebot5000.after-close: loaded" && ok || bad "status: $out"

# New York: 08:25 and 16:25 local.
run America/New_York install
s=$(cat "$A/com.tradebot5000.shadow-session.plist")
has "$s" "<integer>8</integer><key>Minute</key><integer>25</integer>" && ok || bad "New York session time"

# Unsupported zone refuses and writes nothing new.
rm -f "$A"/*.plist
run Europe/London install
[ "$code" -eq 2 ] && ok || bad "unsupported zone exit $code"
[ -z "$(ls -A "$A")" ] && ok || bad "unsupported zone wrote files"

# Remove leaves nothing.
run America/Chicago install
run America/Chicago remove
[ "$code" -eq 0 ] && ok || bad "remove exit $code"
[ -z "$(ls -A "$A")" ] && ok || bad "plists left after remove"
run America/Chicago status
has "$out" "not loaded" && ok || bad "status after remove: $out"

# A job that will not unload: remove fails and keeps its plist.
run America/Chicago install
out=$(HOME="$TMP/home" LAUNCHCTL="$TMP/bin/launchctl" TRADEBOT_TZ=America/Chicago \
  FAKE_LOG="$TMP/calls" FAKE_LOADED="$TMP/loaded" FAKE_STUCK=1 "$SCRIPT" remove 2>&1)
code=$?
[ "$code" -eq 1 ] && ok || bad "stuck remove exit $code"
[ -f "$A/com.tradebot5000.shadow-session.plist" ] && ok || bad "stuck remove deleted the plist"
has "$out" "could not confirm" && ok || bad "stuck remove message: $out"
has "$out" "removed" && bad "stuck remove claimed success" || ok
# Unload fails and the lookup fails too (not "not found"): keep plists, fail.
out=$(HOME="$TMP/home" LAUNCHCTL="$TMP/bin/launchctl" TRADEBOT_TZ=America/Chicago \
  FAKE_LOG="$TMP/calls" FAKE_LOADED="$TMP/loaded" FAKE_STUCK=1 FAKE_PRINT_FAILS=1 "$SCRIPT" remove 2>&1)
code=$?
[ "$code" -eq 1 ] && ok || bad "stuck+lookup-fail remove exit $code"
[ -f "$A/com.tradebot5000.after-close.plist" ] && ok || bad "stuck+lookup-fail remove deleted the plist"
run America/Chicago remove
[ "$code" -eq 0 ] && ok || bad "normal remove after stuck exit $code"

# Remove when nothing is loaded (bootout fails, print says not found): succeeds.
run America/Chicago remove
[ "$code" -eq 0 ] && ok || bad "remove when not loaded exit $code: $out"

# Ampersands and angle brackets in HOME and in the checkout path stay valid XML.
odd="$TMP/a&b<c>"
mkdir -p "$odd/scripts"
cp "$SCRIPT" "$odd/scripts/shadow-schedule"
out=$(HOME="$odd/home" LAUNCHCTL="$TMP/bin/launchctl" TRADEBOT_TZ=America/Chicago \
  FAKE_LOG="$TMP/calls" FAKE_LOADED="$TMP/loaded" "$odd/scripts/shadow-schedule" install 2>&1)
code=$?
[ "$code" -eq 0 ] && ok || bad "odd-path install exit $code: $out"
if command -v plutil >/dev/null; then
  plutil -lint "$odd/home/Library/LaunchAgents"/*.plist >/dev/null && ok || bad "odd-path plist lint"
  wd=$(plutil -extract WorkingDirectory raw "$odd/home/Library/LaunchAgents/com.tradebot5000.shadow-session.plist")
  [ "$wd" = "$(cd "$odd" && pwd)" ] && ok || bad "odd-path WorkingDirectory: $wd"
fi

run America/Chicago bogus
[ "$code" -eq 2 ] && ok || bad "unknown command exit $code"

echo "shadow-schedule tests (bash $BASH_VERSION): $passed checks passed, $failed failed"
[ "$failed" -eq 0 ]
