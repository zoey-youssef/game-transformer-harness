"""The arcade games on FBNeo that have no test file of their own on the real core and the user's
ROMs (tests/test_pce_ram.py checks the RAM variables of those that have some): their recordings
replay in a fresh process, a savestate loads alike whatever the process ran before
(docs/performance.md, "FBNeo and savestates"), and at the reset's end the d-pad and every mapped
button answer. The regions and the difficulty game.toml sets take effect.

Skips without the ROM or the pinned core, as on CI (docs/testing.md)."""

import tomllib
from collections.abc import Callable, Iterator
from pathlib import Path

import numpy as np
import pytest

from gtharness import _native
from gtharness.env import GAMES_DIR

# The upright picture's own size (height, width) per game, so frames compare unresized.
GAMES = {
    "1941": (384, 224),
    "1943j": (256, 224),
    "1943kai": (256, 224),
    "batrideru": (320, 240),
    "bbakraidj": (320, 240),
    "ddonpach": (320, 240),
    "dogyuun": (320, 240),
    "donpachi": (320, 240),
    "dragnblz": (320, 224),
    "dspirit": (288, 224),
    "espgal": (448, 224),
    "esprade": (320, 240),
    "gunbird2": (320, 224),
    "imgfight": (384, 256),
    "pulstar": (224, 320),
    "rtype": (256, 384),
    "rtype2j": (256, 384),
    "rtypeleoj": (240, 320),
    "salamand": (224, 256),
    "s1945ii": (320, 224),
    "s1945iii": (320, 224),
    "samesame": (320, 240),
    "samuraia": (320, 224),
    "sonicwi2": (224, 320),
    "sstriker": (320, 240),
    "tengai": (224, 320),
    "truxton2": (320, 240),
    "vfive": (320, 240),
}
# Mapped buttons that do nothing at the reset's end, each explained in its game.toml.
NOT_YET = {
    ("batrideru", "y"),
    ("bbakraidj", "y"),
    ("dogyuun", "a"),
    ("pulstar", "a"),
    ("rtype", "a"),
    ("rtype2j", "a"),
    ("salamand", "a"),
    ("vfive", "a"),
}
# The option that makes a game run as Japanese, and a frame from power-on, nothing pressed, whose
# picture tells the region: the boot notice, or for Aero Fighters 2 the title (Sonic Wings 2).
REGIONS = {
    "dogyuun": ("Region", "Japan", 300),
    "pulstar": ("BIOS", "MVS Japan (J3)", 1080),
    "sonicwi2": ("BIOS", "MVS Japan (J3)", 760),
    "truxton2": ("For", "Japan", 720),
}
# RetroPad bits (RETRO_DEVICE_ID_JOYPAD_*).
DPAD = {"up": 1 << 4, "down": 1 << 5, "left": 1 << 6, "right": 1 << 7}
FACE = {"b": 1 << 0, "y": 1 << 1, "a": 1 << 8, "x": 1 << 9}
# Steps after a savestate load at which the whole savestate is compared with the live run's.
SETTLED_STEPS = 60
# How long an input is held, and how long after that it may take to show.
HELD, AFTER = 6, 40


@pytest.mark.parametrize("game_id", GAMES)
def test_recordings_replay_and_states_load_alike_in_a_fresh_process(game_id, replay_and_cold_load):
    load = replay_and_cold_load(
        game_id, obs=GAMES[game_id], settle_frames=1, settled_steps=SETTLED_STEPS
    )
    # Why settling stays on: unsettled, a fresh process shows another first frame (FBNeo dupes
    # it: docs/games.md, "Settle frames"). The dupe is black, so where the game's own frame is
    # black too (Dragon Spirit, R-Type II) the two can't differ, and the savestates compared
    # SETTLED_STEPS later are what checks the load.
    if load.warm_first.any():
        assert not np.array_equal(load.fresh_first_unsettled, load.warm_first)


@pytest.mark.parametrize("game_id", GAMES)
def test_a_recording_of_play_replays_in_a_fresh_process(
    game_id, play_replays: Callable[[str], None]
):
    play_replays(game_id)


def load(game_id: str, rom: Path, library: Path, options: dict[str, str]) -> _native.Core:
    """The game's core with these core options, showing the upright picture unresized."""
    config = _native.GameConfig.load(GAMES_DIR / game_id / "game.toml")
    return _native.Core(
        library,
        rom,
        library.parent.parent / "system",
        options,
        config.settle_frames,
        *GAMES[game_id],
        config.crop,
        config.orientation,
        "area",
        False,
        False,
    )


@pytest.mark.parametrize("game_id", REGIONS)
def test_the_region_is_not_the_cores_default(game_id, rom, core):
    # Without the option, or if the core stopped acting on it, the two pictures would be the same.
    name, value, frame = REGIONS[game_id]
    config = _native.GameConfig.load(GAMES_DIR / game_id / "game.toml")
    assert config.core_options == {f"fbneo-dipswitch-{game_id}-{name}": value}
    pictures = []
    for options in (config.core_options, {}):
        loaded = load(game_id, rom(game_id), core(game_id), options)
        try:
            pictures.append(loaded.step(frame, 0, 0.0).copy())
        finally:
            loaded.close()
    assert pictures[1].any(), "the notice or title is up"
    assert not np.array_equal(*pictures)


def test_1941_is_not_on_the_cores_easiest_difficulty(rom, core):
    # The board's test menu shows the DIP switches: level 3 (Normal) here, 0 by the core's default.
    difficulty, test_mode = "fbneo-dipswitch-1941-Difficulty", "fbneo-dipswitch-1941-Game_Mode"
    config = _native.GameConfig.load(GAMES_DIR / "1941" / "game.toml")
    assert config.core_options == {difficulty: "4 (Normal)"}
    pages = []
    for options in (config.core_options, {}):
        loaded = load("1941", rom("1941"), core("1941"), options | {test_mode: "Test"})
        try:
            loaded.step(1250, 0, 0.0)
            for buttons in (DPAD["down"], DPAD["down"], FACE["b"]):  # the third entry, DIP SWITCH
                loaded.step(4, buttons, 0.0)
                loaded.step(30, 0, 0.0)
            pages.append(loaded.step(60, 0, 0.0).copy())
        finally:
            loaded.close()
    assert not np.array_equal(*pages), "the page shows another difficulty"


@pytest.fixture(params=GAMES)
def game(request, rom, core) -> Iterator[tuple[str, _native.Core]]:
    """The game's id and its core, at the reset script's end."""
    game_id = request.param
    config = _native.GameConfig.load(GAMES_DIR / game_id / "game.toml")
    loaded = load(game_id, rom(game_id), core(game_id), config.core_options)
    try:
        loaded.run_inputs(config.reset_inputs)
        yield game_id, loaded
    finally:
        loaded.close()


def test_every_input_answers_at_the_resets_end(game):
    game_id, core = game
    state = core.serialize()

    def frames(buttons: int) -> list[bytes]:
        core.unserialize(state)
        return [
            core.step(1, buttons if frame < HELD else 0, 0.0).tobytes()
            for frame in range(HELD + AFTER)
        ]

    idle = frames(0)
    assert frames(0) == idle, "the state resumes alike"
    buttons = tomllib.loads((GAMES_DIR / game_id / "game.toml").read_text())["buttons"]
    mapped = {name: FACE[name] for name in buttons}
    silent = {name for name, bit in (DPAD | mapped).items() if frames(bit) == idle}
    assert silent == {button for id_, button in NOT_YET if id_ == game_id}
