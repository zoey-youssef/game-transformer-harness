"""Shared fixtures: the test core (docs/libretro.md, "Loading the test core in tests"), the
`rom` lookup every ROM test uses (docs/roms.md), the `core` lookup of tests that run a real
core (docs/testing.md, "ROM tests"), the replay and savestate checks the FBNeo ROM tests share,
the sprite boards' coverage check and the test core's game files."""

import struct
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pytest

from gtharness import _native, bench, cores
from gtharness.env import GAMES_DIR, RetroEnv, core_library
from gtharness.record import Record
from gtharness.shards import SPRITE_VISIBLE, Shard
from testcore_files import build_testcore, write_testcore_files

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
"""The checkout's git-ignored data directory, where `gth cores fetch data` puts the cores."""


@pytest.fixture(scope="session")
def testcore_path() -> Path:
    """The test core's library, built once per session before any test loads it."""
    return build_testcore()


@pytest.fixture
def rom() -> Callable[[str], Path]:
    """``rom(game_id)``: the game's content file in the ROM directory (GTH_ROM_DIR or the user
    config's rom_dir), found by SHA-1. Skips the test when the directory is unset or the file
    isn't in it, so tests that need a user's ROM pass on CI, which has none."""

    def find(game_id: str) -> Path:
        config = _native.GameConfig.load(GAMES_DIR / game_id / "game.toml")
        rom_dir = _native.rom_dir()
        if rom_dir is None:
            pytest.skip(f"{game_id}: no ROM directory (set GTH_ROM_DIR, docs/roms.md)")
        path = config.find_content(rom_dir)
        if path is None:
            pytest.skip(f"{game_id}: {config.content_file} isn't in {rom_dir}")
        return path

    return find


@pytest.fixture
def core() -> Callable[..., Path]:
    """``core(game_id, data_dir=DATA_DIR)``: the game's core in ``data_dir/cores/``. Skips the
    test when it is missing or isn't the build `cores.lock` pins for this platform (a ROM test
    pins values that another build may not reproduce), so a machine with ROMs but no fetched
    core skips rather than fails."""

    def find(game_id: str, data_dir: Path = DATA_DIR) -> Path:
        name = _native.GameConfig.load(GAMES_DIR / game_id / "game.toml").core
        path = core_library(data_dir, name)
        if not path.is_file():
            pytest.skip(
                f"{game_id}: no {path.name} in {path.parent} (gth cores fetch, docs/cores.md)"
            )
        lock = _native.CoresLock.load(cores.LOCK)
        if cores.TARGET not in lock.artifacts(name):
            pytest.skip(
                f"{game_id}: cores.lock pins no {cores.TARGET} build of {name} yet: its release"
                " isn't written into the lock (docs/cores.md)"
            )
        if not lock.pins(name, cores.TARGET, path):
            pytest.skip(f"{game_id}: {path} isn't the build cores.lock pins (gth cores fetch)")
        return path

    return find


# The replay and cold-load check's run: random shots from the reset (attract mode, or play
# where the reset starts a game, as Gunbird's and Strikers 1945's do), a savestate at
# STATE_STEP, then no button held for a while.
FRAMESKIP = 4
SHOT = 1  # flat action: no direction, the shot slot (game.toml: a, or b on gunbird and s1945)
UP_SHOT = 1 * 16 + SHOT  # flat action: up and shot (docs/actions.md)
# Steps from the reset (the PGM BIOS boot first); every game tested animates sprites throughout
# them.
STEPS = 1000
STATE_STEP = 750
FRESH_LOAD = Path(__file__).resolve().parent / "fresh_load.py"


def _no_reward(previous, current) -> float:
    """The games checked have no RAM variables yet, so no reward reads one."""
    return 0.0


@dataclass
class ColdLoad:
    """What `replay_and_cold_load` leaves to the test: the first frame after loading the state,
    settled, in a core of the test's process that ran 3000 frames first, and unsettled in a
    fresh process."""

    warm_first: np.ndarray
    fresh_first_unsettled: np.ndarray


