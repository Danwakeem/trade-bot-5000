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
# A stateful fake with one tunnel and one route table per profile: lines "NAME TARGET" in
# $tmp/routes.PROFILE. As documented, adding an already routed target keeps that route.
# It refuses a call that does not name its profile.
cat >"$tmp/opentunnel" <<'FAKE'
#!/usr/bin/env bash
echo "$*" >>"$STATE/tunnel.log"
args=() profile=''
while [ $# -gt 0 ]; do
  if [ "$1" = --profile ]; then profile=$2; shift 2; else args+=("$1"); shift; fi
done
[ -n "$profile" ] || { echo "no --profile" >&2; exit 9; }
set -- "${args[@]}"
table=$STATE/routes.$profile
touch "$table"
host=$(cat "$STATE/host.$profile" 2>/dev/null || echo "$profile.example0tunnel.opentunnel.xyz")
case "$1 ${2-}" in
  "status ")
    [ -e "$STATE/status_fails" ] && exit 1
    echo "Tunnel ID: $(cat "$STATE/id.$profile" 2>/dev/null || echo "id-$profile")"
    ;;
  "route add")
    if found=$(grep " $3\$" "$table"); then
      echo "Route ${found%% *} → $3 already exists"
      echo "https://${found%% *}.$host"
    else
      echo "abcd1234abcd1234 $3" >>"$table"
      echo "Added route abcd1234abcd1234 → $3"
      echo "https://abcd1234abcd1234.$host"
    fi
    ;;
  "route list")
    case $(cat "$STATE/listing" 2>/dev/null) in
      fail) exit 1 ;;
      hang) exec sleep 20 ;;
      garbage) echo "error: something went wrong" ;;
      silent) ;;
      *)
        [ -s "$table" ] || echo "No routes configured."
        while read -r name target; do echo "$name.$host  →  $target"; done <"$table"
        ;;
    esac
    ;;
  "route remove")
    # claims success and removes nothing; the listing may then go wrong
    [ -e "$STATE/stuck" ] && exit 0
    [ -e "$STATE/then" ] && { cp "$STATE/then" "$STATE/listing"; exit 0; }
    grep -v "^$3 " "$table" >"$table.new" || true
    mv "$table.new" "$table"
    ;;
esac
FAKE
chmod +x "$tmp/opentunnel"
export STATE=$tmp
unset OPENTUNNEL_PROFILE
echo "other0000other00 127.0.0.1:9900" >"$tmp/routes.default"
secret=https://abcd1234abcd1234.default.example0tunnel.opentunnel.xyz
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
check "only our route is removed" has "$tmp/tunnel.log" "route remove abcd1234abcd1234 --profile default"
check "the other route survives" has "$tmp/routes.default" "other0000other00 127.0.0.1:9900"
check "the service is never taken down" test -z "$(grep -E '^(down|delete|up)' "$tmp/tunnel.log")"
check "every call names its profile" test -z "$(grep -v -- '--profile ' "$tmp/tunnel.log")"

tunnel() { "$here/dashboard-tunnel" "$@" >"$tmp/out" 2>&1; }
ours="abcd1234abcd1234 127.0.0.1:8787"
reset() {
  rm -f "$file" "$tmp"/routes.* "$tmp"/id.* "$tmp"/host.* "$tmp/stuck" "$tmp/then" "$tmp/listing" "$tmp/status_fails"
  : >"$tmp/tunnel.log"
}

# --- the active profile changes after 'up' ---
reset
tunnel up
check "records the profile" has "$file" "profile=default"
check "records the tunnel ID" has "$file" "tunnel=id-default"
check "records the hostname" has "$file" "host=abcd1234abcd1234.default.example0tunnel"
OPENTUNNEL_PROFILE=other tunnel status
check "status uses the recorded profile" has "$tmp/out" "up: the URL is in"
OPENTUNNEL_PROFILE=other tunnel down
check "down after a profile switch succeeds" test $? -eq 0
check "and removed our route" hasnt "$tmp/routes.default" "$ours"
check "never asking the active profile" hasnt "$tmp/tunnel.log" "--profile other"

# --- another profile holds a route of the same name and port ---
reset
tunnel up
echo "$ours" >"$tmp/routes.other"
OPENTUNNEL_PROFILE=other tunnel down
check "removes ours" hasnt "$tmp/routes.default" "$ours"
check "leaves the other profile's namesake" has "$tmp/routes.other" "$ours"

