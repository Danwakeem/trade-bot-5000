#!/usr/bin/env bash
# Behavioral tests for probe-quote-feeds (D-0023's execution-feed rule). Runs it
# offline against synthetic response files: no keys, no network. All prices and
# timestamps below are invented.
set -u

SCRIPT=$(cd "$(dirname "$0")" && pwd)/probe-quote-feeds
SCRATCH=${TMPDIR:-/tmp}/trade-bot-5000/T-0001 # task-scoped scratch (AGENTS.md)
mkdir -p "$SCRATCH" || exit 1
TMP=$(mktemp -d "$SCRATCH/probe-quote-feeds-test.XXXXXX") || exit 1
trap 'chmod -R u+rwx "$TMP"; rm -rf "$TMP"' EXIT
trap 'exit 1' HUP INT TERM
export TMPDIR="$TMP/tmp" # so leftover scratch directories are visible
mkdir -p "$TMPDIR"

passed=0
failed=0
out=''
code=0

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

# Invented quotes. The price 123.45 is a sentinel that must never be printed.
EARLY='{"t":"2026-10-15T13:30:05.123456789Z","bp":123.45,"ap":123.47}'
MID='{"t":"2026-10-15T16:00:00Z","bp":123.40,"ap":123.42}'
LATE='{"t":"2026-10-15T19:59:58.5Z","bp":123.50,"ap":123.52}'
EARLY_SIP='{"t":"2026-10-15T13:30:01Z","bp":123.45,"ap":123.46}'
LATE_SIP='{"t":"2026-10-15T19:59:59Z","bp":123.51,"ap":123.52}'

# page DIR FEED N STATUS BODY: writes one synthetic page.
page() {
  mkdir -p "$1"
  printf '%s\n' "$4" >"$1/$2.$3.status"
  printf '%s\n' "$5" >"$1/$2.$3.json"
}
# good_feed DIR FEED: a complete, valid single-page feed.
good_feed() { page "$1" "$2" 1 200 "{\"quotes\":[$EARLY_SIP,$MID,$LATE_SIP],\"next_page_token\":null}"; }

n=0
new_case() {
  n=$((n + 1))
  D=$TMP/case$n
  mkdir -p "$D"
}
run() {
  out=$("$SCRIPT" "$@" 2>&1)
  code=$?
}

# 1. Valid: iex over two pages (quotes out of order on page 1), sip on one page.
new_case
page "$D" iex 1 200 "{\"quotes\":[$MID,$EARLY],\"next_page_token\":\"tok-a\"}"
page "$D" iex 2 200 "{\"quotes\":[$LATE],\"next_page_token\":null}"
good_feed "$D" sip
run --fixtures "$D"
expect_code 0 "valid case"
expect_out "outcome: EXEC_FEED = sip" "valid case"
expect_out "feed=iex result=pass last_http=200 pages=2 valid_quotes=3 invalid_quotes=0 first_t=2026-10-15T13:30:05.123456789Z last_t=2026-10-15T19:59:58.5Z" "valid case iex summary"
expect_out "feed=sip result=pass" "valid case sip"
expect_no_out "123.4" "valid case prints no prices"

# 2. Non-numeric prices: every sip quote has string prices, so 0 valid quotes.
new_case
good_feed "$D" iex
page "$D" sip 1 200 '{"quotes":[{"t":"2026-10-15T13:30:30Z","bp":"oops","ap":"z"},{"t":"2026-10-15T19:59:30Z","bp":"1","ap":"2"}],"next_page_token":null}'
run --fixtures "$D"
expect_code 1 "non-numeric prices"
expect_out 'feed=sip result=fail last_http=200 pages=1 valid_quotes=0 invalid_quotes=2 first_t=none last_t=none reason="no valid quotes"' "non-numeric prices"
expect_out "outcome: EXEC_FEED = iex" "non-numeric prices"

# 3a. Missing price field and bid above ask: those quotes are invalid, the rest still pass.
new_case
good_feed "$D" iex
page "$D" sip 1 200 "{\"quotes\":[$EARLY_SIP,{\"t\":\"2026-10-15T14:00:00Z\",\"bp\":10},{\"t\":\"2026-10-15T14:00:01Z\",\"bp\":11,\"ap\":10},{\"t\":\"2026-10-15T14:00:02Z\",\"bp\":0,\"ap\":10},$LATE_SIP],\"next_page_token\":null}"
run --fixtures "$D"
expect_code 0 "missing price field"
expect_out "feed=sip result=pass last_http=200 pages=1 valid_quotes=2 invalid_quotes=3" "missing price field"

