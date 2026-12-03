#!/usr/bin/env bash
# Behavioral tests for scripts/work-check. The script under test runs with the
# same bash as this suite, so '/bin/bash work-check.test.sh' really tests 3.2.
set -u

SCRIPT=$(cd "$(dirname "$0")" && pwd)/work-check
TMP=$(mktemp -d) || exit 1
trap 'rm -rf "$TMP"' EXIT
trap 'exit 1' HUP INT TERM

passed=0
failed=0

summary() { echo "work-check tests (bash $BASH_VERSION): $passed checks passed, $failed failed"; }

ok() { passed=$((passed + 1)); }
not_ok() {
  failed=$((failed + 1))
  echo "FAIL: $1"
  printf '%s\n' "$out" | sed 's/^/    /'
}

# run ARGS...: sets $out (stdout+stderr) and $code.
run() {
  out=$("$BASH" "$SCRIPT" "$@" 2>&1)
  code=$?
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

# new_case: fresh fixture directory in $D.
n=0
new_case() {
  n=$((n + 1))
  D=$TMP/case$n
  mkdir -p "$D"
}

# task NAME ID STATUS REVIEWER: write a valid contract (plus nothing else).
task() {
  mkdir -p "$D/$1"
  cat >"$D/$1/contract.md" <<EOF
---
id: $2
title: Title of $1
status: $3            # trailing comment
objective: INIT-001
assignee: worker
reviewer: $4
decisions: [D-0001, D-0006]
---

## Objective
## Rationale
## Relevant decisions
## Scope
## Non-goals
## Acceptance criteria
## Dependencies
## Budget / stopping condition
EOF
}
result() { echo "done" >"$D/$1/result.md"; }
verification() { printf -- '---\ntask: x\nverdict: %s   # note\n---\n' "$2" >"$D/$1/verification.md"; }
# edit NAME SED-EXPRESSION: mutate a contract.
edit() {
  sed "$2" "$D/$1/contract.md" >"$D/edit.tmp" && mv "$D/edit.tmp" "$D/$1/contract.md"
}

# rejects LABEL FILE MESSAGE: lint of $D fails naming FILE and the problem.
rejects() {
  run lint "$D"
  expect_code 1 "$1"
  expect_out "$D/$2: $3" "$1"
}

# --- valid records ---
new_case
task T-0001-a T-0001 proposed reviewer
task T-0002-b T-0002 in-review founder
result T-0002-b
task T-0003-c T-0003 "done" reviewer
result T-0003-c
verification T-0003-c pass
task T-0004-d T-0004 "done" founder
result T-0004-d
verification T-0004-d pass-with-notes
task T-0005-e T-0005 "done" none
result T-0005-e
i=5
for s in ready in-progress blocked escalated cancelled; do
  i=$((i + 1))
  id=$(printf 'T-%04d' "$i")
  task "$id-s" "$id" "$s" reviewer
done
run lint "$D"
expect_code 0 "valid records"
expect_out "10 task(s) ok" "valid records"

new_case
task T-0001-a T-0001 ready reviewer
edit T-0001-a "s/\$/$(printf '\r')/"
run lint "$D/"
expect_code 0 "CRLF contract and trailing slash on DIR"

new_case
run lint "$D"
expect_code 0 "empty task directory"

# --- rule 1: contract and frontmatter ---
new_case
mkdir "$D/T-0001-a"
rejects "rule 1 no contract" T-0001-a/contract.md "missing or unreadable contract.md"

new_case
task T-0001-a T-0001 ready reviewer
edit T-0001-a '1d'
rejects "rule 1 no opening ---" T-0001-a/contract.md "must start with a frontmatter block"

new_case
task T-0001-a T-0001 ready reviewer
edit T-0001-a '2,$ s/^---$//'
rejects "rule 1 unclosed block" T-0001-a/contract.md "must start with a frontmatter block"

# --- rule 2: required fields ---
for key in id title status objective assignee reviewer decisions; do
  new_case
  task T-0001-a T-0001 ready reviewer
  edit T-0001-a "/^$key:/d"
  rejects "rule 2 absent $key" T-0001-a/contract.md "frontmatter field '$key' is missing or empty"
done
for empty in 'title:' 'title: ""' 'title: # only a comment' 'decisions: []'; do
  new_case
  task T-0001-a T-0001 ready reviewer
  edit T-0001-a "s/^${empty%%:*}:.*/$empty/"
  rejects "rule 2 empty '$empty'" T-0001-a/contract.md "frontmatter field '${empty%%:*}' is missing or empty"
done
new_case
task T-0001-a T-0001 ready reviewer
edit T-0001-a '/^objective:/d'
echo "objective: only in the body" >>"$D/T-0001-a/contract.md"
rejects "rule 2 body text is not frontmatter" T-0001-a/contract.md "frontmatter field 'objective'"

# --- rule 3: ids ---
for bad in T-1 T-00001 X-0001 T-00a1; do
  new_case
  task T-0001-a "$bad" ready reviewer
  rejects "rule 3 format $bad" T-0001-a/contract.md "id '$bad' must be 'T-' followed by four digits"
done
new_case
task T-0001-a T-0002 ready reviewer
rejects "rule 3 mismatch" T-0001-a/contract.md "id 'T-0002' does not match the directory name prefix"

new_case
task T-0001-a T-0001 ready reviewer
task T-0001-b T-0001 ready reviewer
rejects "rule 3 duplicate" T-0001-b/contract.md "duplicate id 'T-0001', already used by $D/T-0001-a/contract.md"

# --- rules 4 and 5: enumerations ---
for bad in finished Done 'ready done'; do
  new_case
  task T-0001-a T-0001 "$bad" reviewer
  rejects "rule 4 '$bad'" T-0001-a/contract.md "invalid status '$bad'"
done
new_case
task T-0001-a T-0001 ready worker
rejects "rule 5" T-0001-a/contract.md "invalid reviewer 'worker'"

# --- rule 6: headings ---
for heading in Objective Rationale 'Relevant decisions' Scope Non-goals \
  'Acceptance criteria' Dependencies 'Budget \/ stopping condition'; do
  new_case
  task T-0001-a T-0001 ready reviewer
  edit T-0001-a "/^## $heading\$/d"
  # shellcheck disable=SC1003 # tr gets a literal backslash, not a quote escape
  rejects "rule 6 $heading" T-0001-a/contract.md "missing heading '## $(printf '%s' "$heading" | tr -d '\\')'"
done
new_case
task T-0001-a T-0001 ready reviewer
edit T-0001-a 's/^## Scope$/```\
## Scope\
```/'
rejects "rule 6 heading only inside code fence" T-0001-a/contract.md "missing heading '## Scope'"

new_case
task T-0001-a T-0001 ready reviewer
edit T-0001-a 's/^## Scope$/~~~markdown\
## Scope\
~~~/'
rejects "rule 6 heading only inside tilde fence" T-0001-a/contract.md "missing heading '## Scope'"

# A fence is closed only by its own kind, so the '```' line here is content.
new_case
task T-0001-a T-0001 ready reviewer
edit T-0001-a 's/^## Scope$/~~~\
```\
## Scope\
~~~/'
rejects "rule 6 backticks inside tilde fence" T-0001-a/contract.md "missing heading '## Scope'"

new_case
task T-0001-a T-0001 ready reviewer
edit T-0001-a 's/^## Scope$/~~~\
example\
~~~\
## Scope/'
run lint "$D"
expect_code 0 "heading after a closed tilde fence"

# --- UTF-8 byte order mark ---
new_case
task T-0001-a T-0001 ready reviewer
{ printf '\357\273\277'; cat "$D/T-0001-a/contract.md"; } >"$D/bom.tmp"
mv "$D/bom.tmp" "$D/T-0001-a/contract.md"
rejects "BOM" T-0001-a/contract.md "starts with a UTF-8 byte order mark (BOM); save it without one"

# --- rule 7: result.md ---
for s in in-review "done"; do
  new_case
  task T-0001-a T-0001 "$s" none
  rejects "rule 7 $s" T-0001-a/result.md "missing, but required when status is '$s'"
done

# --- rule 8: verification.md ---
new_case
task T-0001-a T-0001 "done" reviewer
result T-0001-a
rejects "rule 8 absent" T-0001-a/verification.md "missing, but required"

for verdict in fail '' passed; do
  new_case
  task T-0001-a T-0001 "done" founder
  result T-0001-a
  verification T-0001-a "$verdict"
  rejects "rule 8 verdict '$verdict'" T-0001-a/verification.md "verdict is '$verdict'"
done

new_case
task T-0001-a T-0001 "done" reviewer
result T-0001-a
echo "verdict: pass" >"$D/T-0001-a/verification.md"
rejects "rule 8 verdict outside frontmatter" T-0001-a/verification.md "must start with a frontmatter block"

# --- all violations reported in one run ---
new_case
task T-0001-a T-0001 bogus nobody
edit T-0001-a '/^## Scope$/d'
mkdir "$D/T-0002-b"
task T-0003-c T-0003 "done" reviewer
run lint "$D"
expect_code 1 "multiple violations"
expect_out "invalid status 'bogus'" "multiple violations"
expect_out "invalid reviewer 'nobody'" "multiple violations"
expect_out "missing heading '## Scope'" "multiple violations"
expect_out "T-0002-b/contract.md: missing" "multiple violations"
expect_out "T-0003-c/result.md: missing" "multiple violations"
expect_out "T-0003-c/verification.md: missing" "multiple violations"
expect_out "6 violation(s) in 3 task(s)" "multiple violations"

# --- board ---
new_case
task T-0001-a T-0001 "done" none
task T-0002-b T-0002 ready reviewer
task T-0003-c T-0003 in-progress reviewer
task T-0004-d T-0004 ready reviewer
edit T-0004-d 's/^title:.*/title: "Fix issue #12 with 100% \&  spaces"/'
mkdir "$D/T-0005-e"
run board "$D"
expect_code 0 "board"
# Sorted by lifecycle status, then id; broken records still listed, last.
want="ID       STATUS       ASSIGNEE   TITLE
T-0002   ready        worker     Title of T-0002-b
T-0004   ready        worker     Fix issue #12 with 100% &  spaces
T-0003   in-progress  worker     Title of T-0003-c
T-0001   done         worker     Title of T-0001-a
T-0005-e ?            ?          (no readable contract; run lint)"
if [ "$out" = "$want" ]; then ok; else not_ok "board lines and order"; fi

# --- usage and exit codes ---
run
expect_code 2 "no arguments"
expect_out "Usage: work-check" "no arguments"
for flag in -h --help; do
  run "$flag"
  expect_code 0 "$flag"
  expect_out "Usage: work-check" "$flag"
done
run frobnicate
expect_code 2 "unknown command"
expect_out "unknown command 'frobnicate'" "unknown command"
for cmd in lint board; do
  run "$cmd" "$TMP/nope"
  expect_code 2 "$cmd missing DIR"
  expect_out "no such directory" "$cmd missing DIR"
  run "$cmd" "$TMP" extra
  expect_code 2 "$cmd extra argument"
  : >"$TMP/file"
  run "$cmd" "$TMP/file"
  expect_code 2 "$cmd DIR is a file"
  expect_out "not a directory: '$TMP/file'" "$cmd DIR is a file"
done

case $(summary) in
  *"checks passed"*) ok ;;
  *) not_ok "summary must count checks, not tests" ;;
