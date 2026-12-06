"""Runs many copies of one Rust test binary at once, to catch races between test processes.

Every test process builds and loads the test core (`gth_test_support::testcore_path()`), so
copies of a test binary started together exercise that path concurrently (docs/testing.md,
"Parallel test processes"). A copy fails if it exits non-zero or outlives `--timeout`.

    uv run python scripts/stress-testcore.py -p gth-core --test testcore --copies 20 --rounds 3

Exits 0 only when every copy of every round passed.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_binary(package: str, test: str) -> tuple[Path, Path]:
    """Builds the test binary and returns it with its package's directory."""
    cargo = os.environ.get("CARGO", "cargo")
    out = subprocess.run(
        [
            cargo,
            "test",
            "--locked",
            "--no-run",
            "--message-format=json",
            "-p",
            package,
            "--test",
            test,
        ],
        cwd=ROOT,
        check=True,
        stdout=subprocess.PIPE,
        text=True,
    ).stdout
    for line in out.splitlines():
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            continue
        target = message.get("target", {})
        if (
            message.get("reason") == "compiler-artifact"
            and target.get("name") == test
            and message.get("executable")
        ):
            return Path(message["executable"]), Path(message["manifest_path"]).parent
    sys.exit(f"cargo built no test binary {test!r} in {package}")


def run_round(
    binary: Path, package_dir: Path, copies: int, timeout: float, args: list[str], logs: Path
) -> int:
    env = dict(os.environ, CARGO_MANIFEST_DIR=str(package_dir))
    procs = []
    for i in range(copies):
        log = (logs / f"copy-{i}.log").open("w")
        procs.append(
            (
                i,
                log,
                subprocess.Popen([binary, *args], cwd=package_dir, env=env, stdout=log, stderr=log),
            )
        )
    deadline = time.monotonic() + timeout
    failures = 0
    for i, log, proc in procs:
        try:
            status = proc.wait(timeout=max(0.0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
            status = "hung"
        log.close()
        if status != 0:
            failures += 1
            text = (logs / f"copy-{i}.log").read_text(errors="replace")
            lines = [
                ln
                for ln in text.splitlines()
                if "panicked" in ln or "Error" in ln or "FAILED" in ln
            ]
            print(f"  copy {i}: {status}: {lines[:3]}")
    return failures


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("-p", "--package", required=True)
    parser.add_argument("--test", required=True, help="the integration test's name, e.g. testcore")
    parser.add_argument("--copies", type=int, default=20)
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--timeout", type=float, default=300.0, help="seconds per round")
    parser.add_argument("args", nargs="*", help="passed to the test binary (after --)")
    opts = parser.parse_args()

    binary, package_dir = test_binary(opts.package, opts.test)
    failed = 0
    with tempfile.TemporaryDirectory(prefix="gth-stress-") as tmp:
        for round_ in range(opts.rounds):
            logs = Path(tmp) / f"round-{round_}"
            logs.mkdir()
            start = time.monotonic()
            failures = run_round(binary, package_dir, opts.copies, opts.timeout, opts.args, logs)
            seconds = time.monotonic() - start
            print(f"round {round_ + 1}: {failures} of {opts.copies} failed ({seconds:.1f} s)")
            failed += failures
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
