#!/usr/bin/env bash
# The macOS checks, run on this Mac instead of GitHub's macOS runners (docs/development.md,
# "Mac checks"): what ci.yml's macos-latest job runs (part `ci`) and what tv.yml's
# `tv macos-latest` and `upload join` jobs run (part `tv`), with the workflows' own commands.
# The pre-push hook (.githooks/pre-push) runs it for each pushed commit.
#
#   scripts/check-mac.sh [--base <commit> | --tag <name>] [<commit>]   check a commit (HEAD)
#   scripts/check-mac.sh --part ci|tv                                  one part, this checkout
#
# A commit is checked in a checkout of its own, kept between runs with its build directory, in
# <git common dir>/gth-mac-checks/: worktree/ (a detached worktree), passed/ (one empty file per
# tree and part that passed, so the same tree is never checked twice) and lock (one check at a
# time; the next waits). The commit's own copy of this script runs the parts, so its commands
# match its own workflows. A commit without one predates the hook if its ci.yml still runs
# macOS on every push, and is left to GitHub; any other commit without one fails.
#
# Part `ci` always runs, as ci.yml runs on every push. Part `tv` runs where tv.yml would: with
# --base, if a file its `paths:` names changed between <base> and the commit; with --tag (GitHub
# ignores `paths:` for tags), if the tag matches its `tags:`; for a commit given alone, always.
#
# Needs rustup, and uv at the version the workflows pin: on PATH, or GTH_UV=<path to uv>. Part
# `tv` runs the player's GPU tests on the Mac's GPU. The parts run without the caller's GTH_*,
# cargo target and Python variables and without the user's config (so with no ROMs), as on a
# runner. Exit status: 0 if every part passed or had passed, 1 if one failed, 2 if it couldn't
# run. scripts/test-check-mac.sh tests the driver and the hook, with GTH_CHECK_MAC_STUB=<command>
# run (as `<command> <part>`, in the commit's checkout) instead of the parts, on any system.
set -euo pipefail

# Free disk to keep after a build, what a build from nothing writes (about 3.9 GB) and at most
# what one on top of an existing build adds, and the size at which the build directory is
# started afresh.
margin_gb=3
first_build_gb=4
next_build_gb=1
max_target_gb=10

die() {
    echo "check-mac: $*" >&2
    exit 2
}

# A command the script runs must still be in its workflow, word for word (whitespace runs, and
# so folded `>-` lines, compare as one space). This catches a step changed or removed there, not
# one added there or a changed `if:` or `env:`: those are copied here by hand.
step() {
    local workflow=$1
    shift
    local text
    text=$(tr -s ' \n' '  ' < "$root/.github/workflows/$workflow")
    case "$text" in
        *"$*"*) ;;
        *) die "$workflow no longer runs \`$*\`: update scripts/check-mac.sh to match it" ;;
    esac
    echo "==> [$workflow] $*"
    "$@"
}

# The uv the workflows pin, as on the runners.
check_uv() {
    local want have
    want=$(sed -n 's/^ *version: "\([0-9.]*\)".*/\1/p' "$root/.github/workflows/ci.yml" | head -1)
    [ -n "$want" ] || die "ci.yml pins no uv version"
    command -v uv > /dev/null || die "uv isn't on PATH: put uv $want there, or set GTH_UV=<path to uv>"
    have=$(uv --version | cut -d' ' -f2)
    [ "$have" = "$want" ] || die "uv is $have; the workflows pin $want"
}

# ci.yml, job `check`, on macos-latest: its steps in order (the Linux packages step is Linux's).
part_ci() (
    export PYO3_BUILD_EXTENSION_MODULE=1
    step ci.yml rustup toolchain install
    step ci.yml uv sync --locked
    step ci.yml scripts/test-check-glibc.sh
    step ci.yml scripts/test-check-mac.sh
    step ci.yml cargo fmt --all --check
    step ci.yml uv run --locked cargo clippy --workspace --all-targets --locked -- -D warnings
    step ci.yml uv run --locked cargo test --workspace --locked
    step ci.yml uv run --locked python scripts/stress-testcore.py -p gth-android \
        --test testcore --copies 20 --rounds 2 --timeout 300
    step ci.yml uv run --locked maturin develop --uv --locked
    step ci.yml uv run --locked ruff check
    step ci.yml uv run --locked ruff format --check
    step ci.yml uv run --locked pytest
)

