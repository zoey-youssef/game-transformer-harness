"""games/robo-aleste, a Sega CD disc, on the real core with the user's disc and BIOS
(docs/games.md, "Discs"): the audit, a random-play capture through the reset into stage 1
that replays, and savestates taken while the drive reads, which a fresh core continues with
the same frames, RAM and CD state.
Skips without the disc, the BIOS or the pinned core, as on CI (docs/testing.md).

Robo Aleste is held out of every training set (games/robo-aleste/README.md): these tests only
check that the harness runs it."""

import hashlib

import numpy as np
import pytest

from gtharness import _native
from gtharness.capture import capture
from gtharness.cli import audit
from gtharness.env import GAMES_DIR
from gtharness.record import Replayer

GAME = "robo-aleste"
FRAMES = 3000
OBS = (84, 84)
SYSTEM_RAM = 2  # RETRO_MEMORY_SYSTEM_RAM
# The CD drive's status, the high byte of the gate array's word at $FF8038 (gpgx cdd.c):
# CD_PLAY (1) while it reads, data or audio; CD_SEEK (2) while it seeks.
CDD_STATUS = 0x38 + 1  # the high byte of a host-order (little-endian here) word
CD_PLAY, CD_SEEK = 1, 2
MODE = 0x02  # $FF8002's low byte (docs/libretro.md): bit 2 set in 1M word RAM mode


@pytest.fixture
def disc(rom, core):
    """The disc's cue sheet, the core and the data directory; skips without the BIOS."""
    cue = rom(GAME)
    core_path = core(GAME)
    data = core_path.parent.parent
    config = _native.GameConfig.load(GAMES_DIR / GAME / "game.toml")
    missing = config.missing_bios(data / "system")
    if missing:
        pytest.skip(f"{GAME}: {missing} not in {data / 'system'} (docs/roms.md)")
    return cue, core_path, data, config


def test_the_audit_finds_the_disc_and_bios(disc):
    cue, _, data, _ = disc
    report = audit(data, cue.parent, GAMES_DIR, [GAME])
    files = report["games"][GAME]["files"]
    assert report["games"][GAME]["status"] == "ok", files
    assert [file["role"] for file in files] == ["content"] + ["track"] * 17 + ["bios"]


def load(disc) -> _native.Core:
    cue, core_path, data, config = disc
    return _native.Core(
        core_path, cue, data / "system", config.core_options, config.settle_frames,
        *OBS, None, 0, "area", False, False,
    )  # fmt: skip


def frame(core: _native.Core) -> str:
    return hashlib.sha1(np.asarray(core.native_frame()).tobytes()).hexdigest()


def fingerprint(core: _native.Core) -> str:
    """The frame, the work RAM, the CD side's registers and its word RAM in the current mode.
    The other mode's buffer is stale: the core copies the current one over it on every switch
    (gpgx scd.c `word_ram_switch`) and saves only the current one in states."""
    regs = core.memory(_native.MEMORY_SCD_REGS)
    one_megabit = regs[MODE] & 0x04
    word_ram = _native.MEMORY_SCD_WORD_RAM_1M if one_megabit else _native.MEMORY_SCD_WORD_RAM_2M
    parts = [np.asarray(core.native_frame()).tobytes(), core.memory(SYSTEM_RAM), regs]
    return hashlib.sha1(b"".join([*parts, core.memory(word_ram)])).hexdigest()


AFTER = 300
"""Frames run on from each state."""


_MID_READ: dict[str, tuple] = {}
"""`mid_read`'s run, made once per session: it takes about 20 s."""


@pytest.fixture
def mid_read(rom, core):
    """From power-on through the reset, then random buttons and directions held a few frames
    each (no Start): the masks, a state at every 75th or later frame where the drive reads or
    seeks while stage 1 loads (after the last Start of the reset) or in play, and each frame's
    `frame` and `fingerprint`. Asserts that some states were taken during reads, while loading
    and in play."""
    cue = rom(GAME)
    core_path = core(GAME)
    data = core_path.parent.parent
    config = _native.GameConfig.load(GAMES_DIR / GAME / "game.toml")
    if config.missing_bios(data / "system"):
        pytest.skip(f"{GAME}: the BIOS isn't in {data / 'system'} (docs/roms.md)")
    if GAME not in _MID_READ:
        _MID_READ[GAME] = _run_mid_read((cue, core_path, data, config))
    return _MID_READ[GAME]


