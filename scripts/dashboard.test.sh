#!/usr/bin/env bash
# Offline tests of scripts/dashboard and scripts/dashboard-tunnel with fakes: no launchd,
# no tunnel, no keys, no network.
# The single-quoted fakes expand their arguments when they run, not here.
# shellcheck disable=SC2016
set -u

here=$(cd "$(dirname "$0")" && pwd)
tmp=$(mktemp -d "${TMPDIR:-/tmp}/dashboard-test.XXXXXX") || exit 1
trap 'rm -rf "$tmp"' EXIT
passed=0
failed=0

check() { # check NAME COMMAND...
  local name=$1
  shift
  if "$@"; then
    passed=$((passed + 1))
  else
    failed=$((failed + 1))
    echo "FAIL: $name"
  fi
}
has() { grep -qF -- "$2" "$1"; }
hasnt() { ! grep -qF -- "$2" "$1"; }

fake() { # fake NAME BODY
  printf '#!/usr/bin/env bash\n%s\n' "$2" >"$tmp/$1"
  chmod +x "$tmp/$1"
}

export HOME=$tmp/home
mkdir -p "$HOME"
secret=https://abcd1234abcd1234.example0tunnel.opentunnel.xyz

# --- supervise: backoff, then give up with status 0 ---
fake fail 'echo run >>"'"$tmp"'/runs"; exit 3'
fake nap 'echo "$1" >>"'"$tmp"'/naps"'
DASHBOARD_SERVE=$tmp/fail DASHBOARD_SLEEP=$tmp/nap "$here/dashboard" supervise >"$tmp/out" 2>&1
check "gives up with status 0, which launchd does not restart" test $? -eq 0
check "five attempts" test "$(wc -l <"$tmp/runs")" -eq 5
check "backoff doubles" test "$(tr '\n' ' ' <"$tmp/naps")" = "10 20 40 80 "
check "says it gave up" has "$tmp/out" "giving up"
fake ok 'exit 0'
: >"$tmp/naps"
DASHBOARD_SERVE=$tmp/ok DASHBOARD_SLEEP=$tmp/nap "$here/dashboard" supervise >"$tmp/out" 2>&1
check "a clean stop is not restarted" test $? -eq 0 -a ! -s "$tmp/naps"

# --- the launchd job ---
fake launchctl 'echo "$*" >>"'"$tmp"'/launchctl.log"
case $1 in print) exit 113 ;; bootout) exit 1 ;; esac'
export LAUNCHCTL=$tmp/launchctl
mkdir -p "$tmp/repo/scripts" "$tmp/repo/web/dist"
cp "$here/dashboard" "$tmp/repo/scripts/"
"$tmp/repo/scripts/dashboard" install >"$tmp/out" 2>&1
check "install needs a built frontend" test $? -eq 2
: >"$tmp/repo/web/dist/index.html"
"$tmp/repo/scripts/dashboard" install >"$tmp/out" 2>&1
check "install" test $? -eq 0
plist=$HOME/Library/LaunchAgents/com.tradebot5000.dashboard.plist
check "throttled" has "$plist" "<key>ThrottleInterval</key><integer>60</integer>"
check "restart on failure only" has "$plist" "<key>SuccessfulExit</key><false/>"
check "low priority" has "$plist" "<key>Nice</key><integer>10</integer>"
check "runs the supervisor" has "$plist" "<string>supervise</string>"
check "no password in the plist" hasnt "$plist" PASSWORD
check "not in the recorder's data" hasnt "$plist" "data/"
"$here/dashboard" status >"$tmp/out" 2>&1
check "status" has "$tmp/out" "not loaded"
"$here/dashboard" remove >"$tmp/out" 2>&1
check "remove" test $? -eq 0 -a ! -e "$plist"
check "only our job is touched" hasnt "$tmp/launchctl.log" shadow

# --- the tunnel: the URL is never printed ---
fake curl 'echo "<h1>Study dashboard</h1>"'
fake opentunnel 'echo "$*" >>"'"$tmp"'/tunnel.log"
case "$1 $2" in
  "route add") printf "Added route abcd1234abcd1234 → 127.0.0.1:8787\n'"$secret"'\n" ;;
  "route list") [ -e "'"$tmp"'/removed" ] || echo "abcd1234abcd1234.example0tunnel.opentunnel.xyz  →  127.0.0.1:8787" ;;
  "route remove") : >"'"$tmp"'/removed" ;;
esac'
export CURL=$tmp/curl OPENTUNNEL=$tmp/opentunnel
file=$HOME/.config/trade-bot-5000/dashboard-tunnel
: >"$tmp/all"
for command in status up status down status; do
  "$here/dashboard-tunnel" "$command" >"$tmp/out" 2>&1 || echo "rc $? from $command" >>"$tmp/out"
  cat "$tmp/out" >>"$tmp/all"
  if [ "$command" = up ]; then
    check "URL stored" has "$file" "$secret"
    # shellcheck disable=SC2012 # ls is the portable way to read the mode
    check "owner only" test "$(ls -l "$file" | cut -c1-10)" = -rw-------
  fi
done
check "no failures" hasnt "$tmp/all" "rc "
check "URL never printed" hasnt "$tmp/all" "opentunnel.xyz"
check "status saw the route" has "$tmp/all" "up: the URL is in"
check "file removed" test ! -e "$file"
check "only our route is removed" has "$tmp/tunnel.log" "route remove abcd1234abcd1234"
check "the service is never taken down" test -z "$(grep -E '^(down|delete|up)' "$tmp/tunnel.log")"

fake opentunnel 'echo "error at '"$secret"'" >&2; exit 1'
"$here/dashboard-tunnel" up >"$tmp/out" 2>&1
check "a failed add fails" test $? -eq 1
check "and does not print the URL" hasnt "$tmp/out" "opentunnel.xyz"
fake curl 'echo "something else"'
"$here/dashboard-tunnel" up >"$tmp/out" 2>&1
check "never publishes another service" has "$tmp/out" "not answering"

echo "dashboard.test.sh: $passed passed, $failed failed"
[ "$failed" -eq 0 ]
