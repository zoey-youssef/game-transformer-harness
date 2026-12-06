#!/usr/bin/env bash
# The upload join test (docs/upload.md, "Testing the join"): the app's real upload client
# (UploadJoinTest.kt, on the JVM) against the real receiver (tests/upload_join.py) over
# loopback HTTPS, until the receiver answers `verified`. The receiver is stopped with SIGTERM
# (`uv run` passes that on, not SIGINT).
#
#   scripts/upload-join.sh [gradle arguments...]
#
# Needs what pytest needs (`uv sync`, `maturin develop`; docs/development.md) and what the
# Gradle build needs (JAVA_HOME at a JDK 21, ANDROID_HOME). Gradle arguments are passed on,
# e.g. `--no-daemon -Pgth.native=skip`. Exit status: 0 only if Gradle passed and its JUnit
# report shows the join test ran (not skipped: it skips without GTH_UPLOAD_JOIN), else 1.
set -euo pipefail

root=$(cd "$(dirname "$0")/.." && pwd)
work=$(mktemp -d "${TMPDIR:-/tmp}/gth-upload-join.XXXXXX")
receiver=""
cleanup() {
    if [ -n "$receiver" ] && kill -0 "$receiver" 2>/dev/null; then
        kill -TERM "$receiver" 2>/dev/null || true
        wait "$receiver" 2>/dev/null || true
    fi
    rm -rf "$work"
}
trap cleanup EXIT

# The receiver builds the test core and records first: wait for its ready file, or its end.
(cd "$root" && exec uv run --locked python -u tests/upload_join.py "$work/join") &
receiver=$!
for _ in $(seq 600); do
    [ -f "$work/join/ready.json" ] && break
    if ! kill -0 "$receiver" 2>/dev/null; then
        wait "$receiver" || true
        echo "upload-join: the receiver exited before it was ready" >&2
        exit 1
    fi
    sleep 0.5
done
if [ ! -f "$work/join/ready.json" ]; then
    echo "upload-join: the receiver wasn't ready in 5 minutes" >&2
    exit 1
fi

# --rerun: the test's input is the receiver, which Gradle doesn't see, so it is never
# up to date.
cd "$root/android"
report=app/build/test-results/testDebugUnitTest
report=$report/TEST-io.github.zoeyyoussef.gth.upload.UploadJoinTest.xml
rm -f "$report"
GTH_UPLOAD_JOIN="$work/join" ./gradlew "$@" testDebugUnitTest \
    --tests 'io.github.zoeyyoussef.gth.upload.UploadJoinTest' --rerun

# A skipped test passes Gradle too: if the variable stops reaching the test JVM, say so.
counts='tests="1" skipped="0" failures="0" errors="0"'
if [ ! -f "$report" ] || ! grep -q "$counts" "$report"; then
    echo "upload-join: the join test didn't run and pass; want $counts in $report:" >&2
    grep -o '<testsuite [^>]*>' "$report" >&2 || true
    exit 1
fi
echo "upload-join: the join test ran and passed"