@pytest.fixture
def replay_and_cold_load(rom, core, tmp_path: Path) -> Callable[..., ColdLoad]:
    """``replay_and_cold_load(game_id, obs=..., settle_frames=..., settled_steps=...)``: runs
    STEPS steps of the game, recorded with a check every step, saving a state at STATE_STEP, and
    checks that a savestate loaded into a core gives what the live run did whatever ran before
    the load (docs/performance.md, "FBNeo and savestates"):

    - the game's `settle_frames` is ``settle_frames``;
    - the recording replays to its end in a fresh process (fresh_load.py), with no desync;
    - an environment reset from the state shows the live run's frame at STATE_STEP, in this
      process after the run and in a fresh one;
    - a settled core's first frame after the load is the same in a fresh process as in this
      one, after 3000 other frames;
    - unless ``settled_steps`` is None, the whole savestate ``settled_steps`` steps after the
      load (no button held from STATE_STEP on) is the live run's, in this process and in the
      fresh one.

    ``obs`` is the core's own picture size, so frames compare unresized. Returns the frames the
    tests' checks of why settling is on compare. Skips without the ROM or the pinned core."""

    def check(
        game_id: str, *, obs: tuple[int, int], settle_frames: int, settled_steps: int | None
    ) -> ColdLoad:
        content = rom(game_id)
        core_path = core(game_id)
        data = core_path.parent.parent
        game_toml = GAMES_DIR / game_id / "game.toml"
        game = _native.GameConfig.load(game_toml)
        assert game.settle_frames == settle_frames
        assert settle_frames > 0, "the check compares settled loads with unsettled ones"
        assert settled_steps is None or settled_steps > 0
        held_steps = 1 if settled_steps is None else settled_steps
        env = RetroEnv.from_game(
            game_id,
            data,
            frameskip=FRAMESKIP,
            obs_size=obs,
            action_format="flat",
            reward=_no_reward,
            sticky_prob=0.0,
            max_episode_frames=None,
            noop_max=0,
            later_episodes="reload",
            maxpool=False,
            grayscale=False,
            core_path=core_path,
            record=Record(
                directory=tmp_path / "recordings",
                recorder="scripted",
                player="scripted",
                license="CC0-1.0",
                checks_every=1,
            ),
        )
        rng = np.random.default_rng(0)
        try:
            env.reset()
            for step in range(STEPS):
                if step == STATE_STEP:
                    state = env.save_state()
                if STATE_STEP <= step < STATE_STEP + held_steps:
                    observation, *_ = env.step(0)
                    if step == STATE_STEP:
                        live = observation
                    if settled_steps is not None and step == STATE_STEP + settled_steps - 1:
                        live_settled_state = env.save_state()
                else:
                    env.step(int(rng.choice([0, SHOT, UP_SHOT])))
            # In this process, after everything above: the reset from the state shows what the
            # live run did. It ends the recording and starts another.
            observation, _ = env.reset(options={"state": state})
            np.testing.assert_array_equal(observation, live)
        finally:
            env.close()
        recording = env.recordings[0]

        # And this process's first frame after loading the state, with its history, for the
        # fresh process to match, and its savestate settled_steps steps later.
        warm = _native.Core(
            core_path,
            content,
            data / "system",
            game.core_options,
            game.settle_frames,
            *obs,
            game.crop,
            game.orientation,
            "area",
            False,
            False,
        )
        try:
            warm.step(3000, 0, 0.0)
            warm.unserialize(state)
            warm_first = warm.step(1, 0, 0.0)
            if settled_steps is not None:
                warm.step(settled_steps * FRAMESKIP - 1, 0, 0.0)
                warm_settled_state = warm.serialize()
        finally:
            warm.close()

        out = tmp_path / "fresh"
        out.mkdir()
        (out / "state").write_bytes(state)
        run = subprocess.run(
            [
                sys.executable,
                str(FRESH_LOAD),
                game_id,
                str(recording),
                str(core_path),
                str(content),
                str(out),
                str(FRAMESKIP),
                *map(str, obs),
                str(0 if settled_steps is None else settled_steps * FRAMESKIP),
                str(game_toml),
            ],
            capture_output=True,
            text=True,
        )
        # A desync raises DesyncError in the replay, naming its frame.
        assert run.returncode == 0, run.stderr
        replayed, frames = map(int, run.stdout.split())
        assert replayed == frames == (STEPS + 1) * FRAMESKIP, "the reset's frames, then the steps'"

        np.testing.assert_array_equal(np.load(out / "fresh-reset.npy"), live)
        np.testing.assert_array_equal(np.load(out / f"fresh-first-{settle_frames}.npy"), warm_first)
        if settled_steps is not None:
            assert warm_settled_state == live_settled_state, "this process's state after the load"
            fresh_settled_state = (out / "fresh-settled-state").read_bytes()
            assert fresh_settled_state == live_settled_state, (
                "the fresh process's state after the load"
            )
        return ColdLoad(warm_first, np.load(out / "fresh-first-0.npy"))

    return check


@pytest.fixture
def play_replays(rom, core, tmp_path: Path) -> Callable[[str], None]:
    """``play_replays(game_id)``: the benchmark's determinism check (docs/performance.md), which
    coins and starts a game, so its recording covers play, not only attract mode: 4000 frames
    replay in a fresh process with no desync. Skips without the ROM or the pinned core."""

    def check(game_id: str) -> None:
        content = rom(game_id)
        data = core(game_id).parent.parent
        target = bench.game_target(game_id, data, content.parent)
        result = bench.determinism(target, 4000, tmp_path, seed=0)
        assert result["desync"] is None, result["desync"]
        assert result["replayed"] == result["frames"]

    return check


