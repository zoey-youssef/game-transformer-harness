"""Callables for tests/test_isolated.py's spawned children, which can import this module
(pyproject's ``pythonpath``) but not the test module itself."""

from __future__ import annotations

import atexit
import gc
import os
import subprocess
import sys
import time
from multiprocessing.connection import Connection
from pathlib import Path


class TwoArgError(Exception):
    """Pickles, but doesn't unpickle: its ``__init__`` needs two arguments."""

    def __init__(self, a: str, b: str) -> None:
        super().__init__(f"{a} and {b}")


class Unpicklable(Exception):
    """Doesn't pickle: it holds a lambda."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.callback = lambda: None


def raise_two_arg() -> None:
    raise TwoArgError("policy", "broke")


def raise_unpicklable() -> None:
    raise Unpicklable("held a lambda")


def exit_with(message: str) -> None:
    sys.exit(message)


def interrupt() -> None:
    raise KeyboardInterrupt


def answer_then_hang(seconds: float) -> str:
    """Answers, then sleeps in an atexit handler, as a slow teardown would."""
    atexit.register(time.sleep, seconds)
    return "answered"


def start_grandchild(pid_file: str) -> None:
    """Starts a long sleep in this process's group, writes its pid, and hangs."""
    sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    Path(pid_file).write_text(str(sleeper.pid))
    time.sleep(60)


def pid_and_group() -> tuple[int, int]:
    return os.getpid(), os.getpgid(0)


def write_group_then_hang(group_file: str) -> None:
    """Writes this process's group id once it has made its group, and hangs."""
    Path(group_file).write_text(str(os.getpgid(0)))
    time.sleep(60)


def open_call_then_hang(group_file: str) -> None:
    """For a parent process killed by a test: opens a call that writes its group id (its pid:
    it leads the group) once it has left this process's group, and hangs, never closing it."""
    from gtharness._isolated import Isolated

    Isolated(write_group_then_hang, group_file, daemon=False)
    time.sleep(60)


def leave_the_pipe_open_and_exit(code: int) -> None:
    """Exits with ``code`` while a grandchild keeps the call's pipe open: a dead call whose
    pipe never reads as closed, as on Windows when the child dies before taking over its end.
    Only the pipe's writing end is passed on: the process sentinel, a pipe too on POSIX, must
    still close."""
    (sending,) = [
        o for o in gc.get_objects() if isinstance(o, Connection) and o.writable and not o.closed
    ]
    subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"], pass_fds=(sending.fileno(),)
    )
    os._exit(code)
