"""`ProcessVecEnv`: N environments in N processes behind gymnasium's vector API.

A libretro core can't be loaded twice in one process (docs/architecture.md, "One core per
process"), so each environment runs in a spawned process of its own (`gtharness._isolated`),
and the results of every step meet in one block of shared memory: the actions, the
observations, the rewards, the episode flags and the infos the harness's environments
give (``episode_frame``, ``credit`` and the RAM variables). A step costs the parent a one-byte
command to and an empty reply from each process; nothing is pickled unless an environment
returns info beyond those (a wrapper's, or a final observation's info). This is the harness's
decision P5 (docs/performance.md, "Decisions").
"""

from __future__ import annotations

import contextlib
import multiprocessing
import multiprocessing.connection
import pickle
import select
import sys
import time
from collections.abc import Callable, Sequence
from multiprocessing import shared_memory
from typing import Any

import gymnasium as gym
import numpy as np
import numpy.typing as npt
from gymnasium.vector import AutoresetMode, VectorEnv
from gymnasium.vector.utils import batch_space

from gtharness._isolated import EXIT_GRACE, Isolated, IsolatedTimeout, ProcessDied

__all__ = ["ProcessVecEnv", "peak_rss"]

_STEP = b"s"
"""The step command: the only command that isn't a pickle (which starts with 0x80)."""

_INT_INFOS = ("episode_frame", "credit")
"""The integer infos shared memory holds, a `RetroEnv`'s; flag bits 1 << 0, 1 << 1."""
_RAM = 4
_FINAL = 8
"""Bits of a process's ``flags`` byte: which infos it wrote to shared memory this step, and
whether its episode ended and it was reset (same-step autoreset), its final observation in
``final_obs``."""

_ALIGN = 64