class SpriteCoverage:
    """The sprite boards' coverage check (docs/recording-format.md, "Sprite labels"): the
    pixels sprites drew in each sample's frame must lie in the visible boxes of the frame's
    sprite list. A board read at the wrong timing labels each frame with its neighbour's list
    (a read after frame f is the one before frame f + 1), so `score` also scores the lists one
    frame either way: shift +1 is what a board read after the frame would label a
    before-frame board's frame with, and shift -1 the converse. The right timing covers best.

    The sprite pixels come from the board's owner plane (`from_plane`) or from the frame drawn
    with and without sprites (`from_pair`). Frames and planes must be native: the shard
    exported with ``crop=None``, ``orientation=0`` and ``obs_size`` the board's screen."""

    @staticmethod
    def from_plane(planes: np.ndarray, codes: dict) -> np.ndarray:
        """``bool[..., height, width]``: where a sprite drew last in owner planes ``planes``
        (`Shard.sprite_masks`): a code from ``first_sprite`` on that isn't a layer's."""
        layers = [int(code) for code in codes["layers"].values()]
        return (
            (planes >= int(codes["first_sprite"]))
            & (planes != int(codes["backdrop"]))
            & ~np.isin(planes, layers)
        )

    @staticmethod
    def from_pair(with_sprites: np.ndarray, without: np.ndarray) -> np.ndarray:
        """``bool[..., height, width]``: where ``[..., height, width, 3]`` frames drawn with
        sprites differ in any channel from the same frames drawn without them."""
        return (with_sprites != without).any(-1)

    @staticmethod
    def boxes(sprites: np.ndarray, shape: tuple[int, int]) -> np.ndarray:
        """``bool[height, width]``: the union of the list's visible boxes, clipped to the
        screen."""
        mask = np.zeros(shape, bool)
        for sprite in sprites:
            if sprite["flags"] & SPRITE_VISIBLE:
                x, y = int(sprite["x"]), int(sprite["y"])
                w, h = int(sprite["width"]), int(sprite["height"])
                mask[max(y, 0) : max(y + h, 0), max(x, 0) : max(x + w, 0)] = True
        return mask

    def score(
        self, shard: Shard, pixels: np.ndarray, shifts: tuple[int, ...] = (-1, 0, 1)
    ) -> dict[int, float]:
        """``{shift: coverage}``: the fraction of the sprite pixels ``pixels[i]`` of every
        sample ``i`` inside the boxes of frame index ``episode_frame[i] - 1 + shift`` (shift
        0: the sample's own list, `Shard.sample_sprites`). Samples whose shifted frames fall
        outside the shard are left out of every shift, so the scores compare like with like."""
        width, height = shard.sprite_screen
        assert pixels.shape == (len(shard), height, width), "native frames, one per sample"
        records = np.concatenate([shard.sprite_chunk(c) for c in range(shard.sprite_chunks)])
        offsets = shard.sprite_offsets.astype(np.int64)
        frames = len(offsets) - 1
        cache: dict[int, np.ndarray] = {}

        def boxes(frame: int) -> np.ndarray:
            if frame not in cache:
                cache[frame] = self.boxes(
                    records[offsets[frame] : offsets[frame + 1]], (height, width)
                )
            return cache[frame]

        inside = dict.fromkeys(shifts, 0)
        total = 0
        for i, shown in enumerate(shard.episode_frame.astype(np.int64) - 1):
            if not all(0 <= shown + shift < frames for shift in shifts):
                continue
            total += int(pixels[i].sum())
            for shift in shifts:
                inside[shift] += int((pixels[i] & boxes(int(shown) + shift)).sum())
            for frame in [f for f in cache if f < shown + min(shifts)]:
                del cache[frame]
        assert total > 0, "no sprite pixels to check"
        return {shift: inside[shift] / total for shift in shifts}


@pytest.fixture
def sprite_coverage() -> SpriteCoverage:
    """The sprite boards' coverage check: see `SpriteCoverage`."""
    return SpriteCoverage()