# tv.yml, job `check` on macos-latest (the program-in-a-window step is Windows'), then job
# `upload-join`.
part_tv() (
    (
        cd crates/gth-tv
        step tv.yml rustup toolchain install
        step tv.yml uv run --no-project --python 3.12 python ../../scripts/check-tv-lock.py
        step tv.yml cargo fmt --check
        step tv.yml cargo clippy --all-targets --locked -- -D warnings
        export GTH_TV_REQUIRE_GPU=1
        step tv.yml cargo test --locked
    )
    step tv.yml rustup toolchain install
    step tv.yml uv sync --locked
    step tv.yml uv run --locked maturin develop --uv --locked
    step tv.yml scripts/upload-join.sh --tv
)

if [ "${1:-}" = --part ]; then
    [ $# -eq 2 ] || die "usage: $0 --part ci|tv"
    [ "$(uname -s)" = Darwin ] || die "runs on macOS only"
    root=$(cd "$(dirname "$0")/.." && pwd)
    cd "$root"
    if [ -n "${GTH_UV:-}" ]; then
        if [ ! -x "$GTH_UV" ] || [ "$(basename "$GTH_UV")" != uv ]; then
            die "GTH_UV=$GTH_UV isn't a uv executable"
        fi
        # `maturin develop --uv` runs a bare `uv`.
        PATH=$(cd "$(dirname "$GTH_UV")" && pwd):$PATH
    fi
    # What a runner doesn't have: the caller's GTH_* (ROM and core directories among them),
    # cargo target and flags, Python environment, and user config (its rom_dir).
    while IFS= read -r var; do unset "$var"; done < <(env | sed -n 's/^\(GTH_[A-Z0-9_]*\)=.*/\1/p')
    unset CARGO_TARGET_DIR CARGO_BUILD_TARGET_DIR CARGO_BUILD_TARGET RUSTFLAGS RUSTDOCFLAGS \
        CARGO_ENCODED_RUSTFLAGS CARGO_BUILD_RUSTFLAGS RUSTC_WRAPPER VIRTUAL_ENV PYTHONPATH \
        PYTHONHOME UV_PROJECT_ENVIRONMENT
    config=$(mktemp -d "${TMPDIR:-/tmp}/gth-check-mac.XXXXXX")
    trap 'rm -rf "$config"' EXIT
    export GTH_CONFIG=$config/config.toml  # no such file
    check_uv
    export CARGO_TERM_COLOR=always  # both workflows' env
    case "$2" in
        ci) part_ci ;;
        tv) part_tv ;;
        *) die "no part $2 (ci or tv)" ;;
    esac
    exit
fi

stub=${GTH_CHECK_MAC_STUB:-}
[ -n "$stub" ] || [ "$(uname -s)" = Darwin ] || die "runs on macOS only"