# 3b. Missing timestamp: the page is malformed and the feed fails.
new_case
good_feed "$D" iex
page "$D" sip 1 200 "{\"quotes\":[$EARLY_SIP,{\"bp\":1,\"ap\":2},$LATE_SIP],\"next_page_token\":null}"
run --fixtures "$D"
expect_code 1 "missing timestamp"
expect_out 'reason="malformed body on page 1"' "missing timestamp"

# 3c. Unparseable timestamp and missing quotes field.
new_case
good_feed "$D" sip
page "$D" iex 1 200 "{\"quotes\":[{\"t\":\"15 Oct 2026 13:30\",\"bp\":1,\"ap\":2}],\"next_page_token\":null}"
run --fixtures "$D"
expect_code 1 "unparseable timestamp"
expect_out 'feed=iex result=fail' "unparseable timestamp"
new_case
good_feed "$D" sip
page "$D" iex 1 200 '{"next_page_token":null}'
run --fixtures "$D"
expect_code 1 "missing quotes field"
expect_out 'reason="malformed body on page 1"' "missing quotes field"

# 4. A non-200 page mid-stream fails even though page 1 already covered the session.
new_case
good_feed "$D" sip
page "$D" iex 1 200 "{\"quotes\":[$EARLY,$LATE],\"next_page_token\":\"tok-a\"}"
page "$D" iex 2 500 '{"message":"internal error"}'
run --fixtures "$D"
expect_code 1 "non-200 mid-stream"
expect_out 'feed=iex result=fail last_http=500 pages=2 valid_quotes=2' "non-200 mid-stream"
expect_out 'reason="HTTP 500 on page 2"' "non-200 mid-stream"

# 5. A malformed 200 page mid-stream, and a missing page, also fail.
new_case
good_feed "$D" sip
page "$D" iex 1 200 "{\"quotes\":[$EARLY,$LATE],\"next_page_token\":\"tok-a\"}"
page "$D" iex 2 200 'not json'
run --fixtures "$D"
expect_code 1 "malformed page mid-stream"
expect_out 'reason="malformed body on page 2"' "malformed page mid-stream"
new_case
good_feed "$D" sip
page "$D" iex 1 200 "{\"quotes\":[$EARLY,$LATE],\"next_page_token\":\"tok-a\"}"
run --fixtures "$D"
expect_code 1 "incomplete download"
expect_out 'reason="download failed on page 2"' "incomplete download"

# 6. Truncated session: the last valid quote is before 19:59:00Z.
new_case
good_feed "$D" iex
page "$D" sip 1 200 "{\"quotes\":[$EARLY_SIP,{\"t\":\"2026-10-15T19:30:00Z\",\"bp\":1,\"ap\":2}],\"next_page_token\":null}"
run --fixtures "$D"
expect_code 1 "truncated session"
expect_out 'reason="last valid quote before 2026-10-15T19:59:00Z"' "truncated session"

# 7. Late start: the first valid quote is after 13:31:00Z (an earlier invalid one does not count).
new_case
good_feed "$D" sip
page "$D" iex 1 200 "{\"quotes\":[{\"t\":\"2026-10-15T13:30:00Z\",\"bp\":\"x\",\"ap\":2},{\"t\":\"2026-10-15T13:31:00.5Z\",\"bp\":1,\"ap\":2},$LATE],\"next_page_token\":null}"
run --fixtures "$D"
expect_code 1 "late start"
expect_out 'reason="first valid quote after 2026-10-15T13:31:00Z"' "late start"

# 8. Timestamp outside the requested window, and a repeated page token.
new_case
good_feed "$D" iex
page "$D" sip 1 200 "{\"quotes\":[$EARLY_SIP,{\"t\":\"2026-10-16T13:30:00Z\",\"bp\":1,\"ap\":2},$LATE_SIP],\"next_page_token\":null}"
run --fixtures "$D"
expect_code 1 "timestamp outside window"
new_case
good_feed "$D" sip
page "$D" iex 1 200 "{\"quotes\":[$EARLY],\"next_page_token\":\"tok-a\"}"
page "$D" iex 2 200 "{\"quotes\":[$LATE],\"next_page_token\":\"tok-a\"}"
run --fixtures "$D"
expect_code 1 "repeated page token"
expect_out 'reason="repeated page token after page 2"' "repeated page token"

# 9. Both feeds empty.
new_case
page "$D" iex 1 200 '{"quotes":null,"next_page_token":null}'
page "$D" sip 1 200 '{"quotes":[],"next_page_token":null}'
run --fixtures "$D"
expect_code 1 "empty feeds"
expect_out 'feed=iex result=fail last_http=200 pages=1 valid_quotes=0' "empty feeds"

