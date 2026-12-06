"""RL Unplugged's Atari episodes (Gulcehre et al. 2020, gs://rl_unplugged/atari_episodes_ordered)
into training shards (docs/recording-format.md, "Imported datasets", "RL Unplugged").

RL Unplugged republishes DQN-Replay (same agents, same transitions) as one gzipped TFRecord
file per run and checkpoint, ``<Game>/run_<N>-<NNNNN>-of-<MMMMM>``, holding one
``tf.train.Example`` per episode in the order the agent played them. The Rust reader
(`gtharness._native.read_rlu_slice`) inflates the file, checks its records and decodes the
slice's PNG frames; this module decides what the steps mean (padding, episode starts, action
mapping) and writes the shards with `gtharness._native.write_dataset_shard`.

An import takes a contiguous slice of the file's steps (counted over its records in order)
and writes one shard per episode piece.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt

from gtharness import _native
from gtharness._args import add_games_dir
from gtharness.env import GAMES_DIR
from gtharness.errors import ConfigError, HarnessError
from gtharness.importers import dqn_replay
from gtharness.importers.dqn_replay import FPS, FRAMESKIP, STICKY_ACTION_PROBABILITY, ImportResult
from gtharness.shards import Shard

NAME = "RL Unplugged"
BUCKET = "gs://rl_unplugged/atari_episodes_ordered"
PADDING = dqn_replay.PADDING
"""Zero steps that start the run's first episode (checkpoint 0, episode 0), the one episode
whose Dopamine padding RL Unplugged kept."""
RAM_NAMES = ("reward", "terminal", "unclipped_reward")
_FILE = re.compile(r"run_(\d+)-(\d{5})-of-(\d{5})")


@dataclass(frozen=True)
class Source:
    """One file: ``path`` is ``.../<game>/run_<run>-<file:05>-of-<files:05>``."""

    path: Path
    game: str
    run: int
    file: int
    """The file's number, which is its DQN-Replay checkpoint's."""

    @property
    def source_id(self) -> str:
        return f"rlu-{self.game}-{self.run}-ckpt{self.file}"


def source(path: str | os.PathLike[str]) -> Source:
    """The RL Unplugged Atari file ``path``, after checking its name and that it exists.

    Raises:
        ConfigError: if the name isn't ``run_<N>-<NNNNN>-of-<MMMMM>`` in a game's directory,
            or the file is missing."""
    resolved = Path(path).resolve()
    match = _FILE.fullmatch(resolved.name)
    if not match or not resolved.parent.name:
        raise ConfigError(f"{resolved} isn't an RL Unplugged <Game>/run_N-NNNNN-of-MMMMM file")
    if not resolved.is_file():
        raise ConfigError(f"missing RL Unplugged file: {resolved}")
    return Source(resolved, resolved.parent.name, int(match[1]), int(match[2]))


def import_slice(
    src: Source,
    out_dir: str | os.PathLike[str],
    *,
    game_id: str,
    start: int,
    count: int,
    chunk_samples: int,
    games_dir: str | os.PathLike[str] = GAMES_DIR,
) -> ImportResult:
    """Writes the steps ``start`` to ``start + count`` of ``src`` (counted over its episodes
    in file order) as shards in ``out_dir``, ``<source_id>_<first step:07>.npz``, one per
    episode piece, for the harness game ``game_id`` (an ``atari-<rom>`` id whose
    ``atari_minimal_actions`` the dataset's actions index).

    Raises:
        ConfigError: if the file doesn't fit the format or ends before the slice, a reward
            isn't a whole number, an action isn't in the minimal set, a padding step isn't
            zero, another episode starts with a step that looks like padding, a record's
            checkpoint isn't the file's, the slice is all padding, the game has no minimal
            set, or a shard already exists. All of these are checked before anything is
            written."""
    if count < 1 or start < 0:
        raise ConfigError(f"the slice needs start >= 0 and count >= 1, not {start}, {count}")
    config = _native.GameConfig.load(Path(games_dir) / game_id / "game.toml")
    minimal = config.atari_minimal_actions
    if not minimal:
        raise ConfigError(f"{game_id} has no atari_minimal_actions: not an Atari game")
    flat_of = np.array([config.from_atari(atari) for atari in minimal], dtype=np.int64)
    decoded = np.array([config.decode(int(a)) for a in flat_of], dtype=np.uint8).reshape(-1, 2)

    pieces = []
    padding_total = 0
    for episode in _native.read_rlu_slice(src.path, start, count):
        piece = _piece(episode, src.file, len(minimal), game_id)
        padding_total += piece.padding
        if piece.samples:
            pieces.append(piece)
    if not pieces:
        raise ConfigError(f"steps {start} to {start + count} are all padding")
    out = Path(out_dir)
    paths = [out / f"{src.source_id}_{piece.first:07}.npz" for piece in pieces]
    existing = [str(path) for path in paths if path.exists()]
    if existing:
        raise ConfigError(f"shards already exist: {existing}")
    out.mkdir(parents=True, exist_ok=True)
    for piece, path in zip(pieces, paths, strict=True):
        meta = {
            "source_id": src.source_id,
            "episode_id": piece.episode_idx,
            "game_id": game_id,
            "fps": FPS,
            "frameskip": FRAMESKIP,
            "obs_size": list(piece.frames.shape[1:3]),
            "crop": None,
            "orientation": 0,
            "interpolation": "area",
            "maxpool": True,
            "grayscale": True,
            "ram_names": list(RAM_NAMES),
            "terminated": bool(piece.terminal[-1]),
            "dataset": {
                "name": NAME,
                "url": f"{BUCKET}/{src.game}/{src.path.name}",
                "game": src.game,
                "run": src.run,
                "file": src.file,
                "checkpoint": piece.checkpoint_idx,
                "record": piece.record,
                "episode_length": piece.length,
                "first": piece.first,
                "first_episode_step": piece.first_episode_step,
                "episode_start_known": piece.start_known,
                "sticky_action_probability": STICKY_ACTION_PROBABILITY,
                "reward_clip": [-1, 1],
                "palette": "ale",
            },
        }
        _native.write_dataset_shard(
            path,
            json.dumps(meta),
            frames=np.ascontiguousarray(piece.frames),
            direction=np.ascontiguousarray(decoded[piece.action, 0]),
            buttons=np.ascontiguousarray(decoded[piece.action, 1]),
            ram=np.stack([piece.reward, piece.terminal, piece.unclipped], axis=1).astype(np.int64),
            episode_frame=(FRAMESKIP * piece.step).astype(np.uint64),
            segment=np.zeros(piece.samples, dtype=np.uint32),
            chunk_samples=chunk_samples,
        )

    def joined(name: str) -> npt.NDArray[Any]:
        return np.concatenate([getattr(piece, name) for piece in pieces])

    reward = joined("reward")
    return ImportResult(
        shards=paths,
        samples=len(reward),
        padding=padding_total,
        terminals=int(joined("terminal").sum()),
        reward_sum=float(reward.sum()),
        expected={
            "frame": joined("frames"),
            "action": flat_of[joined("action")],
            "reward": reward,
            "episode_frame": (FRAMESKIP * joined("step")).astype(np.uint64),
            "terminal": joined("terminal"),
            "unclipped_reward": joined("unclipped"),
        },
    )


@dataclass
class _Piece:
    """One episode's samples in the slice, padding dropped."""

    record: int
    episode_idx: int
    checkpoint_idx: int
    length: int
    first: int
    """The file step of the first sample."""
    first_episode_step: int
    """The first sample's step in the episode's record (padding included)."""
    start_known: bool
    padding: int
    frames: npt.NDArray[np.uint8]
    action: npt.NDArray[np.int64]
    reward: npt.NDArray[np.float64]
    unclipped: npt.NDArray[np.float64]
    terminal: npt.NDArray[np.bool_]
    step: npt.NDArray[np.int64]
    """Agent steps since the episode's start (its record's start when that is unknown)."""

    @property
    def samples(self) -> int:
        return len(self.action)


def _piece(episode: dict[str, Any], file: int, n_actions: int, game_id: str) -> _Piece:
    offset = int(episode["offset"])
    steps = len(episode["actions"])
    in_record = offset + np.arange(steps)
    action = episode["actions"].astype(np.int64)
    reward = episode["clipped_rewards"].astype(np.float64)
    unclipped = episode["unclipped_rewards"].astype(np.float64)
    terminal = episode["discounts"] == 0
    frames = episode["frames"]
    checkpoint, index = int(episode["checkpoint_idx"]), int(episode["episode_idx"])
    if checkpoint != file:
        raise ConfigError(
            f"record {episode['record']} is checkpoint {checkpoint}'s, not file {file}'s: "
            "a renamed or misfiled file"
        )
    # A padding step: an all-zero frame (never one after AtariPreprocessing), NOOP, no reward.
    zero = ~frames.reshape(steps, -1).any(axis=1)
    zero &= (action == 0) & (reward == 0) & (unclipped == 0) & ~terminal
    padded = checkpoint == 0 and index == 0
    padding = in_record < PADDING if padded else np.zeros(steps, dtype=bool)
    if np.any(padding & ~zero):
        at = int(episode["first"]) + int(in_record[np.argmax(padding & ~zero)])
        raise ConfigError(f"step {at} should be Dopamine's zero padding and isn't")
    if not padded and offset == 0 and zero[0]:
        # Refused rather than imported as real steps: the padding rule doesn't hold here.
        raise ConfigError(
            f"step {int(episode['first'])} (episode {index}'s first) looks like Dopamine's "
            "zero padding, which only the run's first episode should have"
        )
    keep = ~padding
    for name, values in (("clipped", reward), ("unclipped", unclipped)):
        if np.any(values != np.round(values)):
            raise ConfigError(f"a {name} reward isn't a whole number: the column is int64")
    if np.any((action[keep] < 0) | (action[keep] >= n_actions)):
        raise ConfigError(f"an action isn't in {game_id}'s minimal set of {n_actions}")
    kept = in_record[keep]
    return _Piece(
        record=int(episode["record"]),
        episode_idx=index,
        checkpoint_idx=checkpoint,
        length=int(episode["length"]),
        first=int(episode["first"]) + int(kept[0]) if len(kept) else -1,
        first_episode_step=int(kept[0]) if len(kept) else -1,
        # A checkpoint's first episode after the run's first began in the checkpoint before.
        start_known=not (checkpoint > 0 and index == 0),
        padding=int(padding.sum()),
        frames=frames[keep],
        action=action[keep],
        reward=reward[keep],
        unclipped=unclipped[keep],
        terminal=terminal[keep],
        step=kept - (PADDING if padded else 0),
    )


def verify(result: ImportResult) -> dict[str, Any]:
    """`dqn_replay.verify` (the samples read back through the training windows against the
    source), plus the shards' ``unclipped_reward`` column against the source's."""
    report = dqn_replay.verify(result)
    unclipped = []
    for path in result.shards:
        with Shard(path) as shard:
            unclipped.append(shard.ram[:, RAM_NAMES.index("unclipped_reward")])
    report["checks"]["unclipped_reward"] = np.array_equal(
        np.concatenate(unclipped), result.expected["unclipped_reward"]
    )
    report["ok"] = all(report["checks"].values())
    report["source_unclipped_reward_sum"] = float(result.expected["unclipped_reward"].sum())
    return report


def add_parser(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Adds ``gth import-rlu`` to the ``gth`` command line."""
    parser = commands.add_parser(
        "import-rlu",
        help="write a slice of an RL Unplugged Atari file as training shards",
        description="Writes the steps START to START + COUNT (over the file's episodes in "
        "order) of one RL Unplugged atari_episodes_ordered file as shards in OUT, one per "
        "episode piece (docs/recording-format.md, 'RL Unplugged'), and prints a JSON summary. "
        "With --verify, reads them back through the training windows and compares them with "
        "the source. Exit status: 0 when written (and verified), 1 when the verification "
        "differs, 2 on a usage or config error.",
    )
    parser.add_argument("file", type=Path, help="a downloaded <Game>/run_N-NNNNN-of-MMMMM file")
    parser.add_argument(
        "--game", required=True, help="the harness game id, e.g. atari-pong (its minimal set)"
    )
    parser.add_argument("--start", type=int, required=True, help="first step, from 0")
    parser.add_argument("--count", type=int, required=True, help="steps in the slice")
    parser.add_argument("--out", type=Path, required=True, help="directory for the shards")
    parser.add_argument("--chunk-samples", type=int, required=True, help="samples per frame chunk")
    parser.add_argument("--verify", action="store_true", help="read the shards back and compare")
    add_games_dir(parser)


def main(args: argparse.Namespace) -> int:
    """Runs ``gth import-rlu``; returns its exit status."""
    try:
        result = import_slice(
            source(args.file),
            args.out,
            game_id=args.game,
            start=args.start,
            count=args.count,
            chunk_samples=args.chunk_samples,
            games_dir=args.games_dir,
        )
        report = result.summary()
        report["unclipped_reward_sum"] = float(result.expected["unclipped_reward"].sum())
        if args.verify:
            report["verify"] = verify(result)
    except (HarnessError, ValueError, OverflowError) as error:
        print(f"gth import-rlu: {error}", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    return 1 if args.verify and not report["verify"]["ok"] else 0
