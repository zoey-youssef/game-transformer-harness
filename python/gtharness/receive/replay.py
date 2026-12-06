"""A verify's replay, in its own spawned process (one core per process): what
:meth:`Receiver.verify <gtharness.receive.inbox.Receiver.verify>` runs, and how long it may
take."""

from __future__ import annotations

import re
from typing import Any

from gtharness import _native
from gtharness.errors import DesyncError
from gtharness.receive.protocol import Status


def replay_timeout(frames: int) -> float:
    """Seconds a verify may take for a recording of ``frames`` frames before it is stopped
    (a core that hangs on a crafted start state must not hold up every later recording):
    a minute to load, plus ten seconds per minute of game time at 60 frames a second (6x
    realtime; the slowest game measured, ddp3 on FBNeo, replays at about 21x, docs/upload.md)."""
    return 60.0 + frames / 3600 * 10


def _replay_child(task: dict[str, Any]) -> dict[str, Any]:
    """The verify's own process: :func:`_replay_one`'s outcome, or the error."""
    try:
        return _replay_one(task)
    except Exception as error:  # The core failed to load, or the recording to open.
        return {"error": f"{type(error).__name__}: {error}"}


def _replay_one(task: dict[str, Any]) -> dict[str, Any]:
    """In the verify's own process: replays the recording to its end."""
    replayer = _native.Replayer(
        task["recording_dir"],
        task["core_path"],
        task["content_path"],
        task["system_dir"],
        obs_height=1,
        obs_width=1,
        crop=None,
        rotate=0,
        interpolation="area",
    )
    try:
        replayer.run_to_end()
    except DesyncError as error:
        found = _DESYNC.search(str(error))
        frame = int(found.group(1)) if found else replayer.frame
        return {"status": Status.DESYNCED.value, "frame": frame, "detail": str(error)}
    finally:
        replayer.close()
    return {"status": Status.VERIFIED.value}


_DESYNC = re.compile(r"replay desynced (?:at frame|between frames \d+ and) (\d+)")
"""The check's frame in a `DesyncError` (gth-record's ``desync_message``)."""