@pytest.fixture
def testcore_data(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A data directory with the test core game's BIOS files, and GTH_ROM_DIR pointing at a
    ROM directory with its content and parent set (`write_testcore_files`)."""
    data, roms = write_testcore_files(tmp_path)
    monkeypatch.setenv("GTH_ROM_DIR", str(roms))
    return data


@pytest.fixture
def zstd_raw_frame() -> Callable[[bytes], bytes]:
    """``zstd_raw_frame(data)``: ``data`` as a zstd frame, for tests that rewrite a
    recording's files (Python 3.12 has no zstd module)."""
    return _zstd_raw_frame


def _zstd_raw_frame(data: bytes) -> bytes:
    """``data`` as a zstd frame of raw (uncompressed) blocks (RFC 8878): single segment, a
    4-byte content size, no checksum."""
    frame = struct.pack("<IBI", 0xFD2FB528, 0b1010_0000, len(data))
    blocks = [data[i : i + 128 * 1024] for i in range(0, len(data), 128 * 1024)] or [b""]
    for i, block in enumerate(blocks):
        last = int(i == len(blocks) - 1)
        frame += (len(block) << 3 | last).to_bytes(3, "little") + block
    return frame


@pytest.fixture
def rlu_file() -> Callable[..., Path]:
    """Writes a synthetic RL Unplugged Atari file (docs/recording-format.md, "RL Unplugged"):
    ``rlu_file(path, episodes, gzipped=True)``, each episode a dict of the per-step
    ``frames`` (``uint8[steps, height, width]``, written as 8-bit gray PNGs), ``actions``,
    ``clipped_rewards``, ``unclipped_rewards`` and ``discounts``, and the per-episode
    ``checkpoint_idx`` and ``episode_idx``, as one gzipped TFRecord of ``tf.train.Example``
    records."""
    return _write_rlu_file


def _write_rlu_file(path: Path, episodes: list[dict], gzipped: bool = True) -> Path:
    import gzip

    records = b"".join(_tfrecord(_rlu_example(episode)) for episode in episodes)
    path.write_bytes(gzip.compress(records) if gzipped else records)
    return path


def _rlu_example(episode: dict) -> bytes:
    features = [
        ("observations", 1, [_png_gray(frame) for frame in episode["frames"]]),
        ("actions", 3, [int(a) for a in episode["actions"]]),
        ("clipped_rewards", 2, [float(r) for r in episode["clipped_rewards"]]),
        ("unclipped_rewards", 2, [float(r) for r in episode["unclipped_rewards"]]),
        ("discounts", 2, [float(d) for d in episode["discounts"]]),
        ("checkpoint_idx", 3, [int(episode["checkpoint_idx"])]),
        ("episode_idx", 3, [int(episode["episode_idx"])]),
        ("episode_return", 2, [float(np.sum(episode["unclipped_rewards"]))]),
    ]
    entries = b""
    for name, kind, values in features:
        if kind == 1:
            body = b"".join(_pb_bytes(1, value) for value in values)
        elif kind == 2:
            body = _pb_bytes(1, struct.pack(f"<{len(values)}f", *values))
        else:
            body = _pb_bytes(1, b"".join(_varint(v & (2**64 - 1)) for v in values))
        entry = _pb_bytes(1, name.encode()) + _pb_bytes(2, _pb_bytes(kind, body))
        entries += _pb_bytes(1, entry)
    return _pb_bytes(1, entries)


def _varint(value: int) -> bytes:
    out = bytearray()
    while value >= 0x80:
        out.append(value & 0x7F | 0x80)
        value >>= 7
    out.append(value)
    return bytes(out)


def _pb_bytes(number: int, data: bytes) -> bytes:
    return _varint(number << 3 | 2) + _varint(len(data)) + data


def _png_gray(frame: np.ndarray) -> bytes:
    """An 8-bit gray PNG, rows alternating filters 0 (none) and 1 (sub)."""
    import zlib

    height, width = frame.shape
    rows = b""
    for y, row in enumerate(frame.astype(np.int16)):
        if y % 2:
            rows += (
                b"\x01" + ((row - np.concatenate([[0], row[:-1]])) % 256).astype(np.uint8).tobytes()
            )
        else:
            rows += b"\x00" + row.astype(np.uint8).tobytes()

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    header = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", header)
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


def _crc32c_table() -> list[int]:
    table = []
    for i in range(256):
        crc = i
        for _ in range(8):
            crc = (crc >> 1) ^ 0x82F63B78 if crc & 1 else crc >> 1
        table.append(crc)
    return table


_CRC32C = _crc32c_table()


def _masked_crc32c(data: bytes) -> int:
    crc = 0xFFFFFFFF
    for byte in data:
        crc = _CRC32C[(crc ^ byte) & 0xFF] ^ (crc >> 8)
    crc ^= 0xFFFFFFFF
    return (((crc >> 15) | (crc << 17)) + 0xA282EAD8) & 0xFFFFFFFF


def _tfrecord(data: bytes) -> bytes:
    length = struct.pack("<Q", len(data))
    return (
        length
        + struct.pack("<I", _masked_crc32c(length))
        + data
        + struct.pack("<I", _masked_crc32c(data))
    )