class ProcessVecEnv(VectorEnv):  # type: ignore[type-arg]
    """``len(env_fns)`` environments, each made by its function in a process of its own.

    Each function must pickle (a module-level function, or a ``functools.partial`` of one,
    such as ``partial(RetroEnv.from_game, "zanac", data_dir, ...)``), since processes are
    spawned, and returns a gymnasium environment with a ``Box`` observation space and a
    ``Discrete`` action space (a `RetroEnv` with ``action_format="flat"``, wrapped or not).
    Every environment must have the same spaces; they may be different games.

    The API is gymnasium's (`gymnasium.vector.VectorEnv`): batched observations
    ``[num_envs, *single_observation_space.shape]``, actions as integers
    ``[num_envs]``, rewards, terminations and truncations ``[num_envs]``, and infos as
    gymnasium batches them (each key's values ``[num_envs]`` with a ``_key`` mask of the
    environments that gave it): ``infos["episode_frame"]``, ``infos["credit"]`` and
    ``infos["ram"][name]`` for a `RetroEnv`, whose RAM is for rewards and logging and must
    never reach a policy.
    `step_async` and `step_wait` split a step, so the caller can work while the
    environments step. `call`, `get_attr` and `set_attr` reach every environment
    (``set_attr("frameskip", 2)`` between steps, say).

    Args:
        env_fns: one function per environment, making it.
        autoreset_mode: what a step does after an environment's episode ends (gymnasium's
            `AutoresetMode`): ``NEXT_STEP`` resets it on its next step, which ignores the
            action and returns the reset's observation with reward 0; ``SAME_STEP`` resets it
            in the step that ended the episode and returns the reset's observation, the last
            one in ``infos["final_obs"]`` and its info in ``infos["final_info"]``;
            ``DISABLED`` leaves it to the caller (``reset(options={"reset_mask": ...})``).
        copy: whether `reset` and `step` return their own copy of the observations (True)
            or a view of the shared memory, which the next `reset` or `step` overwrites
            (False: one copy fewer per step, for a caller that copies them anyway).
        spin_wait: how long, in seconds, each process busy-waits for its next command, and
            the parent for the processes' replies, before sleeping until it comes (0: sleep
            at once). Busy-waiting costs a CPU while it lasts; sleeping costs speed, since
            on Apple silicon a process that sleeps between steps wakes on an efficiency
            core and steps about half as fast (docs/performance.md, "Vector env"). Set it
            above the time the caller spends between steps (the policy's forward pass)
            only while the processes and the parent fit on the performance cores (on an
            M4, one environment); otherwise 0, since busy-waiting processes then take
            the CPUs the stepping ones need (at 4 and 9 processes it cost 11-91% of the
            frames/s there).
    """

    def __init__(
        self,
        env_fns: Sequence[Callable[[], gym.Env[Any, Any]]],
        *,
        autoreset_mode: AutoresetMode | str,
        copy: bool,
        spin_wait: float,
    ) -> None:
        if not env_fns:
            raise ValueError("env_fns is empty: a vector env needs at least one environment")
        self.autoreset_mode = AutoresetMode(autoreset_mode)
        self.num_envs = len(env_fns)
        self.metadata = {"autoreset_mode": self.autoreset_mode}
        self.render_mode = None
        self._copy = bool(copy)
        if not spin_wait >= 0:
            raise ValueError(f"spin_wait must be a time >= 0 in seconds, not {spin_wait}")
        self._spin_wait = float(spin_wait)
        self._shm: shared_memory.SharedMemory | None = None
        self._arrays: dict[str, np.ndarray] = {}
        self._waiting_step = False
        context = multiprocessing.get_context("spawn")
        self._conns: list[multiprocessing.connection.Connection] = []
        self._workers: list[Isolated] = []
        try:
            for env_fn in env_fns:
                ours, theirs = context.Pipe(duplex=True)
                self._conns.append(ours)
                try:
                    worker = Isolated(
                        _worker,
                        theirs,
                        env_fn,
                        self.autoreset_mode.value,
                        self._spin_wait,
                        daemon=True,
                    )
                finally:
                    theirs.close()  # So a dead worker reads as end of file.
                self._workers.append(worker)
            specs = [pickle.loads(reply) for reply in self._wait(range(self.num_envs), None)]
            self._setup(specs)
        except BaseException:
            self._kill()
            raise

    def _setup(self, specs: list[tuple[gym.Space[Any], gym.Space[Any], list[str]]]) -> None:
        observation_space, action_space, _ = specs[0]
        for index, (obs, action, _) in enumerate(specs):
            if obs != observation_space:
                raise ValueError(
                    f"environment {index}'s observation space {obs} isn't environment 0's,"
                    f" {observation_space}"
                )
            if action != action_space:
                raise ValueError(
                    f"environment {index}'s action space {action} isn't environment 0's,"
                    f" {action_space}"
                )
        if not isinstance(observation_space, gym.spaces.Box):
            raise ValueError(f"observations must be a Box space, not {observation_space}")
        if not isinstance(action_space, gym.spaces.Discrete):
            raise ValueError(
                f"actions must be a Discrete space (RetroEnv's flat actions), not {action_space}"
            )
        self.single_observation_space = observation_space
        self.single_action_space = action_space
        self.observation_space = batch_space(observation_space, self.num_envs)
        self.action_space = batch_space(action_space, self.num_envs)
        names: list[str] = []
        for _, _, ram_names in specs:
            names += [name for name in ram_names if name not in names]
        self._ram_names = names
        self._ram_has = np.zeros((self.num_envs, len(names)), dtype=bool)
        for index, (_, _, ram_names) in enumerate(specs):
            self._ram_has[index, [names.index(name) for name in ram_names]] = True
        n, shape = self.num_envs, observation_space.shape
        layout = _Layout()
        layout.add("actions", (n,), np.int64)
        layout.add("obs", (n, *shape), observation_space.dtype)
        if self.autoreset_mode == AutoresetMode.SAME_STEP:
            layout.add("final_obs", (n, *shape), observation_space.dtype)
        layout.add("rewards", (n,), np.float64)
        layout.add("terminated", (n,), np.bool_)
        layout.add("truncated", (n,), np.bool_)
        layout.add("flags", (n,), np.uint8)
        layout.add("ints", (n, len(_INT_INFOS)), np.int64)
        layout.add("ram", (n, len(names)), np.int64)
        self._shm = shared_memory.SharedMemory(create=True, size=max(layout.size, 1))
        self._arrays = layout.views(self._shm)
        for index, (_, _, ram_names) in enumerate(specs):
            columns = [names.index(name) for name in ram_names]
            self._conns[index].send_bytes(
                pickle.dumps(("attach", self._shm.name, layout.fields, index, columns))
            )
        self._wait(range(self.num_envs), None)

    # gymnasium's API

    def reset(
        self,
        *,
        seed: int | Sequence[int | None] | None = None,
        options: dict[str, Any] | None = None,
    ) -> tuple[npt.NDArray[Any], dict[str, Any]]:
        """Resets every environment, or those ``options["reset_mask"]`` (a bool array
        ``[num_envs]``) selects; the others keep their last observation. ``seed``: an
        integer seeds environment i with ``seed + i``; a list gives each its own (None:
        unseeded). The other ``options`` go to every environment's `reset`."""
        self._check_idle()
        if seed is None or isinstance(seed, int | np.integer):
            seeds = [None if seed is None else int(seed) + i for i in range(self.num_envs)]
        else:
            seeds = [None if s is None else int(s) for s in seed]
            if len(seeds) != self.num_envs:
                raise ValueError(f"seed: {len(seeds)} seeds for {self.num_envs} environments")
        options = dict(options or {})
        mask = options.pop("reset_mask", None)
        if mask is None:
            indices = list(range(self.num_envs))
        else:
            mask = np.asarray(mask)
            if mask.shape != (self.num_envs,) or mask.dtype != np.bool_ or not mask.any():
                raise ValueError(
                    f'options["reset_mask"] must be a bool array of shape ({self.num_envs},)'
                    " with at least one True"
                )
            indices = [int(i) for i in np.flatnonzero(mask)]
        self._send({i: pickle.dumps(("reset", seeds[i], options)) for i in indices})
        replies = self._wait(indices, None)
        self._arrays["flags"][[i for i in range(self.num_envs) if i not in indices]] = 0
        return self._observations(), self._infos(replies, indices)

    def step(
        self, actions: npt.ArrayLike
    ) -> tuple[
        npt.NDArray[Any],
        npt.NDArray[np.float64],
        npt.NDArray[np.bool_],
        npt.NDArray[np.bool_],
        dict[str, Any],
    ]:
        self.step_async(actions)
        return self.step_wait()

    def step_async(self, actions: npt.ArrayLike) -> None:
        """Starts a step of every environment with ``actions`` (integers ``[num_envs]``)."""
        self._check_idle()
        batch = np.asarray(actions)
        if batch.shape != (self.num_envs,) or not np.issubdtype(batch.dtype, np.integer):
            raise ValueError(
                f"actions must be {self.num_envs} integers, not {batch.dtype} {batch.shape}"
            )
        n = self.single_action_space.n  # type: ignore[attr-defined]
        start = self.single_action_space.start  # type: ignore[attr-defined]
        if ((batch < start) | (batch >= start + n)).any():
            raise ValueError(f"actions must be in {start}..{start + n}, not {batch}")
        self._arrays["actions"][:] = batch
        self._send(dict.fromkeys(range(self.num_envs), _STEP))
        self._waiting_step = True

    def step_wait(
        self, timeout: float | None = None
    ) -> tuple[
        npt.NDArray[Any],
        npt.NDArray[np.float64],
        npt.NDArray[np.bool_],
        npt.NDArray[np.bool_],
        dict[str, Any],
    ]:
        """Waits for the step `step_async` started (at most ``timeout`` seconds in all: past
        it the vector env is closed and `IsolatedTimeout` raised) and returns its results.
        Interrupted (`KeyboardInterrupt`, say), it closes the vector env too, since the
        processes' replies would otherwise be read as the next step's."""
        if not self._waiting_step:
            raise RuntimeError("step_wait without step_async")
        self._waiting_step = False
        replies = self._wait(range(self.num_envs), timeout)
        a = self._arrays
        return (
            self._observations(),
            a["rewards"].copy(),
            a["terminated"].copy(),
            a["truncated"].copy(),
            self._infos(replies, range(self.num_envs)),
        )

    def call(self, name: str, *args: Any, **kwargs: Any) -> tuple[Any, ...]:
        """Each environment's ``name`` (through its wrappers): called with the arguments if
        callable, else its value. An exception in any is raised after all have answered,
        and the vector env stays usable."""
        return self._ask(("call", name, args, kwargs))

    def get_attr(self, name: str) -> tuple[Any, ...]:
        """Each environment's attribute ``name`` (through its wrappers)."""
        return self._ask(("get", name))

    def set_attr(self, name: str, values: Any) -> None:
        """Sets attribute ``name`` of each environment: to ``values[i]`` for a list or tuple
        of ``num_envs`` values, otherwise to ``values`` in every one."""
        if isinstance(values, list | tuple):
            if len(values) != self.num_envs:
                raise ValueError(f"set_attr: {len(values)} values for {self.num_envs} envs")
            per_env = list(values)
        else:
            per_env = [values] * self.num_envs
        self._ask(None, [("set", name, value) for value in per_env])

    def peak_rss(self) -> list[int]:
        """Each environment process's peak resident memory in bytes (`peak_rss`)."""
        return list(self._ask(("rss",)))

    def close_extras(self, **kwargs: Any) -> None:
        """Closes every environment and ends its process. Processes that don't exit within a
        few seconds are killed."""
        if not self._workers:
            return
        error: BaseException | None = None
        for conn in self._conns:
            with contextlib.suppress(OSError):  # Already gone: its result says why.
                conn.send_bytes(pickle.dumps(("close",)))
        # All at once, against one deadline: each answers (or dies) when its step ends.
        deadline = time.monotonic() + EXIT_GRACE
        waiting = list(self._workers)
        try:
            while waiting and (left := deadline - time.monotonic()) > 0:
                ready = set(
                    multiprocessing.connection.wait(
                        [handle for worker in waiting for handle in worker.handles], left
                    )
                )
                for worker in [w for w in waiting if ready.intersection(w.handles)]:
                    waiting.remove(worker)
                    try:
                        worker.result(0)
                    except BaseException as raised:
                        error = error or raised
        finally:
            self._kill()  # Those still waiting are killed.
        if error is not None and not isinstance(error, IsolatedTimeout | ProcessDied):
            raise error

    def __repr__(self) -> str:
        return f"ProcessVecEnv(num_envs={self.num_envs})"

    # Internals

    def _check_idle(self) -> None:
        if self.closed or not self._workers:
            raise RuntimeError("the vector env is closed")
        if self._waiting_step:
            raise RuntimeError("a step is in progress: call step_wait first")

    def _ask(self, command: Any, commands: list[Any] | None = None) -> tuple[Any, ...]:
        self._check_idle()
        commands = commands or [command] * self.num_envs
        self._send({i: pickle.dumps(each) for i, each in enumerate(commands)})
        answers = [pickle.loads(reply) for reply in self._wait(range(self.num_envs), None)]
        for status, value in answers:
            if status != "ok":
                raise value
        return tuple(value for _, value in answers)

    def _send(self, messages: dict[int, bytes]) -> None:
        """Sends each process its message. Any failure (a dead process's pipe, an interrupt
        between sends) closes the vector env: some processes would have a command the others
        lack."""
        try:
            for i, message in messages.items():
                try:
                    self._conns[i].send_bytes(message)
                except (EOFError, OSError):  # Its pipe is closed: it died (on Windows, here).
                    self._fail(i, None)
        except BaseException:
            if self._workers:  # `_fail` has already closed it.
                self._kill()
            raise

    def _wait(self, indices: Sequence[int] | range, timeout: float | None) -> list[bytes]:
        """The reply of each process in ``indices`` (in their order), within ``timeout``
        seconds in all. A process that raised or died, a timeout or an interrupt closes the
        vector env and raises: the process's own exception, `ProcessDied`,
        `IsolatedTimeout` or the interrupt. Left open, it would read the replies still due
        as the next exchange's."""
        try:
            return self._receive(indices, timeout)
        except BaseException:
            if self._workers:  # `_fail` has already closed it.
                self._kill()
            raise

    def _receive(self, indices: Sequence[int] | range, timeout: float | None) -> list[bytes]:
        pending = {self._conns[i]: i for i in indices}
        replies: dict[int, bytes] = {}
        deadline = None if timeout is None else time.perf_counter() + timeout
        if self._spin_wait and pending:
            # A dead process's pipe reads as end of file, so this sees deaths too.
            end = time.perf_counter() + self._spin_wait
            if deadline is not None:
                end = min(end, deadline)
            while pending and time.perf_counter() < end:
                for conn in _readable(list(pending)):
                    i = pending.pop(conn)
                    try:
                        replies[i] = conn.recv_bytes()
                    except (EOFError, OSError):
                        self._fail(i, None)
        while pending:
            handles: list[Any] = list(pending)
            owner: dict[Any, int] = {}
            for i in pending.values():
                for handle in self._workers[i].handles:
                    handles.append(handle)
                    owner[handle] = i
            left = None if deadline is None else max(0.0, deadline - time.perf_counter())
            ready = multiprocessing.connection.wait(handles, left)
            if not ready:
                self._fail(None, IsolatedTimeout(timeout or 0.0))
            # Replies first: a process that answered and then exited has answered.
            ready.sort(key=lambda handle: handle not in pending)
            for handle in ready:
                if handle in pending:
                    i = pending[handle]
                    try:
                        replies[i] = handle.recv_bytes()  # type: ignore[union-attr]
                    except (EOFError, OSError):
                        self._fail(i, None)
                    del pending[handle]
                elif handle in owner and owner[handle] in pending.values():
                    self._fail(owner[handle], None)
        return [replies[i] for i in indices]

    def _fail(self, index: int | None, error: BaseException | None) -> None:
        if index is not None:
            try:
                self._workers[index].result(EXIT_GRACE)
                error = ProcessDied(None)  # It returned without being asked to close.
            except BaseException as raised:
                error = raised
        self._kill()
        assert error is not None
        raise error

    def _kill(self) -> None:
        """Ends every process at once and frees the shared memory."""
        for worker in self._workers:
            worker.close(wait=False)
        self._workers = []
        for conn in self._conns:
            conn.close()
        self._conns = []
        self._arrays = {}
        self._waiting_step = False
        self.closed = True
        if self._shm is not None:
            # A caller may still hold a view (copy=False): then unmapped when it goes.
            with contextlib.suppress(BufferError):
                self._shm.close()
            self._shm.unlink()
            self._shm = None

    def _observations(self) -> npt.NDArray[Any]:
        obs = self._arrays["obs"]
        return obs.copy() if self._copy else obs

    def _infos(self, replies: list[bytes], indices: Sequence[int] | range) -> dict[str, Any]:
        a = self._arrays
        flags = a["flags"]
        infos: dict[str, Any] = {}
        for column, key in enumerate(_INT_INFOS):
            mask = (flags & (1 << column)).astype(bool)
            if mask.any():
                infos[key] = a["ints"][:, column].copy()
                infos[f"_{key}"] = mask
        mask = (flags & _RAM).astype(bool)
        if mask.any():
            ram: dict[str, Any] = {}
            values = a["ram"]
            for column, name in enumerate(self._ram_names):
                has = mask & self._ram_has[:, column]
                if has.any():
                    ram[name] = values[:, column].copy()
                    ram[f"_{name}"] = has
            infos["ram"] = ram
            infos["_ram"] = mask
        for i, reply in zip(indices, replies, strict=True):
            if not reply:
                continue
            extra = pickle.loads(reply)
            if flags[i] & _FINAL:
                extra["final_obs"] = a["final_obs"][i].copy()
            infos = self._add_info(infos, extra, i)
        return infos


