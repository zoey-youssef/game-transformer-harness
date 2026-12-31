#!/usr/bin/env bash
# Builds the phone's app from main and publishes it to the releases folder that `gth receive
# serve --releases-dir` offers the phone (docs/android.md, "Publishing an update").
#
#   scripts/publish-app.sh <MAJOR.MINOR.PATCH> <releases-dir> [gradle arguments...]
#
# The checkout must be clean and at a commit of origin/main: what the phone runs is then a
# build anyone can make again, and its cores.lock and game settings are ones the receiver
# finds in main's history. Every core that a game needs must have a phone build pinned there. Needs JAVA_HOME (a JDK 21), ANDROID_HOME and ANDROID_NDK_HOME, the
# Python env, and the signing key's path: gth.debugKeystore in ~/.gradle/gradle.properties or
# -Pgth.debugKeystore=PATH as a Gradle argument. Only Gradle reads the key. `gth receive
# publish` then refuses a version that isn't above the published ones, or another signer.
set -euo pipefail

if [ $# -lt 2 ]; then
    echo "usage: $0 <MAJOR.MINOR.PATCH> <releases-dir> [gradle arguments...]" >&2
    exit 2
fi
version=$1
mkdir -p "$2"
releases=$(cd "$2" && pwd)
shift 2
cd "$(dirname "$0")/.."

if [ -n "$(git status --porcelain)" ]; then
    echo "publish-app: the checkout has changes or untracked files" >&2
    exit 1
fi
git fetch --quiet origin main
commit=$(git rev-parse HEAD)
if ! git merge-base --is-ancestor "$commit" origin/main; then
    echo "publish-app: $commit isn't on origin/main" >&2
    exit 1
fi

cores=android/app/build/phone-cores
# Refuses while a game's core has no phone build pinned: without it, the app would lose the game.
uv run --locked gth cores fetch "$cores" --target aarch64-linux-android --for-games games
(cd android && ./gradlew assembleDebug "-Pgth.versionName=$version" \
    "-Pgth.coresDir=$PWD/app/build/phone-cores/cores/aarch64-linux-android" "$@")
uv run --locked gth receive publish android/app/build/outputs/apk/debug/app-debug.apk \
    --releases-dir "$releases" --commit "$commit"