esac

# --- default DIR comes from the git repository root ---
export GIT_CEILING_DIRECTORIES="$TMP"
unset GIT_DIR GIT_WORK_TREE
new_case
repo=$D
git init -q "$repo"
D=$repo/work/tasks
task T-0001-a T-0001 bogus reviewer
mkdir "$repo/sub"
cd "$repo/sub" || exit 1
run lint
expect_code 1 "default DIR from subdirectory"
expect_out "invalid status 'bogus'" "default DIR from subdirectory"
run board
expect_out "Title of T-0001-a" "default DIR board"
expect_no_out "no such directory" "default DIR board"
new_case
cd "$D" || exit 1
run lint
expect_code 2 "outside a git repository"
expect_out "not inside a git repository" "outside a git repository"
cd "$TMP" || exit 1

# --- contract-diff ---
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
export GIT_AUTHOR_NAME=test GIT_AUTHOR_EMAIL=test@example.invalid
export GIT_COMMITTER_NAME=test GIT_COMMITTER_EMAIL=test@example.invalid

contract=work/tasks/T-0001-a/contract.md

# diff_case: fresh repo (cwd) whose tag 'base' holds one contract.
diff_case() {
  new_case
  repo=$D
  git init -q "$repo"
  cd "$repo" || exit 1
  D=$repo/work/tasks
  task T-0001-a T-0001 in-progress reviewer
  edit T-0001-a 's/^## Acceptance criteria$/## Acceptance criteria\
1. The tool works./'
  commit
  git tag base
}
commit() { git add -A && git commit -qm change; }
line_of() { awk -v want="$1" '$0 == want { print NR; exit }' "$contract"; }
# diff_fails LABEL MESSAGE: contract-diff against 'base' exits 1 with MESSAGE.
diff_fails() {
  run contract-diff base
  expect_code 1 "$1"
  expect_out "$2" "$1"
}

