#!/usr/bin/env bash
# Tests scripts/check-mac.sh's driver and .githooks/pre-push in scratch repositories, with a stub
# (GTH_CHECK_MAC_STUB) for the parts, so it runs anywhere and builds nothing: which commits a
# push checks, which parts (tv.yml's paths: and tags:), the pass records, the lock, tags,
# deletions and commits without the script. Usage: scripts/test-check-mac.sh
set -uo pipefail
here=$(cd "$(dirname "$0")/.." && pwd)
tmp=$(mktemp -d "${TMPDIR:-/tmp}/test-check-mac.XXXXXX")
holder=""
cleanup() {
    [ -z "$holder" ] || kill "$holder" 2> /dev/null || true
    rm -rf "$tmp"
}
trap cleanup EXIT

# The scratch repositories are this test's own, whatever runs it (a hook sets GIT_DIR).
while IFS= read -r var; do unset "$var"; done < <(env | sed -n 's/^\(GIT_[A-Z_]*\)=.*/\1/p')
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1

# The stub logs "<part> <subject>" and fails where the commit has a file fail-<part>.
export CHECK_LOG=$tmp/log GTH_CHECK_MAC_STUB=$tmp/stub
cat > "$tmp/stub" << 'STUB'
#!/bin/sh
echo "$1 $(git log -1 --format=%s)" >> "$CHECK_LOG"
[ ! -e "fail-$1" ]
STUB
chmod +x "$tmp/stub"

failures=0
fail() {
    echo "FAIL: $*" >&2
    sed 's/^/    /' "$tmp/out" >&2
    failures=$((failures + 1))
}

# matches <text> <glob pattern>
matches() {
    # shellcheck disable=SC2254  # the pattern is a glob
    case "$1" in $2) return 0 ;; esac
    return 1
}

# expect <name> <ok|refused> <the stub's log, a glob pattern> <command...>
expect() {
    local name=$1 want=$2 want_log=$3 got=ok
    shift 3
    : > "$CHECK_LOG"
    "$@" > "$tmp/out" 2>&1 || got=refused
    if [ "$got" != "$want" ]; then
        fail "$name: $got, expected $want"
    elif ! matches "$(cat "$CHECK_LOG")" "$want_log"; then
        fail "$name: checked [$(tr '\n' ';' < "$CHECK_LOG")], expected [$(echo "$want_log" | tr '\n' ';')]"
    else
        echo "ok: $name"
    fi
}

# change <path> <subject>: a commit that changes one file.
change() {
    mkdir -p "$(dirname "$1")"
    echo "$2" >> "$1"
    git add -A && git commit -qm "$2"
}

# A repository with the real script, hook and workflows, its remote, and a clone using the hook.
mkdir "$tmp/src"
cd "$tmp/src" || exit 1
git init -q -b main
mkdir -p scripts .githooks .github/workflows
cp "$here/scripts/check-mac.sh" scripts/
cp "$here/.githooks/pre-push" .githooks/
cp "$here/.github/workflows/ci.yml" "$here/.github/workflows/tv.yml" .github/workflows/
{
    git add -A &&
        git -c user.name=test -c user.email=test@example.invalid commit -qm initial &&
        git init -q --bare -b main "$tmp/remote.git" &&
        git push -q "$tmp/remote.git" main &&
        git clone -q "$tmp/remote.git" "$tmp/work" &&
        cd "$tmp/work" &&
        git config user.name test &&
        git config user.email test@example.invalid &&
        git config core.hooksPath .githooks
} || {
    echo "test-check-mac: couldn't set up the scratch repositories" >&2
    exit 1
}

git switch -q -c b1
change docs/a.md "docs only"
expect "a docs commit runs ci only" ok "ci docs only" git push -q origin b1

change python/gtharness/receive/x.py "receiver"
expect "a path after a comment in paths: runs tv" ok "ci receiver
tv receiver" git push -q origin b1

change crates/gth-py/src/x.rs "gth-py"
expect "an excluded path (!crates/gth-py/**) doesn't run tv" ok "ci gth-py" git push -q origin b1

change crates/gth-core/src/x.rs "gth-core"
expect "an included crate runs tv" ok "ci gth-core
tv gth-core" git push -q origin b1

# A blank line and a comment inside paths:, before its last items.
awk '/# The upload.s other side\./ { print ""; print "      # A comment."; print "" } { print }' \
    .github/workflows/tv.yml > "$tmp/tv.yml" && mv "$tmp/tv.yml" .github/workflows/tv.yml
grep -q '# A comment.' .github/workflows/tv.yml || fail "tv.yml wasn't edited"
git commit -qam "tv.yml spaced"
expect "a change to tv.yml runs tv" ok "ci tv.yml spaced
tv tv.yml spaced" git push -q origin b1
change tests/upload_join.py "join"
expect "a path after a blank line in paths: runs tv" ok "ci join
tv join" git push -q origin b1

pushed=$(git rev-parse HEAD)
change docs/b.md "first"
touch fail-ci
git add fail-ci && git commit -qm "second, failing"
change docs/c.md "third"
expect "a failing commit in the middle refuses the push, after checking the ones before" refused \
    "ci first
