#!/usr/bin/env bash
# Offline behavioral tests for gh-agent-token, agent-gh and agent-git. They run
# with a scratch HOME, a throwaway key and stand-ins for curl and gh; the real
# App credentials are never read.
# shellcheck disable=SC2016 # literal $ in stand-in scripts is intended
set -u
unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE

HERE=$(cd "$(dirname "$0")" && pwd)
TMP=$(mktemp -d "${TMPDIR:-/tmp}/agent-identity.XXXXXX") || exit 1
trap 'rm -rf "$TMP"' EXIT
trap 'exit 1' HUP INT TERM

passed=0
failed=0
out='' err='' code=0

ok() { passed=$((passed + 1)); }
not_ok() {
  failed=$((failed + 1))
  echo "FAIL: $1"
  printf '%s\n%s\n' "$out" "$err" | sed 's/^/    /'
}
check() { # check LABEL COMMAND...
  local label=$1
  shift
  if "$@"; then ok; else not_ok "$label"; fi
}
has() { case $1 in *"$2"*) return 0 ;; *) return 1 ;; esac; }
lacks() { ! has "$1" "$2"; }

export HOME=$TMP/home
export STUB=$TMP/stub
export GIT_CONFIG_NOSYSTEM=1
unset XDG_CONFIG_HOME
CONF=$HOME/.config/trade-bot-5000
CACHE=$CONF/github-token-cache.json
FAKE='FAKE-installation-token-1'

# --- stand-ins: they record what they receive and answer like GitHub ---
mkdir -p "$TMP/bin" "$CONF" "$STUB"
cat >"$TMP/bin/curl" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "$*" >>"$STUB/curl.args"
cat >"$STUB/curl.stdin"
url=${!#}
case $url in
  */installation) printf '{"id":77}\n%s' "${STUB_INSTALL_STATUS:-200}" ;;
  */access_tokens)
    printf '{"token":"%s","expires_at":"%s","repositories":[%s]}\n201' "$STUB_TOKEN" \
      "$(jq -rn 'now + 3600 | floor | todate')" \
      "${STUB_REPOS:-{\"full_name\":\"Danwakeem/trade-bot-5000\"\}}"
    ;;
  *) printf '{}\n404' ;;
esac
EOF
cat >"$TMP/bin/gh" <<'EOF'
#!/usr/bin/env bash
printf '%s\n' "$*" >>"$STUB/gh.args"
printf '%s' "${GH_TOKEN-}" >"$STUB/gh.token"
printf '%s|%s|%s|%s' "${GITHUB_TOKEN-unset}" "${GH_HOST-}" "${GIT_SSH_COMMAND-}" "${GIT_ALLOW_PROTOCOL-}" >"$STUB/gh.env"
case $* in
  'api users/'*) echo 4242 ;;
esac
exit "${STUB_GH_EXIT:-0}"
EOF
chmod +x "$TMP/bin/curl" "$TMP/bin/gh"
export PATH="$TMP/bin:$PATH"
export STUB_TOKEN=$FAKE

openssl genrsa -out "$CONF/github-app.pem" 2048 2>/dev/null || { echo "cannot generate a test key"; exit 1; }
openssl rsa -in "$CONF/github-app.pem" -pubout -out "$TMP/public.pem" 2>/dev/null
echo '{"app_id":123456,"slug":"test-agents"}' >"$CONF/github-app.json"

