"""Calls that run in a spawned process of their own.

A libretro core keeps global state and only one may be loaded per process (docs/architecture.md,
"One core per process"), and a core that crashes takes its process down with it. So every
command that loads cores for a batch of work (benchmarks, shard exports, evaluations, the
receiver's verifies) runs each piece in a fresh spawned process through `Isolated` or `run`:
a crash, a hang or a leaked core then belongs to that piece alone.

The child sends its result, or the exception it raised, back over a pipe; the parent re-raises
that exception with the child's traceback as its cause. An exception that can't cross (it
doesn't pickle or unpickle) and a ``SystemExit`` arrive as `ChildError`, with the original's
type name, message and traceback. A child that dies without answering (a crash, ``os._exit``,
``KeyboardInterrupt``) raises `ProcessDied`. `describe_error` gives any of them as
``"TypeName: message"``.

On POSIX the child leads a process group of its own, so killing a call kills the processes it
started too. That group isn't the terminal's, which has three consequences:

- Ctrl-C reaches only the parent: a parent that waits for calls from other threads calls
  `kill_all` when it is interrupted.
- A signal to the terminal's or job's group (SIGHUP when the terminal or ssh session closes,
  SIGTERM from ``timeout``) reaches only the parent too, and a parent killed by a signal
  closes nothing. So each child watches its parent and kills its own group when the parent
  dies, however it died.
- The child isn't in the terminal's foreground group: one that reads the terminal gets
  SIGTTIN and stops. A call must not read stdin.
"""

from __future__ import annotations

import contextlib
import multiprocessing
import multiprocessing.connection
import os
import pickle
import signal
import threading
import traceback
import weakref
from collections.abc import Callable
from multiprocessing.reduction import ForkingPickler
from types import TracebackType
from typing import Any

EXIT_GRACE = 5.0
"""Seconds a child that has answered gets to exit on its own (finishing its teardown, its
atexit handlers, joining its own children) before its process group is killed."""

_live: weakref.WeakSet[Isolated] = weakref.WeakSet()
_live_lock = threading.Lock()
_stopping = False
"""Set by `kill_all`: from then on every call is killed as soon as it starts."""


class IsolatedTimeout(TimeoutError):
    """The call didn't answer in time; its process is killed when the call is closed."""

    def __init__(self, timeout: float) -> None:
        super().__init__(f"took over {timeout:g} s")
        self.timeout = timeout


class ProcessDied(RuntimeError):
    """The call's process ended without answering."""

    def __init__(self, exitcode: int | None) -> None:
        super().__init__(f"its process exited with code {exitcode}")
        self.exitcode = exitcode


class ChildError(Exception):
    """An exception in the child that can't be re-raised as itself: one that doesn't pickle or
    unpickle, a ``SystemExit`` (never re-raised in the parent), or a result that doesn't
    pickle. ``type_name`` is the original's type; the message is the original's."""

    def __init__(self, type_name: str, message: str) -> None:
        super().__init__(message)
        self.type_name = type_name


class RemoteTraceback(Exception):
    """The child's traceback, set as the cause of the exception re-raised from it."""

    def __str__(self) -> str:
        return f"\n{self.args[0]}"


def describe_error(error: BaseException) -> str:
    """``"TypeName: message"`` for an exception from a call, with a `ChildError`'s original
    type name."""
    name = error.type_name if isinstance(error, ChildError) else type(error).__name__
    return f"{name}: {error}"


