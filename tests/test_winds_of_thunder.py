"""games/winds-of-thunder, a PC Engine CD disc, on the real core with its disc and the System
Card (docs/games.md, "Discs"): the audit, the reset into the first stage, savestates taken in
the stage and while the drive reads, which a fresh core continues exactly, and 3,000 frames of
random play that replay and dump. Skips without the disc, the System Card or the pinned core, as
on CI (docs/testing.md)."""

import hashlib

import numpy as np
import pytest

from gtharness import _native, dump
from gtharness.cli import audit
from gtharness.dump import pce
from gtharness.env import GAMES_DIR, RetroEnv
from gtharness.record import Record, Replayer
from gtharness.rewards import no_reward

GAME = "winds-of-thunder"
FRAMES = 3000
OBS = (84, 84)
UP, DOWN, RIGHT = 1 << 4, 1 << 5, 1 << 7
SHOT, BOMB = 1 << 0, 1 << 8  # RetroPad B (button II) and A (button I)


@pytest.fixture
def disc(rom, core):
    """The disc's cue sheet, the core, the data directory and the game; skips without the
    System Card."""
    cue = rom(GAME)
    core_path = core(GAME)
    data = core_path.parent.parent
    config = _native.GameConfig.load(GAMES_DIR / GAME / "game.toml")
    missing = config.missing_bios(data / "system")
    if missing:
        pytest.skip(f"{GAME}: {missing} not in {data / 'system'} (docs/roms.md)")
    return cue, core_path, data, config


def load(disc) -> _native.Core:
    cue, core_path, data, config = disc
    return _native.Core(
        core_path, cue, data / "system", config.core_options, config.settle_frames,
        *OBS, None, 0, "area", False, False,
    )  # fmt: skip


def fingerprint(core: _native.Core, state: bytes) -> str:
    """The frame and the whole savestate: the CPU, video, sound, all RAM and the CD drive."""
    return hashlib.sha1(np.asarray(core.native_frame()).tobytes() + state).hexdigest()


def state_value(state: bytes, name: bytes) -> int:
    """The number the core's state holds as ``name``: a length byte, the name, a u32 size, the
    value."""
    entry = bytes([len(name)]) + name
    assert state.count(entry) == 1, name
    at = state.index(entry) + len(entry)
    size = int.from_bytes(state[at : at + 4], "little")
    assert size <= 4, name
    return int.from_bytes(state[at + 4 : at + 4 + size], "little", signed=True)


def sectors_left(state: bytes) -> int:
    """The sectors of data the drive still has to read. Above 0 from the read command on, so also
    while the drive seeks."""
    return state_value(state, b"SectorCount")


def hud(core: _native.Core) -> bytes:
    """Rows 8 to 15 of the picture: part of the frame around the stage's score and gauges, which
    stays the same as long as the stage is on screen."""
    return np.asarray(core.native_frame())[8:16].tobytes()


def test_the_audit_finds_the_disc_and_the_system_card(disc):
    cue, _, data, _ = disc
    report = audit(data, cue.parent, GAMES_DIR, [GAME])
    files = report["games"][GAME]["files"]
    assert report["games"][GAME]["status"] == "ok", files
    assert [file["role"] for file in files] == ["content"] + ["track"] * 23 + ["bios"]


def test_the_reset_ends_where_the_ship_answers(disc):
    """The d-pad, the shot and the bomb each change the picture within 10 frames of the reset's
    end, and the bomb isn't the shot."""
    pictures = {}
    core = load(disc)
    try:
        core.run_inputs(disc[3].reset_inputs)
        state = core.serialize()
        for buttons in (0, RIGHT, SHOT, BOMB):
            core.unserialize(state)
            core.run_inputs([(buttons, 10)])
            pictures[buttons] = np.asarray(core.native_frame()).tobytes()
    finally:
        core.close()
    assert len(set(pictures.values())) == 4


AFTER = 300
"""Frames run on from each state."""
IN_STAGE = range(3500, 4701, 300)
"""Frames from power-on at which a state is saved in the stage, with the ship alive."""


