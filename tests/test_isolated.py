"""`gtharness._isolated`: calls in a spawned process of their own (no core needed).

Targets are stdlib callables or tests/isolated_targets.py's: a spawned child can't import
this test module."""

from __future__ import annotations

import multiprocessing.connection
import operator
import os
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

import isolated_targets
from gtharness import _isolated
from gtharness._isolated import (
    ChildError,
    Isolated,
    IsolatedTimeout,
    ProcessDied,
    RemoteTraceback,
    describe_error,
    kill_all,
    run,
)

posix_only = pytest.mark.skipif(not hasattr(os, "killpg"), reason="process groups are POSIX")


def test_run_returns_the_value_from_another_process():
    assert run(operator.add, 2, 3, daemon=False) == 5
    assert run(os.getpid, daemon=False) != os.getpid()


@posix_only
def test_the_child_leads_a_process_group_of_its_own():
    pid, group = run(isolated_targets.pid_and_group, daemon=False)
    assert group == pid != os.getpgid(0)


def test_the_childs_exception_is_raised_with_its_traceback():
    with pytest.raises(ValueError, match="invalid literal") as raised:
        run(int, "broken", daemon=True)
    assert isinstance(raised.value.__cause__, RemoteTraceback)
    assert "Traceback" in str(raised.value.__cause__)


def test_an_exception_that_doesnt_unpickle_keeps_its_type_message_and_traceback():
    with pytest.raises(ChildError) as raised:
        run(isolated_targets.raise_two_arg, daemon=False)
    assert describe_error(raised.value) == "TwoArgError: policy and broke"
    assert "raise_two_arg" in str(raised.value.__cause__)


def test_an_exception_that_doesnt_pickle_keeps_its_type_message_and_traceback():
    with pytest.raises(ChildError) as raised:
        run(isolated_targets.raise_unpicklable, daemon=False)
    assert describe_error(raised.value) == "Unpicklable: held a lambda"
    assert "raise_unpicklable" in str(raised.value.__cause__)


def test_a_result_that_doesnt_pickle_is_an_error():
    with pytest.raises(ChildError, match=r"^the result doesn't pickle: "):
        run(threading.Lock, daemon=False)


def test_sys_exit_keeps_its_message_and_isnt_raised_as_system_exit():
    with pytest.raises(ChildError) as raised:
        run(isolated_targets.exit_with, "the policy gave up", daemon=False)
    assert describe_error(raised.value) == "SystemExit: the policy gave up"


def test_a_keyboard_interrupt_in_the_child_ends_its_process():
    with pytest.raises(ProcessDied, match=r"^its process exited with code 1$"):
        run(isolated_targets.interrupt, daemon=False)


def test_a_process_that_dies_raises_process_died_with_its_exit_code():
    with pytest.raises(ProcessDied, match=r"^its process exited with code 3$") as raised:
        run(os._exit, 3, daemon=False)
    assert raised.value.exitcode == 3


@posix_only
def test_a_process_that_dies_is_seen_even_while_its_pipe_stays_open():
    with pytest.raises(ProcessDied, match=r"code 3$"):
        run(isolated_targets.leave_the_pipe_open_and_exit, 3, daemon=False, timeout=30)


class _EndedPipe:
    """A pipe whose writer is gone, as Windows reports it: poll raises BrokenPipeError (or,
    with ``readable``, says there is something to read) and recv raises it too."""

    def __init__(self, connection: Any, *, readable: bool) -> None:
        self._connection, self._readable = connection, readable

    def fileno(self) -> int:
        return self._connection.fileno()

    def poll(self, timeout: float = 0.0) -> bool:
        if self._readable:
            return True
        raise BrokenPipeError(109, "The pipe has been ended")

    def recv(self) -> Any:
        raise BrokenPipeError(109, "The pipe has been ended")

    def close(self) -> None:
        self._connection.close()


@pytest.mark.parametrize("readable", [False, True])
def test_a_pipe_reported_as_broken_means_the_process_died(readable: bool):
    with Isolated(os._exit, 3, daemon=False) as call:
        call.connection = _EndedPipe(call.connection, readable=readable)
        with pytest.raises(ProcessDied, match=r"code 3$"):
            call.result(timeout=30)


def test_a_call_over_its_timeout_is_killed():
    with (
        Isolated(time.sleep, 60, daemon=True) as call,
        pytest.raises(IsolatedTimeout, match=r"^took over 0\.2 s$"),
    ):
        call.result(timeout=0.2)
    assert call._process.exitcode == -9 if hasattr(os, "killpg") else not call._process.is_alive()