class Isolated:
    """``function(*args)`` running in a spawned process of its own, started at once.

    ``function`` and ``args`` must pickle (``function`` by reference: a module-level
    function). ``daemon`` is a required choice: a daemonic child is killed when this process
    exits (so a server's shutdown doesn't wait for it) but may not start processes of its own.

    `result` waits for the answer; `close` (or leaving the ``with`` block) ends the call. Each
    call is used from one thread; several calls may run in different threads at once.
    """

    def __init__(self, function: Callable[..., Any], *args: Any, daemon: bool) -> None:
        context = multiprocessing.get_context("spawn")
        self.connection, sending = context.Pipe(duplex=False)
        self._answered = False
        self._closed = False
        self._process = context.Process(
            target=_child, args=(sending, function, args), daemon=daemon
        )
        try:
            self._process.start()
        except BaseException:
            self.connection.close()
            raise
        finally:
            sending.close()  # So a dead child reads as end of file.
        # Registered under the lock that `kill_all` takes, so a call that starts while it runs
        # is either among the calls it kills or sees `_stopping` and kills itself.
        with _live_lock:
            _live.add(self)
            stopping = _stopping
        if stopping:
            self._kill_group()

    def result(self, timeout: float | None = None) -> Any:
        """The call's return value, waiting at most ``timeout`` seconds (None: no limit).
        Raises the call's own exception, `ChildError`, `IsolatedTimeout` or `ProcessDied`."""
        if not multiprocessing.connection.wait(self.handles, timeout):  # Only with a timeout.
            raise IsolatedTimeout(timeout or 0.0)
        # The process may have exited without a word, and the pipe alone may never say so: on
        # Windows the child's end is handed over through a duplicate in this process that the
        # child takes when it unpickles its arguments, so a child killed before that leaves
        # the pipe open. And Windows reports a pipe whose writer is gone as BrokenPipeError
        # from poll (recv turns it into EOFError): no answer either.
        try:
            answered = self.connection.poll()
            message = self.connection.recv() if answered else None
        except (EOFError, OSError):
            answered = False
        if not answered:
            self._process.join(EXIT_GRACE)
            raise ProcessDied(self._process.exitcode) from None
        self._answered = True
        if message[0] == "ok":
            return message[1]
        _, payload, type_name, text, remote = message
        error: BaseException = ChildError(type_name, text)
        if payload is not None:
            # Pickled in the child, but its class may not rebuild here: a ChildError then.
            with contextlib.suppress(Exception):
                error = pickle.loads(payload)
        raise error from RemoteTraceback(remote)

    @property
    def handles(self) -> list[Any]:
        """The pipe and the process's sentinel: one of them is ready once the call has
        answered or its process has died. Wait on several calls' handles with
        `multiprocessing.connection.wait`, then take each ready call's `result`."""
        return [self.connection, self._process.sentinel]

    def close(self, *, wait: bool = True) -> None:
        """Ends the call and closes the pipe. A call that hasn't answered (it failed, timed
        out, or is abandoned) has its process group killed at once. One that has answered
        gets `EXIT_GRACE` seconds to exit first: waited for here, or with ``wait=False`` in a
        background thread, so a caller juggling several calls isn't held up."""
        if self._closed:
            return
        self._closed = True
        with _live_lock:
            _live.discard(self)
        self.connection.close()
        if not self._answered:
            self._finish(0.0)
        elif wait:
            self._finish(EXIT_GRACE)
        else:
            threading.Thread(
                target=self._finish, args=(EXIT_GRACE,), name="gth-isolated-exit", daemon=True
            ).start()

    def _finish(self, grace: float) -> None:
        if grace > 0:
            multiprocessing.connection.wait([self._process.sentinel], grace)
        # The child may already be reaped, so its pid free for reuse: waiting on the sentinel
        # doesn't reap it, but another call's start() (or active_children()) reaps every
        # finished child. The kill is still safe. While processes the child started are alive,
        # the group keeps its id reserved and they are killed; once the group is empty,
        # killpg fails and Process.kill() of a reaped child does nothing. Only a new process
        # that took the pid and also leads a group of that id could be hit.
        self._kill_group()
        self._process.join()

    def _kill_group(self) -> None:
        pid = self._process.pid
        if pid is None:
            return
        if hasattr(os, "killpg"):
            try:
                os.killpg(pid, signal.SIGKILL)
                return
            # No group yet (the child hasn't made it), or (macOS) only the exited leader's
            # zombie is left in it: kill the child alone.
            except (ProcessLookupError, PermissionError):
                pass
        self._process.kill()

    def __enter__(self) -> Isolated:
        return self

    def __exit__(
        self,
        _type: type[BaseException] | None,
        _value: BaseException | None,
        _traceback: TracebackType | None,
    ) -> None:
        self.close()


def run(
    function: Callable[..., Any], *args: Any, daemon: bool, timeout: float | None = None
) -> Any:
    """``function(*args)`` in a spawned process of its own (`Isolated`), waiting at most
    ``timeout`` seconds for it."""
    with Isolated(function, *args, daemon=daemon) as call:
        return call.result(timeout)


def kill_all() -> None:
    """Kills the process group of every call in this process that isn't closed yet, and of
    every call started from now on; their `result` raises `ProcessDied`. For a parent
    interrupted while other threads wait on calls (Ctrl-C doesn't reach the children's
    groups), which then starts no more calls."""
    global _stopping
    with _live_lock:
        _stopping = True
        calls = list(_live)
    for call in calls:
        call._kill_group()


def _child(sending: Any, function: Callable[..., Any], args: tuple[Any, ...]) -> None:
    if hasattr(os, "setpgid"):
        os.setpgid(0, 0)  # A group of its own, so `close` kills what it starts too.
    parent = multiprocessing.parent_process()
    if parent is not None:
        threading.Thread(
            target=_die_with, args=(parent.sentinel,), name="gth-isolated-parent", daemon=True
        ).start()
    try:
        message: tuple[Any, ...] = ("ok", function(*args))
    except (Exception, SystemExit) as error:  # Anything else ends the process.
        message = _raised(error, traceback.format_exc())
    try:
        sending.send(message)
    except Exception as error:  # The result doesn't pickle.
        sending.send(
            ("raised", None, type(error).__name__, f"the result doesn't pickle: {error}", "")
        )
    sending.close()


def _die_with(parent_sentinel: int) -> None:
    """Waits for the parent to die (a signal or a crash closes none of its calls), then kills
    this process's group: this process and everything it started."""
    multiprocessing.connection.wait([parent_sentinel])
    if hasattr(os, "killpg"):
        os.killpg(0, signal.SIGKILL)
    os._exit(1)


def _raised(error: BaseException, remote: str) -> tuple[Any, ...]:
    """The message for ``error``: the exception pickled when it can be re-raised in the
    parent, with its type name, message and traceback for when it can't."""
    payload = None
    if isinstance(error, Exception):
        with contextlib.suppress(Exception):  # Otherwise sent as a ChildError.
            payload = bytes(ForkingPickler.dumps(error))
    return ("raised", payload, type(error).__name__, str(error), remote)