ci second, failing" git push -q origin b1
[ "$(git rev-parse origin/b1)" = "$pushed" ] || fail "the refused push moved origin/b1"
[ "$(git ls-remote origin refs/heads/b1 | cut -f1)" = "$pushed" ] || fail "the remote's b1 moved"
git reset -q --hard "$pushed"

git commit -q --amend -m "join, amended"
expect "an amended commit with a tree that passed is not checked again" ok "" \
    git push -q --force origin b1

git switch -q -c b2 main
touch fail-tv
git add fail-tv && change crates/gth-core/src/y.rs "core, failing tv"
git switch -q -c b3 main
change docs/d.md "b3 docs"
# Git decides which of the two the hook sees first; b3 passes, so it may be checked or not.
expect "two branches, one failing tv, refuse the push" refused "*ci core, failing tv
tv core, failing tv" git push -q origin b3 b2
git ls-remote --exit-code origin refs/heads/b2 refs/heads/b3 > /dev/null && fail "a branch reached the remote"

git switch -q --detach main
change docs/e.md "tagged"
git tag other-1
expect "a tag tv.yml doesn't run on checks ci only" ok "ci tagged" git push -q origin other-1
git tag gth-tv-v1
expect "a gth-tv-v tag runs tv, whatever the paths" ok "tv tagged" git push -q origin gth-tv-v1
git switch -q b2
git tag -a -m "an annotated tag" gth-tv-v2
expect "an annotated tag on a commit failing tv is refused" refused "tv core, failing tv" \
    git push -q origin gth-tv-v2

expect "deleting a branch checks nothing" ok "" git push -q origin --delete b1

# until <seconds> <command...>: waits for a condition, failing after the given time.
until_() {
    local tries=$(($1 * 10))
    shift
    while ! "$@"; do
        tries=$((tries - 1))
        [ "$tries" -gt 0 ] || return 1
        sleep 0.1
    done
}

# Another check holds the lock until told to let go: a push whose trees all passed doesn't
# wait; another waits, and goes on once the lock is free.
perl -MFcntl=:flock -e 'open(F, ">", $ARGV[0]) or die; flock(F, LOCK_EX) or die;
    open(H, ">", $ARGV[1]); close(H); sleep 0.1 until -e $ARGV[2]' \
    .git/gth-mac-checks/lock "$tmp/held" "$tmp/release" &
holder=$!
until_ 30 test -e "$tmp/held" || fail "the lock holder didn't start"
git switch -q b3
git reset -q --hard origin/main
change docs/a.md "docs only"
expect "a commit whose tree passed doesn't wait for the lock" ok "" git push -q origin b3
grep -q waiting "$tmp/out" && fail "it waited for the lock"
change docs/f.md "after the lock"
: > "$CHECK_LOG"
git push -q origin b3 > "$tmp/out" 2>&1 &
pusher=$!
until_ 60 grep -q 'waiting for another check' "$tmp/out" || fail "it didn't wait for the lock"
[ -s "$CHECK_LOG" ] && fail "it checked while another check held the lock"
touch "$tmp/release"
if wait "$pusher" && [ "$(cat "$CHECK_LOG")" = "ci after the lock" ]; then
    echo "ok: a commit to check waits for the lock, then is checked"
else
    fail "a commit to check waits for the lock: checked [$(tr '\n' ';' < "$CHECK_LOG")]"
fi
wait "$holder" 2> /dev/null
holder=""

# Pushing to a remote by its path updates no remote-tracking branch: what the remote has is
# left out by the remote's own sha. The records are cleared, so a commit checked again shows.
git switch -q -c b4 main
change docs/g.md "by path, first"
expect "a push by path checks the new commit" ok "ci by path, first" git push -q "$tmp/remote.git" b4
rm -f .git/gth-mac-checks/passed/*
change docs/h.md "by path, second"
expect "a push by path doesn't check what the remote's branch has" ok "ci by path, second" \
    git push -q "$tmp/remote.git" b4

# Commits without the script, checked by the driver itself (the hook refuses before: its own
# checkout has no script then).
git switch -q --detach main
git rm -q scripts/check-mac.sh && git commit -qm "no script"
expect "a commit without the script whose workflows don't run macOS is refused" refused "" \
    "$here/scripts/check-mac.sh" HEAD
expect "the hook refuses when its checkout has no script" refused "" \
    git push -q origin HEAD:refs/heads/no-script
sed 's/^\( *\)os: >-$/\1os: [ubuntu-latest, macos-latest, windows-latest]/' \
    .github/workflows/ci.yml > "$tmp/ci.yml" && mv "$tmp/ci.yml" .github/workflows/ci.yml
grep -q 'os: \[ubuntu-latest, macos-latest, windows-latest\]' .github/workflows/ci.yml ||
    fail "ci.yml wasn't edited"
git commit -qam "old matrix"
expect "a commit from before the script (old matrix) is left to GitHub" ok "" \
    "$here/scripts/check-mac.sh" HEAD
grep -q predates "$tmp/out" || fail "no 'predates' message"

if [ "$failures" -gt 0 ]; then
    echo "test-check-mac: $failures failed" >&2
    exit 1
fi
echo "test-check-mac: all passed"