def _run_mid_read(disc):
    config = disc[3]
    script = [mask for mask, frames in config.reset_inputs for _ in range(frames)]
    rng = np.random.default_rng(3)
    masks = script + np.repeat(rng.integers(0, 1 << 12, 100) & ~(1 << 3), 6).tolist()
    states, statuses, frames, prints = {}, [], [], []
    running = load(disc)
    try:
        for number, mask in enumerate(masks, 1):
            running.step(1, mask, 0.0)
            frames.append(frame(running))
            prints.append(fingerprint(running))
            status = running.memory(_native.MEMORY_SCD_REGS)[CDD_STATUS]
            statuses.append(status)
            loading = len(script) - 600 < number <= len(script) - 300
            reading = status in (CD_PLAY, CD_SEEK) and (loading or number > len(script))
            spaced = not states or number - max(states) >= 75
            if reading and spaced and number + AFTER <= len(masks):
                states[number] = (running.serialize(), status)
    finally:
        running.close()
    read = [number for number, (_, status) in states.items() if status == CD_PLAY]
    in_load = [number for number in read if number <= len(script)]
    assert in_load and len(read) >= 3, (sorted(states), statuses[len(script) - 600 :][:50])
    return disc, masks, states, frames, prints


def rerun(mid_read, measure) -> dict[int, list[str]]:
    """Each state of `mid_read`, loaded into a fresh core and run on: `measure` of each frame."""
    disc, masks, states, _, _ = mid_read
    fresh = load(disc)
    try:
        runs = {}
        for number, (state, _) in states.items():
            fresh.unserialize(state)
            runs[number] = []
            for mask in masks[number : number + AFTER]:
                fresh.step(1, mask, 0.0)
                runs[number].append(measure(fresh))
        return runs
    finally:
        fresh.close()


def test_frames_after_a_load_mid_read_are_the_same(mid_read):
    """A fresh core, loading a state saved while the drive reads, shows the frames the run that
    saved it went on to show."""
    frames = mid_read[3]
    for number, run in rerun(mid_read, frame).items():
        assert run == frames[number : number + AFTER], number


def test_a_load_mid_read_continues_exactly(mid_read):
    """Everything the core shows, RAM and CD registers included, matches after a load: the state
    has the main 68000's bus refresh counter, which times the two CPUs (docs/cores.md, "Forks")."""
    prints = mid_read[4]
    for number, run in rerun(mid_read, fingerprint).items():
        assert run == prints[number : number + AFTER], number


def test_a_load_mid_read_brings_back_every_byte_of_the_state(mid_read):
    """The version register too, whose "no CD unit" bit upstream's load sets on a Mega-CD. All in
    one open core, which plays the run again and saves before it has loaded anything: a state holds
    host pointers, so another core, whose library may be elsewhere in memory, saves it again with
    other bytes."""
    disc, masks, states, _, _ = mid_read
    core = load(disc)
    try:
        for number, mask in enumerate(masks[: max(states)], 1):
            core.step(1, mask, 0.0)
            if number not in states:
                continue
            state = core.serialize()
            for other in masks[number : number + 7]:
                core.step(1, other, 0.0)
            core.unserialize(state)
            again = core.serialize()
            assert [i for i in range(len(state)) if state[i] != again[i]] == [], number
    finally:
        core.close()


def test_a_random_play_capture_replays_without_desync(disc, tmp_path):
    cue, core_path, data, _ = disc
    path = capture(
        GAME,
        data,
        tmp_path,
        script="random-play",
        frames=FRAMES,
        frameskip=1,
        seed=0,
        license="CC0-1.0",
        checks_every=60,
        rom_dir=cue.parent,
        core_path=core_path,
    )
    replay = Replayer(path, core_path, cue, data / "system", *OBS, None, 0, "area")
    try:
        assert len(replay.meta_toml) > 0
        # A desync check fails with DesyncError at its frame; there is none.
        assert replay.run_to_end() == replay.frames
        assert replay.frames >= FRAMES
    finally:
        replay.close()