# ... and ours is already gone: the namesake is still not touched.
reset
tunnel up
echo "$ours" >"$tmp/routes.other"
: >"$tmp/routes.default"
cp "$file" "$tmp/kept"
for command in status down; do
  OPENTUNNEL_PROFILE=other tunnel "$command"
  check "$command: non-zero when not found" test $? -eq 1
  check "$command: says state kept" has "$tmp/out" "not found, state kept"
  check "$command: keeps the state" cmp -s "$file" "$tmp/kept"
done
check "nothing removed" hasnt "$tmp/tunnel.log" "route remove"
check "namesake survives" has "$tmp/routes.other" "$ours"
tunnel up
check "up does not overwrite a record it cannot find" test $? -eq 1 -a ! -s "$tmp/routes.default"

# --- same name and port, but another hostname or tunnel: not our route ---
for changed in host id; do
  reset
  tunnel up
  echo "changed.example0tunnel.opentunnel.xyz" >"$tmp/$changed.default"
  tunnel down
  check "another $changed: refused" test $? -eq 1
  check "another $changed: route left" has "$tmp/routes.default" "$ours"
  check "another $changed: state kept" test -e "$file"
  check "another $changed: URL not printed" hasnt "$tmp/out" "opentunnel.xyz"
done

# --- the state goes only once the route is confirmed gone ---
reset
tunnel up
: >"$tmp/stuck"
tunnel down
check "unconfirmed removal fails" test $? -eq 1
check "unconfirmed removal keeps the state" test -e "$file"

# --- couldn't check is not "gone": the owned route is still there, the state stays ---
export DASHBOARD_TUNNEL_TIMEOUT=2
for broken in fail hang garbage silent; do
  reset
  tunnel up
  cp "$file" "$tmp/kept"
  echo "$broken" >"$tmp/then"
  tunnel down
  check "$broken after removal: non-zero" test $? -eq 1
  check "$broken after removal: says unknown" has "$tmp/out" "unknown whether the route is gone"
  check "$broken after removal: state kept" cmp -s "$file" "$tmp/kept"
  check "$broken after removal: route still there" has "$tmp/routes.default" "$ours"
  # ... and the same listing before anything is done
  : >"$tmp/tunnel.log"
  for command in status down up; do
    tunnel "$command"
    check "$broken: $command is non-zero" test $? -eq 1
    check "$broken: $command says unknown" has "$tmp/out" "unknown"
    check "$broken: $command keeps the state" cmp -s "$file" "$tmp/kept"
  done
  check "$broken: nothing removed or added" test -z "$(grep -E 'route (add|remove)' "$tmp/tunnel.log")"
  rm -f "$file"
  tunnel up
  check "$broken: up without a record adds nothing" test $? -eq 1 -a ! -e "$file"
  check "$broken: and never calls add" hasnt "$tmp/tunnel.log" "route add"
done
reset
tunnel up
: >"$tmp/status_fails"
tunnel down
check "a failed status is unknown" has "$tmp/out" "unknown, state kept"
check "and removes nothing" has "$tmp/routes.default" "$ours"
check "no CLI output is left behind" test -z "$(find "$HOME/.config/trade-bot-5000" -name '.cli.*')"
unset DASHBOARD_TUNNEL_TIMEOUT

# --- ownership: a route that already points at the port is not ours ---
reset
echo "mine0000before00 127.0.0.1:8787" >"$tmp/routes.default"
tunnel up
check "up refuses to adopt a pre-existing route" test $? -eq 1
check "and says why" has "$tmp/out" "did not create"
check "records nothing" test ! -e "$file"
check "never calls add on it" hasnt "$tmp/tunnel.log" "route add"
tunnel down
check "down leaves it" has "$tmp/routes.default" "mine0000before00 127.0.0.1:8787"
check "and calls no remove" hasnt "$tmp/tunnel.log" "route remove"
reset

fake opentunnel 'echo "error at '"$secret"'" >&2; exit 1'
"$here/dashboard-tunnel" up >"$tmp/out" 2>&1
check "a failed add fails" test $? -eq 1
check "and does not print the URL" hasnt "$tmp/out" "opentunnel.xyz"
fake curl 'echo "something else"'
"$here/dashboard-tunnel" up >"$tmp/out" 2>&1
check "never publishes another service" has "$tmp/out" "not answering"

echo "dashboard.test.sh: $passed passed, $failed failed"
[ "$failed" -eq 0 ]