class _Layout:
    """Named arrays at aligned offsets in one shared-memory block."""

    def __init__(self) -> None:
        self.fields: list[tuple[str, int, tuple[int, ...], str]] = []
        self.size = 0

    def add(self, name: str, shape: tuple[int, ...], dtype: Any) -> None:
        dtype = np.dtype(dtype)
        offset = -(-self.size // _ALIGN) * _ALIGN
        self.fields.append((name, offset, tuple(shape), dtype.str))
        self.size = offset + int(np.prod(shape, dtype=np.int64)) * dtype.itemsize

    def views(self, shm: shared_memory.SharedMemory) -> dict[str, np.ndarray]:
        return _views(shm, self.fields)


def _views(
    shm: shared_memory.SharedMemory, fields: list[tuple[str, int, tuple[int, ...], str]]
) -> dict[str, np.ndarray]:
    return {
        name: np.ndarray(shape, dtype=np.dtype(dtype), buffer=shm.buf, offset=offset)
        for name, offset, shape, dtype in fields
    }


def _poll_or_broken(conn: multiprocessing.connection.Connection) -> bool:
    """`Connection.poll(0)`, true too for a broken pipe (a dead process on Windows), so the
    caller's read raises and reports the death."""
    try:
        return conn.poll(0)
    except (EOFError, OSError):
        return True


def _readable(
    conns: list[multiprocessing.connection.Connection],
) -> list[multiprocessing.connection.Connection]:
    """Those of ``conns`` with something to read, without waiting. Not `Connection.poll`,
    which on macOS lets the thread be descheduled (and woken on an efficiency core), and not
    `select` on Windows, where it takes only sockets."""
    if sys.platform == "win32":
        return [conn for conn in conns if _poll_or_broken(conn)]
    ready = select.select(conns, [], [], 0)[0]
    return ready


def peak_rss() -> int:
    """This process's peak resident memory in bytes."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        counters = Counters()
        counters.cb = ctypes.sizeof(counters)
        kernel32 = ctypes.WinDLL("kernel32")  # type: ignore[attr-defined]
        psapi = ctypes.WinDLL("psapi")  # type: ignore[attr-defined]
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        # Without argtypes, ctypes passes the pseudo-handle (-1 as a 64-bit HANDLE) as a C int.
        psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
        psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
        process = kernel32.GetCurrentProcess()
        if not psapi.GetProcessMemoryInfo(process, ctypes.byref(counters), counters.cb):
            raise OSError("GetProcessMemoryInfo failed")
        return int(counters.PeakWorkingSetSize)
    import resource

    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return int(peak) if sys.platform == "darwin" else int(peak) * 1024  # Linux: KiB


# The process side. `_worker` runs in a spawned process of its own (`Isolated`).


def _worker(
    conn: multiprocessing.connection.Connection,
    env_fn: Callable[[], gym.Env[Any, Any]],
    autoreset_mode: str,
    spin_wait: float,
) -> None:
    """Makes the environment, says its spaces and RAM variables, then runs commands until
    told to close. An exception while stepping or resetting ends the process, and the
    parent raises it (`Isolated`)."""
    mode = AutoresetMode(autoreset_mode)
    env = env_fn()
    shm: shared_memory.SharedMemory | None = None
    try:
        unwrapped = env.unwrapped
        config = getattr(unwrapped, "config", None)
        ram_names = list(getattr(config, "ram_names", None) or [])
        conn.send_bytes(pickle.dumps((env.observation_space, env.action_space, ram_names)))
        _, name, fields, index, columns = pickle.loads(conn.recv_bytes())
        # The parent owns the block: on POSIX this process shares the parent's resource
        # tracker, which keeps one entry per name, so attaching registers nothing new.
        shm = shared_memory.SharedMemory(name=name)
        state = _WorkerState(env, _views(shm, fields), index, columns, ram_names, mode)
        conn.send_bytes(b"")
        while True:
            if spin_wait:
                end = time.perf_counter() + spin_wait
                while not _readable([conn]) and time.perf_counter() < end:
                    pass
            message = conn.recv_bytes()
            if message == _STEP:
                conn.send_bytes(state.step())
                continue
            command = pickle.loads(message)
            if command[0] == "close":
                break
            if command[0] == "reset":
                conn.send_bytes(state.reset(command[1], command[2]))
            else:
                conn.send_bytes(_answer(env, command))
        del state
    finally:
        try:
            env.close()
        finally:
            if shm is not None:
                # A view may outlive the state (an exception's traceback holds it).
                with contextlib.suppress(BufferError):
                    shm.close()


def _answer(env: gym.Env[Any, Any], command: tuple[Any, ...]) -> bytes:
    try:
        if command[0] == "call":
            _, name, args, kwargs = command
            attribute = env.get_wrapper_attr(name)
            value = attribute(*args, **kwargs) if callable(attribute) else attribute
        elif command[0] == "get":
            value = env.get_wrapper_attr(command[1])
        elif command[0] == "set":
            env.set_wrapper_attr(command[1], command[2])
            value = None
        elif command[0] == "rss":
            value = peak_rss()
        else:
            raise ValueError(f"unknown command {command[0]!r}")
        return pickle.dumps(("ok", value))
    except Exception as error:
        try:
            return pickle.dumps(("raised", error))
        except Exception:
            return pickle.dumps(("raised", RuntimeError(f"{type(error).__name__}: {error}")))


class _WorkerState:
    """One environment's side of the shared memory: its row of each array."""

    def __init__(
        self,
        env: gym.Env[Any, Any],
        arrays: dict[str, np.ndarray],
        index: int,
        columns: list[int],
        ram_names: list[str],
        mode: AutoresetMode,
    ) -> None:
        self.env = env
        self.i = index
        self.a = arrays
        self.columns = columns
        self.ram_names = ram_names
        self.ram_set = set(ram_names)
        self.mode = mode
        self.autoreset = False

    def reset(self, seed: int | None, options: dict[str, Any]) -> bytes:
        observation, info = self.env.reset(seed=seed, options=options or None)
        self.autoreset = False
        a, i = self.a, self.i
        a["obs"][i] = observation
        a["rewards"][i] = 0.0
        a["terminated"][i] = False
        a["truncated"][i] = False
        return self._info(info, 0)

    def step(self) -> bytes:
        a, i = self.a, self.i
        extra_flags = 0
        final_info = None
        if self.mode == AutoresetMode.NEXT_STEP and self.autoreset:
            observation, info = self.env.reset()
            reward, terminated, truncated = 0.0, False, False
        else:
            observation, reward, terminated, truncated, info = self.env.step(int(a["actions"][i]))
            if self.mode == AutoresetMode.SAME_STEP and (terminated or truncated):
                a["final_obs"][i] = observation
                final_info = info
                observation, info = self.env.reset()
                extra_flags = _FINAL
        self.autoreset = bool(terminated or truncated)
        a["obs"][i] = observation
        a["rewards"][i] = reward
        a["terminated"][i] = terminated
        a["truncated"][i] = truncated
        return self._info(info, extra_flags, final_info)

    def _info(self, info: dict[str, Any], flags: int, final_info: Any = None) -> bytes:
        """Writes the infos shared memory holds and returns the rest pickled (b"" if
        none)."""
        a, i = self.a, self.i
        rest: dict[str, Any] = {}
        for key, value in info.items():
            if key in _INT_INFOS and isinstance(value, int | np.integer):
                column = _INT_INFOS.index(key)
                try:
                    a["ints"][i, column] = value
                    flags |= 1 << column
                    continue
                except OverflowError:
                    pass
            elif key == "ram" and isinstance(value, dict) and value.keys() == self.ram_set:
                try:
                    a["ram"][i, self.columns] = [value[name] for name in self.ram_names]
                    flags |= _RAM
                    continue
                except (OverflowError, TypeError, ValueError):
                    pass
            rest[key] = value
        if final_info is not None:
            rest["final_info"] = final_info
        a["flags"][i] = flags
        return pickle.dumps(rest) if rest or flags & _FINAL else b""