run() { # run SCRIPT ARGS...: sets $out, $err and $code
  local script=$1
  shift
  "$BASH" "$HERE/$script" "$@" >"$TMP/out" 2>"$TMP/err" </dev/null
  code=$?
  out=$(cat "$TMP/out")
  err=$(cat "$TMP/err")
}
reset() { rm -f "$CACHE" "$STUB"/*; }
calls() { if [ -f "$STUB/curl.args" ]; then grep -c . "$STUB/curl.args"; else echo 0; fi; }
mode() { find "$1" -prune -perm 600 | grep -q .; }
decode() { # base64url to bytes
  local s
  s=$(printf '%s' "$1" | tr -- '-_' '+/')
  while [ $((${#s} % 4)) -ne 0 ]; do s="$s="; done
  printf '%s' "$s" | openssl base64 -d -A
}

# --- minting: output, JWT, request shape, cache ---
reset
before=$(date +%s)
run gh-agent-token
after=$(date +%s)
check "mint succeeds" [ "$code" -eq 0 ]
check "stdout is exactly the token" [ "$out" = "$FAKE" ]
check "nothing on stderr" [ -z "$err" ]
check "cache is 0600" mode "$CACHE"
check "no temporary files left" [ -z "$(find "$CONF" -name '.token-cache.*')" ]
args=$(cat "$STUB/curl.args")
check "asks for this repository's installation" has "$args" "https://api.github.com/repos/Danwakeem/trade-bot-5000/installation"
check "token request is restricted to this repository" has "$args" '{"repositories":["trade-bot-5000"]} https://api.github.com/app/installations/77/access_tokens'
check "curl ignores ~/.curlrc" has "$args" "-q "

jwt=$(sed -n 's/^header = "Authorization: Bearer \(.*\)"$/\1/p' "$STUB/curl.stdin")
check "the JWT is sent on curl's stdin" [ -n "$jwt" ]
check "the JWT is not in curl's arguments" lacks "$args" "${jwt%%.*}"
IFS=. read -r h p s extra <<<"$jwt"
check "the JWT has three parts" [ -n "$h" ] && check "no fourth part" [ -n "$s" ] && check "no extra" [ -z "$extra" ]
check "JWT is unpadded base64url" lacks "$jwt" "="
check "JWT has no + or /" [ "$jwt" = "$(printf '%s' "$jwt" | tr -d '+/')" ]
check "JWT header" [ "$(decode "$h" | jq -cS .)" = '{"alg":"RS256","typ":"JWT"}' ]
claims=$(decode "$p")
check "iss is the app id" [ "$(jq -r .iss <<<"$claims")" = 123456 ]
iat=$(jq .iat <<<"$claims")
exp=$(jq .exp <<<"$claims")
check "iat is 60 s in the past" [ "$iat" -ge $((before - 61)) ] && check "iat upper bound" [ "$iat" -le $((after - 60)) ]
check "exp is in the future, at most 9 minutes" [ "$exp" -gt "$after" ] && check "exp bound" [ "$exp" -le $((after + 540)) ]
decode "$s" >"$TMP/signature"
check "signature verifies with the public key" \
  openssl dgst -sha256 -verify "$TMP/public.pem" -signature "$TMP/signature" <(printf '%s.%s' "$h" "$p") >/dev/null

# --- cache expiry ---
cached() { # cached SECONDS-LEFT [APP-ID]
  jq -n --argjson left "$1" --argjson id "${2:-123456}" \
    '{app_id: $id, token: "FAKE-cached", expires_at: (now + $left | floor | todate)}' >"$CACHE"
}
reuses() { # reuses LABEL SECONDS-LEFT WANT-TOKEN WANT-CURL-CALLS [APP-ID]
  reset
  cached "$2" "${5:-}"
  run gh-agent-token
  check "$1: token" [ "$out" = "$3" ]
  check "$1: requests" [ "$(calls)" -eq "$4" ]
}
reuses "fresh cache is reused" 3600 FAKE-cached 0
reuses "more than 5 minutes left is reused" 360 FAKE-cached 0
reuses "less than 5 minutes left is renewed" 240 "$FAKE" 2
reuses "expired is renewed" -10 "$FAKE" 2
reuses "another app's cache is not used" 3600 "$FAKE" 2 999
reset
echo 'garbage' >"$CACHE"
run gh-agent-token
check "corrupt cache is replaced" [ "$out" = "$FAKE" ]
# A non-UTC zone with daylight saving must not shift the expiry.
reset
cached 240
TZ=America/New_York run gh-agent-token
check "expiry does not depend on TZ" [ "$out" = "$FAKE" ]

# --- failures: closed, and no token or JWT in the messages ---
refused() { # refused LABEL MESSAGE
  check "$1: fails" [ "$code" -ne 0 ]
  check "$1: no output" [ -z "$out" ]
  check "$1: says why" has "$err" "$2"
  check "$1: no token in the message" lacks "$err" FAKE
  check "$1: no JWT in the message" lacks "$err" "$h"
  check "$1: nothing cached" [ ! -e "$CACHE" ]
}
reset
STUB_REPOS='{"full_name":"Danwakeem/trade-bot-5000"},{"full_name":"Danwakeem/other"}' run gh-agent-token
refused "token covering a second repository" "not restricted"
reset
STUB_REPOS=' ' run gh-agent-token
refused "token with no repository list" "not restricted"
reset
STUB_INSTALL_STATUS=401 run gh-agent-token
refused "GitHub rejects the JWT" "HTTP 401"
reset
cp "$CONF/github-app.pem" "$TMP/key.bak"
echo 'not a key' >"$CONF/github-app.pem"
run gh-agent-token
refused "unusable key" "could not sign"
cp "$TMP/key.bak" "$CONF/github-app.pem"

# Missing credentials, even with a still-valid cached token: nothing runs.
for file in github-app.pem github-app.json; do
  reset
  cached 3600
  mv "$CONF/$file" "$TMP/moved"
  for script in gh-agent-token agent-gh agent-git; do
    run "$script" version
    [ "$script" != gh-agent-token ] || run "$script"
    check "$script without $file fails" [ "$code" -ne 0 ]
    check "$script without $file prints nothing on stdout" [ -z "$out" ]
    check "$script without $file names it" has "$err" "$file"
  done
  check "gh never ran without $file" [ ! -e "$STUB/gh.args" ]
  mv "$TMP/moved" "$CONF/$file"
done

# --- agent-gh ---
reset
GITHUB_TOKEN=FAKE-founder GH_HOST=example.com run agent-gh pr view 5 --json 'a b'
check "agent-gh passes arguments through" [ "$(cat "$STUB/gh.args")" = "pr view 5 --json a b" ]
check "agent-gh gives gh the bot token" [ "$(cat "$STUB/gh.token")" = "$FAKE" ]
check "agent-gh pins host, drops other tokens, gives gh's git no transport" \
  [ "$(cat "$STUB/gh.env")" = "unset|github.com|false|none" ]
check "agent-gh prints no token itself" lacks "$out$err" FAKE
STUB_GH_EXIT=4 run agent-gh pr checks
check "agent-gh keeps gh's exit code" [ "$code" -eq 4 ]

# --- agent-git ---
reset
# The founder's setup: own identity, signing, a credential helper and an SSH remote.
cat >"$HOME/.gitconfig" <<'EOF'
[user]
	name = Founder
	email = founder@example.com
[commit]
	gpgsign = true
[credential]
	helper = "!f() { echo username=founder; echo password=FAKE-founder; }; f"
[credential "https://github.com"]
	helper = "!f() { echo username=founder; echo password=FAKE-founder; }; f"
EOF
git init --quiet "$TMP/repo"
cd "$TMP/repo" || exit 1
git remote add origin git@github.com:Danwakeem/trade-bot-5000.git
echo x >file
git add file

run agent-git commit -m 'T-0000: test'
check "agent-git commits" [ "$code" -eq 0 ]
check "agent-git prints no token on commit" lacks "$out$err" FAKE
bot='test-agents[bot] <4242+test-agents[bot]@users.noreply.github.com>'
check "author and committer are the bot" \
  [ "$(git log -1 --format='%an <%ae>|%cn <%ce>')" = "$bot|$bot" ]
check "bot user id is looked up with an escaped login" has "$(cat "$STUB/gh.args")" "api users/test-agents%5Bbot%5D --jq .id"
check "bot user id is cached in the App json" [ "$(jq -c . "$CONF/github-app.json")" = '{"app_id":123456,"slug":"test-agents","bot_user_id":4242}' ]
check "App json stays 0600" mode "$CONF/github-app.json"
rm -f "$STUB/gh.args"
run agent-git status --short
check "bot user id is looked up only once" [ ! -e "$STUB/gh.args" ]

# --- agent-git and the network ---
# git's own HTTPS helper is replaced, so the real git runs offline. The stand-in
# records what the transport would use: the URL after all rewriting, the headers
# and credentials git resolves for it, and whether a netrc is in reach.
EXEC=$TMP/exec
mkdir "$EXEC" "$TMP/tmp"
ln -s "$(git --exec-path)"/* "$EXEC/"
rm -f "$EXEC/git-remote-https"
cat >"$EXEC/git-remote-https" <<'EOF'
#!/usr/bin/env bash
url=$2
{
  echo "url=$url"
  echo "header=$({ git config --get-urlmatch http.extraHeader "$url"; git config --list | grep -i extraheader; } | tr '\n' ' ')"
  printf 'url=%s\n\n' "$url" | git credential fill 2>&1
  [ ! -e "$HOME/.netrc" ] || echo "netrc in reach"
  git config --list
} >>"$STUB/transport"
while read -r cmd arg; do
  case $cmd in
    capabilities) printf 'push\nfetch\n\n' ;;
    list)
      cat "$STUB/refs" 2>/dev/null
      echo
      ;;
    push)
      echo "pushed=$arg" >>"$STUB/transport"
      reply="ok ${arg#*:}"
      while read -r line && [ -n "$line" ]; do :; done
      printf '%s\n\n' "$reply"
      ;;
  esac
done
EOF
chmod +x "$EXEC/git-remote-https"
export GIT_EXEC_PATH=$EXEC
export TMPDIR=$TMP/tmp # so a leftover temporary git directory is visible
url=https://github.com/Danwakeem/trade-bot-5000.git
branch=$(git symbolic-ref --short HEAD)
sha=$(git rev-parse HEAD)
# An HTTPS origin, so that URL rewrite rules would apply to a push by name.
git remote set-url origin "$url"
cp .git/config "$TMP/repo.config"
cp "$HOME/.gitconfig" "$TMP/global.config"
restore() {
  cp "$TMP/repo.config" .git/config
  cp "$TMP/global.config" "$HOME/.gitconfig"
  rm -f "$HOME/.netrc" "$STUB/transport" "$STUB/refs"
}
transport() { cat "$STUB/transport" 2>/dev/null; }
pushed_as_bot() { # pushed_as_bot LABEL: one push, to the fixed URL, as the bot only
  local t
  t=$(transport)
  out="$out
$t"
  check "$1: push succeeds" [ "$code" -eq 0 ]
  check "$1: goes to the fixed URL only" [ "$(grep '^url=' <<<"$t" | sort -u)" = "url=$url" ]
  check "$1: sends the commit" has "$t" "pushed=$sha:refs/heads/"
  check "$1: authenticates with the bot token" has "$t" "password=$FAKE"
  check "$1: no founder credential or header" lacks "$t" FOUNDER
  check "$1: no extra header at all" [ "$(grep '^header=' <<<"$t" | sort -u)" = "header=" ]
  check "$1: no netrc in reach" lacks "$t" "netrc in reach"
}

restore
run agent-git push -u origin "$branch"
pushed_as_bot "plain push"
check "push records the tracking ref" [ "$(git rev-parse "refs/remotes/origin/$branch")" = "$sha" ]
check "push -u sets the upstream" \
  [ "$(git config "branch.$branch.remote") $(git config "branch.$branch.merge")" = "origin refs/heads/$branch" ]
check "push prints no token" lacks "$(cat "$TMP/out" "$TMP/err")" "$FAKE"

# Regression (review round 1, blocker 1): stored headers and helpers.
restore
helper='!f() { echo username=FOUNDER; echo password=FOUNDER; }; f'
for scope in "" ".https://github.com" ".https://github.com/" ".$url"; do
  git config "http$scope.extraHeader" "Authorization: basic FOUNDER"
  git config "credential$scope.helper" "$helper"
done
git config "credential.$url.username" FOUNDER
printf '[http "%s"]\n\textraHeader = Authorization: basic FOUNDER\n' "$url" >"$TMP/included"
git config include.path "$TMP/included"
git config --global "http.$url.extraHeader" "Authorization: basic FOUNDER"
GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0="http.$url.extraHeader" GIT_CONFIG_VALUE_0='Authorization: FOUNDER' \
  GIT_CONFIG_PARAMETERS="'http.extraHeader'='Authorization: FOUNDER'" \
  run agent-git push origin "$branch"
pushed_as_bot "planted headers and helpers"

restore
echo 'machine github.com login FOUNDER password FOUNDER' >"$HOME/.netrc"
run agent-git push origin "$branch"
pushed_as_bot "netrc"

restore
git remote set-url origin git@github.com:Danwakeem/trade-bot-5000.git
run agent-git push origin "$branch"
pushed_as_bot "SSH origin"

# Regression (review round 1, blocker 2): redirection of the push target.
redirected() { # redirected LABEL: with the rules just planted, push as usual
  run agent-git push origin "$branch"
  pushed_as_bot "$1"
  restore
}
restore
git config remote.origin.pushurl https://github.com/example/FOUNDER.git
redirected "origin.pushurl"
git config url.https://example.invalid/FOUNDER/.pushInsteadOf https://github.com/
redirected "pushInsteadOf"
git config url.https://example.invalid/FOUNDER/.insteadOf https://github.com/
redirected "insteadOf"
git config --global url.https://example.invalid/FOUNDER/.insteadOf "$url"
redirected "global insteadOf"
git config "remote.$url.pushurl" https://example.invalid/FOUNDER.git
redirected "a remote named like the URL"

restore
cd "$TMP" || exit 1
run agent-git -C "$TMP/repo" push -q origin HEAD:refs/heads/other
cd "$TMP/repo" || exit 1
pushed_as_bot "-C and SRC:DST"
check "SRC:DST picks the destination" has "$(transport)" "pushed=$sha:refs/heads/other"

# Anything but a plain push to origin is refused before the network.
restore
for args in 'push https://example.invalid/r.git HEAD' 'push upstream HEAD' 'push --force origin HEAD' \
  "push origin +HEAD:$branch" "push origin :$branch" 'push --delete origin x' \
  'push --repo=https://example.invalid/r.git' 'fetch upstream' 'ls-remote git@example.invalid:o/r.git'; do
  # shellcheck disable=SC2086 # split into arguments
  run agent-git $args
  check "'$args' is refused" [ "$code" -ne 0 ]
  check "'$args' never reaches a transport" [ ! -e "$STUB/transport" ]
done

# Other commands cannot use the network, whatever the repository allows.
git config protocol.https.allow always
git config remote.origin.url "$url"
git config alias.p push
for args in 'pull origin main' "p origin $branch" "-c protocol.allow=always push origin $branch" \
  "clone $url $TMP/clone" 'remote update'; do
  # shellcheck disable=SC2086
  run agent-git $args
  check "'$args' fails" [ "$code" -ne 0 ]
  check "'$args' never reaches a transport" [ ! -e "$STUB/transport" ]
done

restore
other=$(git commit-tree -m other "HEAD^{tree}")
printf '%s refs/heads/main\n' "$other" >"$STUB/refs"
git config remote.origin.url https://example.invalid/FOUNDER.git
git config "http.$url.extraHeader" "Authorization: basic FOUNDER"
run agent-git fetch origin
check "fetch succeeds" [ "$code" -eq 0 ]
check "fetch updates origin's tracking refs" [ "$(git rev-parse refs/remotes/origin/main)" = "$other" ]
check "fetch uses the fixed URL and no founder settings" lacks "$(transport)" FOUNDER
run agent-git ls-remote --exit-code origin refs/heads/main
check "ls-remote lists the remote's refs" has "$out" "$other"
check "ls-remote uses no founder settings" lacks "$(transport)" FOUNDER
check "no temporary git directory is left" [ -z "$(ls -A "$TMPDIR")" ]
restore
unset GIT_EXEC_PATH

printf '#!/bin/sh\necho used >"%s/ssh.used"\n' "$STUB" >"$TMP/bin/ssh"
chmod +x "$TMP/bin/ssh"
git remote set-url origin git@github.com:Danwakeem/trade-bot-5000.git
GIT_SSH=$TMP/bin/ssh run agent-git pull origin main
check "pull over SSH fails" [ "$code" -ne 0 ]
check "ssh is never run" [ ! -e "$STUB/ssh.used" ]

# Tracing the wrappers must not reveal the token.
for script in gh-agent-token agent-gh agent-git; do
  reset
  args=version
  [ "$script" != gh-agent-token ] || args=''
  # shellcheck disable=SC2086 # empty means no argument
  "$BASH" -x "$HERE/$script" $args >/dev/null 2>"$TMP/err" </dev/null
  err=$(cat "$TMP/err")
  check "bash -x $script shows no token" lacks "$err" "$FAKE"
done

echo "agent-identity tests (bash $BASH_VERSION): $passed checks passed, $failed failed"
[ "$failed" -eq 0 ]