usage="usage: $0 [--base <commit> | --tag <name>] [<commit>]"
base="" tag=""
case "${1:-}" in
    --base | --tag)
        [ $# -ge 2 ] || die "$usage"
        if [ "$1" = --base ]; then base=$2; else tag=$2; fi
        shift 2
        ;;
esac
[ $# -le 1 ] || die "$usage"

# A hook runs with GIT_DIR and friends set; the checks run git in other repositories (tests
# make scratch ones), so they are cleared once the repository is known.
common=$(git rev-parse --path-format=absolute --git-common-dir)
commit=$(git rev-parse --verify --quiet "${1:-HEAD}^{commit}") || die "no commit ${1:-HEAD}"
if [ -n "$base" ]; then
    base=$(git rev-parse --verify --quiet "$base^{commit}") || die "no commit $base"
fi
while IFS= read -r var; do unset "$var"; done < <(env | sed -n 's/^\(GIT_[A-Z_]*\)=.*/\1/p')
git() { command git --git-dir="$common" "$@"; }

tree=$(git rev-parse "$commit^{tree}")
short=$(git rev-parse --short "$commit")
state=$common/gth-mac-checks
work=$state/worktree
mkdir -p "$state/passed"

if ! git cat-file -e "$commit:scripts/check-mac.sh" 2> /dev/null; then
    # Before this script, ci.yml ran every OS on every push, with this literal matrix.
    if git show "$commit:.github/workflows/ci.yml" 2> /dev/null |
        grep -qE '^ +os: \[ubuntu-latest, macos-latest, windows-latest\]'; then
        echo "check-mac: $short predates check-mac.sh; its own workflows run macOS on GitHub"
        exit 0
    fi
    echo "check-mac: $short has no scripts/check-mac.sh, and its workflows don't run macOS" \
        "on a push: nothing would check it there" >&2
    exit 1
fi

# The items of tv.yml's on.push.<key>, a block list (blank lines and comments allowed inside)
# or a flow list, unquoted.
tv_list() {
    git show "$commit:.github/workflows/tv.yml" | awk -v key="$1" -v q="'" '
        function emit(s) {
            sub(/^[ \t]+/, "", s); sub(/[ \t]+$/, "", s); gsub(/"/, "", s); gsub(q, "", s)
            if (s != "") print s
        }
        !inside && $0 ~ "^    " key ":" {
            rest = $0; sub("^    " key ":[ \t]*", "", rest); sub(/[ \t]+#.*$/, "", rest)
            if (rest ~ /^\[/) {
                gsub(/[][]/, "", rest); n = split(rest, items, ",")
                for (i = 1; i <= n; i++) emit(items[i])
                exit
            }
            inside = 1; next
        }
        inside && /^[ \t]*(#.*)?$/ { next }
        inside && /^      - / { s = $0; sub(/^      - /, "", s); sub(/[ \t]+#.*$/, "", s); emit(s); next }
        inside { exit }'
}

parts=(ci)
if [ -n "$tag" ]; then
    patterns=()
    while IFS= read -r pattern; do patterns+=("$pattern"); done < <(tv_list tags)
    [ ${#patterns[@]} -gt 0 ] || die "found no tags: in the commit's tv.yml"
    for pattern in "${patterns[@]}"; do
        # shellcheck disable=SC2254  # the pattern is a glob
        case "$tag" in $pattern) parts+=(tv) && break ;; esac
    done
elif [ -n "$base" ]; then
    # GitHub's `!` patterns only narrow the ones before them in tv.yml, which is what git's
    # exclude pathspecs do.
    specs=()
    while IFS= read -r pattern; do
        case "$pattern" in
            '!'*) specs+=(":(glob,exclude)${pattern#!}") ;;
            *) specs+=(":(glob)$pattern") ;;
        esac
    done < <(tv_list paths)
    [ ${#specs[@]} -gt 0 ] || die "found no paths: in the commit's tv.yml"
    if ! git diff --quiet "$base" "$commit" -- "${specs[@]}"; then
        parts+=(tv)
    fi
else
    parts+=(tv)
fi

# The parts not yet passed for this tree (and quietly, the second time).
pending() {
    todo=()
    for part in "${parts[@]}"; do
        if [ -e "$state/passed/$tree.$part" ]; then
            [ "$1" = quiet ] || echo "check-mac: $short: $part passed before (tree $tree)"
        else
            todo+=("$part")
        fi
    done
    [ ${#todo[@]} -gt 0 ]
}
pending say || exit 0

# One check at a time, as they share the checkout: an flock on fd 9 (perl's, as macOS has no
# flock(1)), which the kernel releases when this script ends, however it ends. Every command
# after it runs without fd 9, so nothing it leaves behind (a daemon) holds it.
exec 9> "$state/lock"
lock() { perl -MFcntl=:flock -e 'open(my $f, ">&=", 9) or die "fd 9: $!"; flock($f, $ARGV[0]) or exit 1' "$1"; }
if ! lock $((2 | 4)); then  # LOCK_EX | LOCK_NB
    echo "check-mac: $short: waiting for another check to finish"
    lock 2 || die "can't lock $state/lock"
fi
pending quiet || exit 0

# (A stub builds nothing.)
free_gb() { echo $(($(df -Pk "$state" | awk 'NR == 2 { print $4 }') / 1048576)); }
if [ -z "$stub" ]; then
    if [ -d "$work/target" ] &&
        [ $(($(du -sk "$work/target" | cut -f1) / 1048576)) -ge $max_target_gb ]; then
        echo "check-mac: the build directory has reached $max_target_gb GB: starting it afresh"
        rm -rf "$work/target"
    fi
    need=$((margin_gb + next_build_gb))
    [ -d "$work/target" ] || need=$((margin_gb + first_build_gb))
    free=$(free_gb)
    [ "$free" -ge $need ] || die "only $free GB free; the checks need $need GB to build and keep $margin_gb GB"
fi

run_part() {
    if [ -n "$stub" ]; then
        (cd "$work" && exec "$stub" "$1")
    else
        "$work/scripts/check-mac.sh" --part "$1"
    fi
}

if [ ! -e "$work/.git" ]; then
    git worktree prune 9>&-
    git worktree add --detach "$work" "$commit" > /dev/null 9>&-
fi
command git -C "$work" checkout --quiet --detach --force "$commit" 9>&-
command git -C "$work" clean -ffdxq -e /target/ -e /.venv/ 9>&-

for part in "${todo[@]}"; do
    echo "check-mac: $short: running $part"
    if ! run_part "$part" 9>&-; then
        echo "check-mac: $short: $part FAILED" >&2
        exit 1
    fi
    touch "$state/passed/$tree.$part"
    echo "check-mac: $short: $part passed"
done
