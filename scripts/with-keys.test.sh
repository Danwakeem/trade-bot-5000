#!/usr/bin/env bash
# Behavioral tests for with-keys. Uses invented keys in a temporary file; no network.
set -u

SCRIPT=$(cd "$(dirname "$0")" && pwd)/with-keys
SCRATCH=${TMPDIR:-/tmp}/trade-bot-5000/with-keys-test
mkdir -p "$SCRATCH" || exit 1
TMP=$(mktemp -d "$SCRATCH/t.XXXXXX") || exit 1
trap 'chmod -R u+rwx "$TMP"; rm -rf "$TMP"' EXIT

passed=0
failed=0
check() { # check NAME WANT-EXIT WANT-SUBSTRING -- COMMAND...
  local name=$1 want=$2 sub=$3 out code
  shift 4
  out=$("$@" 2>&1)
  code=$?
  if [ "$code" -eq "$want" ] && case $out in *"$sub"*) true ;; *) false ;; esac; then
    passed=$((passed + 1))
  else
    failed=$((failed + 1))
    echo "FAIL: $name (exit $code, want $want; output: $out)"
  fi
}

good=$TMP/good.env
printf 'APCA_API_KEY_ID=PKINVENTEDKEY000000\nAPCA_API_SECRET_KEY=invented-secret\nAPCA_API_BASE_URL=https://paper-api.alpaca.markets\nOPENROUTER_API_KEY=sk-or-invented\n' >"$good"
chmod 600 "$good"

# shellcheck disable=SC2016 # expanded by the child shell, on purpose
check "passes keys to the command" 0 "PKINVENTEDKEY000000" -- \
  env TRADE_BOT_ENV="$good" "$SCRIPT" sh -c 'echo "$APCA_API_KEY_ID"'
check "propagates the command's exit code" 7 "" -- \
  env TRADE_BOT_ENV="$good" "$SCRIPT" sh -c 'exit 7'
check "prints nothing itself" 0 "" -- \
  env TRADE_BOT_ENV="$good" "$SCRIPT" true

live=$TMP/live.env
sed 's#https://paper-api.alpaca.markets#https://api.alpaca.markets#' "$good" >"$live"
chmod 600 "$live"
check "refuses the live endpoint" 2 "must be https://paper-api.alpaca.markets" -- \
  env TRADE_BOT_ENV="$live" "$SCRIPT" true

livekey=$TMP/livekey.env
sed 's#PKINVENTEDKEY#AKINVENTEDKEY#' "$good" >"$livekey"
chmod 600 "$livekey"
check "refuses a live key" 2 "not a paper key" -- \
  env TRADE_BOT_ENV="$livekey" "$SCRIPT" true

open=$TMP/open.env
cp "$good" "$open"
chmod 644 "$open"
check "refuses a file readable by others" 2 "owner-only" -- \
  env TRADE_BOT_ENV="$open" "$SCRIPT" true

check "refuses a missing file" 2 "cannot read" -- \
  env TRADE_BOT_ENV="$TMP/missing.env" "$SCRIPT" true
check "needs a command" 2 "usage" -- \
  env TRADE_BOT_ENV="$good" "$SCRIPT"

out=$(env TRADE_BOT_ENV="$good" "$SCRIPT" true 2>&1)
case $out in *invented*) failed=$((failed + 1)); echo "FAIL: leaked a key" ;; *) passed=$((passed + 1)) ;; esac

echo "with-keys tests (bash $BASH_VERSION): $passed checks passed, $failed failed"
[ "$failed" -eq 0 ]
