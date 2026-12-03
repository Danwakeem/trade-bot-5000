#!/usr/bin/env bash
# Behavioral tests for scripts/doctor. Runs it against a fake PATH and HOME, so
# the result does not depend on what this machine has installed.
set -u

SCRIPT=$(cd "$(dirname "$0")" && pwd)/doctor
TMP=$(mktemp -d) || exit 1
trap 'chmod -R u+rwx "$TMP"; rm -rf "$TMP"' EXIT
trap 'exit 1' HUP INT TERM

passed=0
failed=0

ok() { passed=$((passed + 1)); }
not_ok() {
  failed=$((failed + 1))
  echo "FAIL: $1"
  printf '%s\n' "$out" | sed 's/^/    /'
}
expect_code() { if [ "$code" -eq "$1" ]; then ok; else not_ok "$2: exit $code, want $1"; fi; }
expect_out() {
  case $out in
    *"$1"*) ok ;;
    *) not_ok "$2: output lacks '$1'" ;;
  esac
}
expect_no_out() {
  case $out in
    *"$1"*) not_ok "$2: output should not contain '$1'" ;;
    *) ok ;;
  esac
}

# The utilities doctor itself needs, linked from the real system.
REAL_UTILS="uname ls awk cat"
SENTINEL=do-not-print-this-secret

# new_case: a fake PATH with every tool and bash 5, and a HOME with all
# credentials at mode 600. Sets $BIN and $FAKE_HOME.
n=0
new_case() {
  local u t f
  n=$((n + 1))
  BIN=$TMP/case$n/bin
  FAKE_HOME=$TMP/case$n/home
  mkdir -p "$BIN" "$FAKE_HOME/.config/trade-bot-5000"
  for u in $REAL_UTILS; do ln -s "$(command -v "$u")" "$BIN/$u"; done
  for t in git gh jq openssl curl shellcheck opencode uv node pnpm opentunnel; do
    printf '#!/bin/sh\nexit 0\n' >"$BIN/$t"
    chmod 755 "$BIN/$t"
  done
  fake_bash 5
  for f in github-app.json github-app.pem bot.env; do
    echo "$SENTINEL" >"$FAKE_HOME/.config/trade-bot-5000/$f"
    chmod 600 "$FAKE_HOME/.config/trade-bot-5000/$f"
  done
}
# fake_bash MAJOR: the 'bash' on the fake PATH reports this major version.
fake_bash() { printf '#!/bin/sh\necho %s\n' "$1" >"$BIN/bash" && chmod 755 "$BIN/bash"; }

run() {
  out=$(PATH=$BIN HOME=$FAKE_HOME "$BASH" "$SCRIPT" "$@" 2>&1)
  code=$?
}

# --- everything present ---
new_case
run
expect_code 0 "all present"
expect_out "doctor: OK (0 warning(s))" "all present"
expect_no_out "FAIL" "all present"
expect_out "PASS  bash 5.x on PATH" "all present"
expect_out "PASS  github-app.pem (exists, -rw-------)" "all present"
expect_no_out "$SENTINEL" "never prints credential contents"

# --- each required tool, when missing, fails ---
for t in git gh jq openssl curl shellcheck opencode uv; do
  new_case
  rm "$BIN/$t"
  run
  expect_code 1 "missing $t"
  expect_out "FAIL  $t: not found" "missing $t"
  expect_out "Install: " "missing $t has a hint"
done

# --- tools needed later only warn ---
for t in node pnpm opentunnel; do
  new_case
  rm "$BIN/$t"
  run
  expect_code 0 "missing $t"
  expect_out "WARN  $t: not found" "missing $t"
done

# --- bash version ---
new_case
fake_bash 3
run
expect_code 1 "bash 3"
expect_out "FAIL  bash: the first bash on PATH is 3.x" "bash 3"

new_case
rm "$BIN/bash"
run
expect_code 1 "no bash on PATH"
expect_out "FAIL  bash: cannot run 'bash' from PATH" "no bash on PATH"

# --- credentials ---
for f in github-app.json github-app.pem; do
  new_case
  rm "$FAKE_HOME/.config/trade-bot-5000/$f"
  run
  expect_code 1 "missing $f"
  expect_out "FAIL  $f: missing" "missing $f"
done

new_case
rm "$FAKE_HOME/.config/trade-bot-5000/bot.env"
run
expect_code 0 "missing bot.env"
expect_out "WARN  bot.env: missing" "missing bot.env"

for f in github-app.pem bot.env; do
  new_case
  chmod 644 "$FAKE_HOME/.config/trade-bot-5000/$f"
  run
  expect_code 1 "$f readable by others"
  expect_out "FAIL  $f: permissions are -rw-r--r--, must be owner-only" "$f readable by others"
  expect_no_out "$SENTINEL" "$f readable by others: contents not printed"
done

new_case
chmod 400 "$FAKE_HOME/.config/trade-bot-5000/github-app.pem"
run
expect_code 0 "read-only key"

# --- usage ---
new_case
run --help
expect_code 0 "--help"
expect_out "Usage: doctor" "--help"

run --bogus
expect_code 2 "unknown argument"
expect_out "unknown argument '--bogus'" "unknown argument"

echo "doctor tests (bash $BASH_VERSION): $passed checks passed, $failed failed"
[ "$failed" -eq 0 ]