# 9b. Generated boundary cases: a quote 1 ns either side of, and exactly at, every
# threshold. The window is inclusive at both ends (Alpaca documents an inclusive
# end); "first by" and "last from" are inclusive too. Timestamps compare exactly,
# so a 1 ns difference must change the outcome.
# boundary NAME FEED-BODY-QUOTES WANT-CODE [WANT-OUTPUT]
boundary() {
  new_case
  good_feed "$D" iex
  page "$D" sip 1 200 "{\"quotes\":[$2],\"next_page_token\":null}"
  run --fixtures "$D"
  expect_code "$3" "boundary: $1"
  [ $# -lt 4 ] || expect_out "$4" "boundary: $1"
}
q() { printf '{"t":"%s","bp":1,"ap":2}' "$1"; }
# Window start 13:30:00Z.
boundary "1 ns before start" "$(q 2026-10-15T13:29:59.999999999Z),$LATE_SIP" 1 'reason="malformed body on page 1"'
boundary "exactly at start" "$(q 2026-10-15T13:30:00Z),$LATE_SIP" 0
boundary "1 ns after start" "$(q 2026-10-15T13:30:00.000000001Z),$LATE_SIP" 0
# Window end 20:00:00Z, inclusive.
boundary "1 ns before end" "$EARLY_SIP,$(q 2026-10-15T19:59:59.999999999Z)" 0
boundary "exactly at end" "$EARLY_SIP,$(q 2026-10-15T20:00:00Z)" 0 'last_t=2026-10-15T20:00:00Z'
boundary "1 ns after end" "$EARLY_SIP,$(q 2026-10-15T20:00:00.000000001Z)" 1 'reason="malformed body on page 1"'
# First valid quote must be at or before 13:31:00Z.
boundary "first 1 ns before first-by" "$(q 2026-10-15T13:30:59.999999999Z),$LATE_SIP" 0
boundary "first exactly at first-by" "$(q 2026-10-15T13:31:00Z),$LATE_SIP" 0
boundary "first 1 ns after first-by" "$(q 2026-10-15T13:31:00.000000001Z),$LATE_SIP" 1 'reason="first valid quote after 2026-10-15T13:31:00Z"'
# Last valid quote must be at or after 19:59:00Z.
boundary "last 1 ns before last-from" "$EARLY_SIP,$(q 2026-10-15T19:58:59.999999999Z)" 1 'reason="last valid quote before 2026-10-15T19:59:00Z"'
boundary "last exactly at last-from" "$EARLY_SIP,$(q 2026-10-15T19:59:00Z)" 0
boundary "last 1 ns after last-from" "$EARLY_SIP,$(q 2026-10-15T19:59:00.000000001Z)" 0
# Fewer fractional digits are padded, not misread: .5 is 500 ms.
boundary "short fraction after first-by" "$(q 2026-10-15T13:31:00.5Z),$LATE_SIP" 1 'reason="first valid quote after'
# Not a real date, and an offset instead of Z, are malformed.
boundary "impossible date" "$EARLY_SIP,$(q 2026-10-15T25:00:00Z),$LATE_SIP" 1 'reason="malformed body on page 1"'
boundary "offset timestamp" "$EARLY_SIP,$(q 2026-10-15T15:00:00+00:00),$LATE_SIP" 1 'reason="malformed body on page 1"'
# Crossed and exponent-notation prices: crossed is invalid; 1e2 is a valid number.
boundary "crossed quote only at start" '{"t":"2026-10-15T13:30:10Z","bp":2,"ap":1},'"$LATE_SIP" 1 'reason="first valid quote after'
boundary "exponent prices" '{"t":"2026-10-15T13:30:10Z","bp":1e2,"ap":1.0001e2},'"$LATE_SIP" 0

# 10. Usage and environment errors never reach the network.
run --bogus
expect_code 2 "unknown argument"
expect_out "unknown argument '--bogus'" "unknown argument"
out=$(env -u APCA_API_KEY_ID -u APCA_API_SECRET_KEY "$SCRIPT" 2>&1)
code=$?
expect_code 2 "live mode without keys"
expect_out "must be set" "live mode without keys"
out=$(env -u TMPDIR "$SCRIPT" --fixtures "$TMP/case1" 2>&1)
code=$?
expect_code 2 "TMPDIR unset"
run --fixtures "$TMP/no-such-dir"
expect_code 2 "missing fixture directory"

# 11. Scratch directories are removed.
if [ -z "$(ls -A "$TMPDIR/trade-bot-5000/T-0001" 2>/dev/null)" ]; then ok; else
  out=$(ls -la "$TMPDIR/trade-bot-5000/T-0001")
  not_ok "scratch directories left behind"
fi

echo "probe-quote-feeds tests (bash $BASH_VERSION): $passed checks passed, $failed failed"
[ "$failed" -eq 0 ]
