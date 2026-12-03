#!/usr/bin/env bash
# Offline test of scripts/shadow-session: fake keys, fake caffeinate and uv.
set -u

here=$(cd "$(dirname "$0")" && pwd)
mkdir -p "${TMPDIR:-/tmp}/trade-bot-5000/T-0004"
work=$(mktemp -d "${TMPDIR:-/tmp}/trade-bot-5000/T-0004/session.XXXXXX") || exit 1
trap 'chmod -R u+rwx "$work"; rm -rf "$work"' EXIT
failed=0
checks=0

check() { # check NAME CONDITION...
  local name=$1
  shift
  checks=$((checks + 1))
  if ! "$@"; then
    echo "FAIL: $name"
    failed=1
  fi
}

mkdir "$work/bin"
cat >"$work/bin/caffeinate" <<'FAKE'
#!/usr/bin/env bash
printf 'caffeinate' >>"$LOG"
while [ "${1#-}" != "$1" ]; do
  printf ' %s' "$1" >>"$LOG"
  shift
done
printf '\n' >>"$LOG"
exec "$@"
FAKE
cat >"$work/bin/uv" <<'FAKE'
#!/usr/bin/env bash
echo "uv $* key=${APCA_API_KEY_ID:+set}" >>"$LOG"
FAKE
chmod +x "$work/bin/caffeinate" "$work/bin/uv"

env_file=$work/bot.env
printf '%s\n' APCA_API_KEY_ID=PKFAKE APCA_API_SECRET_KEY=fakesecret \
  APCA_API_BASE_URL=https://paper-api.alpaca.markets OPENROUTER_API_KEY=sk-fake >"$env_file"
chmod 600 "$env_file"

run() { # run ARGS...
  : >"$work/log"
  LOG=$work/log TRADE_BOT_ENV=$env_file PATH="$work/bin:$PATH" \
    "$BASH" "$here/shadow-session" "$@" >"$work/out" 2>&1
}
# shellcheck disable=SC2317,SC2329 # called through check
logged() { grep -q -- "$1" "$work/log"; }
# shellcheck disable=SC2317,SC2329 # called through check
silent() { ! grep -qE 'PKFAKE|fakesecret|sk-fake' "$work/log" "$work/out"; }

run
check "default succeeds" test $? -eq 0
check "default records a session" logged 'python -m tradebot.shadow run key=set$'
check "keeps the Mac awake" logged '^caffeinate -i -m -s$'
check "prints and passes no key" silent
run after-close --date 2026-12-07
check "passes arguments" logged 'tradebot.shadow after-close --date 2026-12-07 key=set$'
run --data /tmp/elsewhere smoke --smoke
check "data directory" logged 'tradebot.shadow --data /tmp/elsewhere smoke --smoke key=set$'
run order
check "unknown command refused" test $? -eq 2
check "unknown command runs nothing" test ! -s "$work/log"

printf '%s\n' APCA_API_KEY_ID=PKFAKE APCA_API_BASE_URL=https://api.alpaca.markets >"$env_file"
run
check "live endpoint refused" test $? -ne 0
check "live endpoint runs nothing" test ! -s "$work/log"

echo "shadow-session.test: $checks checks"
exit "$failed"