def test_an_answered_call_gets_the_grace_then_is_killed(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(_isolated, "EXIT_GRACE", 0.5)
    call = Isolated(isolated_targets.answer_then_hang, 60, daemon=False)
    assert call.result() == "answered"
    start = time.monotonic()
    call.close()
    assert 0.5 <= time.monotonic() - start < 10
    assert call._process.exitcode == -9 if hasattr(os, "killpg") else not call._process.is_alive()


def test_close_without_waiting_returns_at_once_and_kills_after_the_grace(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(_isolated, "EXIT_GRACE", 0.5)
    call = Isolated(isolated_targets.answer_then_hang, 60, daemon=False)
    assert call.result() == "answered"
    start = time.monotonic()
    call.close(wait=False)
    assert time.monotonic() - start < 0.4
    assert multiprocessing.connection.wait([call._process.sentinel], 10)
    assert time.monotonic() - start >= 0.5


@posix_only
def test_closing_kills_the_processes_the_child_started(tmp_path: Path):
    pid_file = tmp_path / "grandchild"
    call = Isolated(isolated_targets.start_grandchild, str(pid_file), daemon=False)
    deadline = time.monotonic() + 30
    while not pid_file.exists() or not pid_file.read_text():
        assert time.monotonic() < deadline, "the grandchild never started"
        time.sleep(0.05)
    grandchild = int(pid_file.read_text())
    call.close()
    deadline = time.monotonic() + 10
    while _exists(grandchild):
        assert time.monotonic() < deadline, "the grandchild outlived the call"
        time.sleep(0.05)


@posix_only
def test_kill_all_kills_every_open_calls_group(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(_isolated, "_stopping", False)  # kill_all sets it for good.
    files = [tmp_path / f"group{n}" for n in range(2)]
    calls = [Isolated(isolated_targets.write_group_then_hang, str(f), daemon=False) for f in files]
    try:
        for call, group_file in zip(calls, files, strict=True):
            _wait_for(lambda f=group_file: f.exists() and f.read_text(), "the child's group")
            # The child leads its group, so kill_all takes the killpg path.
            assert int(group_file.read_text()) == call._process.pid
        kill_all()
        for call in calls:
            with pytest.raises(ProcessDied, match=r"code -9$"):
                call.result(timeout=10)
    finally:
        for call in calls:
            call.close()


def test_a_call_started_after_kill_all_is_killed_at_once(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(_isolated, "_stopping", True)  # As kill_all leaves it.
    with Isolated(time.sleep, 60, daemon=False) as call, pytest.raises(ProcessDied):
        call.result(timeout=10)


@posix_only
@pytest.mark.parametrize(
    "how",
    ["SIGKILL to the parent", "SIGTERM to the parent's group", "SIGHUP to the parent's group"],
)
def test_a_child_dies_with_its_parent(tmp_path: Path, how: str):
    # The parent is killed by a signal, so it closes nothing: the child must notice by itself.
    group_file = tmp_path / "child"
    code = "import sys, isolated_targets; isolated_targets.open_call_then_hang(sys.argv[1])"
    parent = subprocess.Popen(
        [sys.executable, "-c", code, str(group_file)],
        env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)},
        start_new_session=True,  # Its own group, as a job in a terminal has.
    )
    try:
        # Signalled only once the child has left the parent's group, so only the parent gets it.
        _wait_for(lambda: group_file.exists() and group_file.read_text(), "the parent's call")
        child = int(group_file.read_text())
        if how == "SIGKILL to the parent":
            parent.kill()
        else:
            os.killpg(parent.pid, signal.SIGTERM if "SIGTERM" in how else signal.SIGHUP)
        parent.wait(10)
        _wait_for(lambda: not _exists(child), "the child's death", timeout=10)
    finally:
        parent.kill()
        parent.wait()


def test_calls_can_be_waited_on_together():
    calls = [Isolated(operator.neg, n, daemon=False) for n in range(3)]
    try:
        pending = set(calls)
        totals = set()
        while pending:
            ready = multiprocessing.connection.wait([h for c in pending for h in c.handles])
            for call in [c for c in pending if any(h in ready for h in c.handles)]:
                pending.remove(call)
                totals.add(call.result())
        assert totals == {0, -1, -2}
    finally:
        for call in calls:
            call.close()


def _wait_for(condition: Callable[[], object], what: str, timeout: float = 30) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, f"timed out waiting for {what}"
        time.sleep(0.05)


def _exists(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return sys.platform != "win32"