diff_case
run contract-diff base
expect_code 0 "unchanged contract"
edit T-0001-a 's/^status:.*/status: done/'
commit
run contract-diff base
expect_code 0 "status-only change"
expect_out "1 contract(s) unchanged" "status-only change"
mkdir sub && cd sub || exit 1
run contract-diff base
expect_code 0 "from a subdirectory"

diff_case
edit T-0001-a 's/^status:.*/status: done/'
edit T-0001-a 's/^1\. The tool works\./1. The tool mostly works./'
commit
diff_fails "criteria edit" "$contract:$(line_of '1. The tool mostly works.'): changed"

diff_case
edit T-0001-a 's/^1\. The tool works\./1. Anything goes./'
diff_fails "uncommitted edit" "$contract:$(line_of '1. Anything goes.'): changed"

diff_case
echo "status: waived" >>"$contract"
commit
diff_fails "status: line added in the body" "$contract:$(line_of 'status: waived'): changed"

diff_case
# shellcheck disable=SC2016 # '$d' is a sed address (delete last line)
edit T-0001-a '$d'
commit
diff_fails "last line removed" "$contract:$(($(awk 'END { print NR }' "$contract") + 1)): changed"

# Byte-level changes that line-based tools can hide.
strip_final_lf() { awk 'NR > 1 { printf "\n" } { printf "%s", $0 }' "$contract" >nolf && mv nolf "$contract"; }