def test_a_load_continues_exactly(disc):
    """From power-on through the reset, then random buttons and directions (no Run, which
    pauses). States are saved in the stage (`IN_STAGE`), and at every 60th or later frame where
    the drive reads data: as the disc boots, as the stage loads, and after the GAME OVER that
    the random play reaches. Each state, loaded into a fresh core, goes on to the same
    frames and the same savestates, byte for byte, as the run that saved it."""
    script = [mask for mask, frames in disc[3].reset_inputs for _ in range(frames)]
    rng = np.random.default_rng(3)
    random = rng.integers(0, 1 << 12, 400) & ~(1 << 2) & ~(1 << 3)
    masks = (script + np.repeat(random, 6).tolist())[: len(script) + 2100]
    in_stage, reading, huds, prints = {}, {}, {}, []
    running = load(disc)
    try:
        for number, mask in enumerate(masks, 1):
            running.step(1, mask, 0.0)
            state = running.serialize()
            prints.append(fingerprint(running, state))
            huds[number] = hud(running)
            if number in IN_STAGE:
                in_stage[number] = state
            spaced = not reading or number - max(reading) >= 60
            if sectors_left(state) > 0 and spaced and number + AFTER <= len(masks):
                reading[number] = state
    finally:
        running.close()

    stage_hud = huds[len(script)]
    booting = [number for number in reading if number <= 1000]
    loading = [number for number in reading if len(script) - 230 < number <= len(script)]
    game_over = [number for number in reading if number > len(script)]
    assert min(len(booting), len(loading), len(game_over)) >= 2, sorted(reading)
    assert all(huds[number] != stage_hud for number in game_over), "read in the stage"

    fresh = load(disc)
    try:
        # The states in the stage are what they say: its HUD is up, the ship is alive (it flies
        # up or down; a dead one, or the GAME OVER screen, ignores both) and the music plays.
        assert list(in_stage) == list(IN_STAGE)
        for number, state in in_stage.items():
            assert huds[number] == stage_hud, f"frame {number} isn't in the stage"
            moved = []
            for direction in (UP, DOWN):
                fresh.unserialize(state)
                fresh.run_inputs([(direction, 10)])
                moved.append(np.asarray(fresh.native_frame()).tobytes())
            assert moved[0] != moved[1], f"no ship answers at frame {number}"
            assert state_value(state, b"cdda.CDDAStatus") == 1, f"no CD-DA at frame {number}"

        for number, state in (in_stage | reading).items():
            fresh.unserialize(state)
            assert fresh.serialize() == state, number
            for at in range(number, number + AFTER):
                fresh.step(1, masks[at], 0.0)
                assert fingerprint(fresh, fresh.serialize()) == prints[at], (number, at + 1)
    finally:
        fresh.close()


def test_random_play_replays_exactly_and_dumps(disc, tmp_path):
    """3,000 frames of random play after the reset, with a check every 60 frames. The script
    `gth capture` plays isn't used: it presses Run, which pauses this game. Then a stage
    frame's dump: a HuCard's files under the CD's console name."""
    cue, core_path, data, _ = disc
    env = RetroEnv.from_game(
        GAME,
        data,
        rom_dir=cue.parent,
        frameskip=1,
        obs_size=OBS,
        action_format="flat",
        reward=no_reward,
        sticky_prob=0.0,
        max_episode_frames=None,
        noop_max=0,
        credits=1,
        later_episodes="reload",
        maxpool=False,
        grayscale=False,
        core_path=core_path,
        record=Record(
            directory=tmp_path,
            recorder="scripted",
            player="scripted",
            license="CC0-1.0",
            checks_every=60,
        ),
    )
    rng = np.random.default_rng(0)
    try:
        env.reset()
        for step in range(FRAMES):
            if step % 12 == 0:  # a direction, the shot most of the time, the bomb rarely
                action = int(rng.integers(9)) * 16 + (rng.random() < 0.8) + 2 * (rng.random() < 0.1)
            _, _, terminated, truncated, _ = env.step(action)
            assert not (terminated or truncated)
    finally:
        env.close()
    (path,) = env.recordings

    replay = Replayer(path, core_path, cue, data / "system", *OBS, None, 0, "area")
    try:
        # A desync check fails with DesyncError at its frame; there is none.
        assert replay.run_to_end() == replay.frames >= FRAMES
        assert replay.compares_frames
    finally:
        replay.close()

    frame, out = 500, tmp_path / "dump"
    written = dump.dump_replay(path, frame, out, data, rom_dir=cue.parent, core_path=core_path)
    assert written.warnings == []
    info = written.info
    assert (info["console"], info["formatVersion"]) == ("PC Engine CD", "2")
    assert (info["firstLine"], info["rows"], info["perLine"]) == ("14", "242", "yes")
    assert set(written.files) == {*pce.SYSTEM.files, "screenshot.png"}
    # The stage's screen: sprites and background on, and scrolls that change down the screen.
    rows = np.frombuffer(written.files["registers.bin"], dtype="<u2").reshape(242, 16)
    displayed = rows[rows[:, 12] & 8 != 0]
    assert (displayed[:, 12] & 3 == 3).any()
    assert len(np.unique(displayed[:, 10])) > 2, "the parallax"