diff_case
last=$(awk 'END { print NR }' "$contract")
strip_final_lf
commit
diff_fails "final newline removed" "$contract:$last: changed"
git tag -f base >/dev/null
run contract-diff base
expect_code 0 "unchanged contract without final newline"
echo >>"$contract"
diff_fails "final newline added" "$contract:$last: changed"

diff_case
line=$(line_of '1. The tool works.')
edit T-0001-a "/^1\\. /s/\$/$(printf '\r')/"
diff_fails "CR added to a non-status line" "$contract:$line: changed"

diff_case
edit T-0001-a '/^1\. /s/$/ /'
diff_fails "trailing whitespace on a non-status line" "$contract:$line: changed"

diff_case
{ cat "$contract"; printf 'a\0b\n'; } >nul && mv nul "$contract"
diff_fails "NUL byte added" "$contract: contains a NUL byte"

diff_case
awk '$0 == "1. The tool works." { printf "%s%chidden\n", $0, 0; next } { print }' "$contract" >nul && mv nul "$contract"
diff_fails "text hidden after a NUL byte" "$contract: contains a NUL byte"

diff_case
D=$repo/work/tasks
task T-0002-b T-0002 ready reviewer
commit
run contract-diff base
expect_code 0 "new contract"

diff_case
git rm -qr work/tasks/T-0001-a
commit
diff_fails "deleted contract" "$contract:1: deleted"

diff_case
git mv work/tasks/T-0001-a work/tasks/T-0001-renamed
commit
diff_fails "renamed task directory" "$contract:1: deleted"

diff_case
cp "$contract" copy.md
rm "$contract"
ln -s ../../../copy.md "$contract"
commit
diff_fails "contract replaced by symlink" "$contract:1: replaced by a symlink"

diff_case
edit T-0001-a 's/^title:.*/title: Other/'
D=$repo/work/tasks
task T-0002-b T-0002 ready reviewer
commit
git tag -f base >/dev/null
edit T-0001-a 's/^objective:.*/objective: INIT-999/'
edit T-0002-b 's/^objective:.*/objective: INIT-999/'
run contract-diff base
expect_code 1 "two changed contracts"
expect_out "$contract:5: changed" "two changed contracts"
expect_out "work/tasks/T-0002-b/contract.md:5: changed" "two changed contracts"

run contract-diff no-such-ref
expect_code 2 "unknown BASE_REF"
expect_out "not a commit: 'no-such-ref'" "unknown BASE_REF"
run contract-diff
expect_code 2 "contract-diff without BASE_REF"
run contract-diff base extra
expect_code 2 "contract-diff extra argument"
cd "$TMP" || exit 1
new_case
cd "$D" || exit 1
run contract-diff base
expect_code 2 "contract-diff outside a git repository"
cd "$TMP" || exit 1

summary
[ "$failed" -eq 0 ]
