"""RetroEnv against the test core: actions, frameskip, savestates, determinism, gymnasium API.

The test core draws one cell per joypad button (bright red when held), writes the frame
number into the background's green channel, moves a white square with the d-pad and keeps
a score in its RAM (docs/libretro.md, "Test core"). These tests drive it through small
inline game configs; tests/test_games.py covers games/testcore/game.toml and `from_game`.

Every env is closed even when a test fails (the `env` fixture or `retro_env`): one core per
process, so a leaked one would fail every later test with "another core is loaded".
"""

import contextlib
import dataclasses
import functools
import hashlib
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from gymnasium.utils.env_checker import check_env

from gtharness import _native
from gtharness.env import RetroEnv
from gtharness.errors import ConfigError, CoreLoadError, HarnessError
from gtharness.rewards import score_delta
from testcore_files import numbered_sound

# Directions (docs/actions.md).
NEUTRAL, RIGHT, DOWN_RIGHT = 0, 3, 4
# Button cells: RETRO_DEVICE_ID_JOYPAD_* numbers.
CELL_B, CELL_A = 0, 8
RETRO_MEMORY_SYSTEM_RAM = 2
WIDTH, HEIGHT = 320, 240


def config(
    orientation: int = 0,
    crop: str = "",
    ram: bool = True,
    extra_ram: str = "",
    core_options: str = "",
) -> _native.GameConfig:
    """The test core with A as shot and B as bomb (aux1 and aux2 unmapped), a one-frame reset
    script and its score."""
    text = f"""
core = "gth_testcore"
settle_frames = 0
orientation = {orientation}
{crop}
content = {{ file = "none.gthc", size = 0, sha1 = "{"0" * 40}", crc32 = "00000000" }}
buttons = {{ a = "shot", b = "bomb" }}
reset = {{ script = [{{ press = [], frames = 1 }}] }}
episode = {{ terminate = "{"score >= 1000" if ram else "0"}" }}
core_options = {{ {core_options} }}
"""
    if ram:
        text += '[ram]\nscore = { memory = "system_ram", offset = 0, size = 4, encoding = "bcd" }\n'
        text += extra_ram
    return _native.GameConfig.parse(text, "test config")


def act(
    direction: int = NEUTRAL, shot: int = 0, bomb: int = 0, aux1: int = 0, aux2: int = 0
) -> dict[str, Any]:
    return {"direction": direction, "buttons": np.array([shot, bomb, aux1, aux2], dtype=np.int8)}


def make(testcore_path: Path, tmp_path: Path, game=None, **kwargs) -> RetroEnv:
    options = {
        "core_path": testcore_path,
        "content_path": None,
        "system_dir": tmp_path,
        "frameskip": 1,
        "obs_size": (HEIGHT, WIDTH),
        "action_format": "dict",
        "reward": score_delta,
        "sticky_prob": 0.0,
        "max_episode_frames": None,
        "credits": 1,
        "noop_max": 0,
        "later_episodes": "reload",
        "maxpool": False,
        "grayscale": False,
        "reset_state": None,
    } | kwargs
    return RetroEnv(game or config(), **options)


@contextlib.contextmanager
def retro_env(testcore_path: Path, tmp_path: Path, game=None, **kwargs) -> Iterator[RetroEnv]:
    env = make(testcore_path, tmp_path, game, **kwargs)
    try:
        yield env
    finally:
        env.close()


@pytest.fixture
def env(testcore_path: Path, tmp_path: Path) -> Iterator[RetroEnv]:
    """The full-size frame, so pixels map one to one."""
    with retro_env(testcore_path, tmp_path) as env:
        yield env


def frame_number(obs: np.ndarray) -> int:
    """The background's green channel, below the button cells."""
    return int(obs[100, 0, 1])


def ram(env: RetroEnv) -> bytes:
    memory = env.memory(RETRO_MEMORY_SYSTEM_RAM)
    assert memory is not None
    return memory


def cell(obs: np.ndarray, button: int) -> list[int]:
    return list(obs[0, button * 20 + 10])


def test_area_copies_a_named_state_area(testcore_path: Path, tmp_path: Path):
    """`RetroEnv.area` copies the test core's owner plane (docs/libretro.md, "Test core"; its
    areas need the sprite list on): a u16 per pixel of the last frame, the square's code
    wherever the square's white shows (its marker covers the centre); None for a name the
    core doesn't have."""
    text = config().to_toml() + '\n[core_options]\ngth_testcore_sprites = "on"\n'
    game = _native.GameConfig.parse(text, "test config")
    with retro_env(testcore_path, tmp_path, game) as env:
        assert env.control("owner plane") == 0
        assert env.area("gth_testcore owner plane") is None, "only on request"
        env.set_control("owner plane", 1)
        assert env.control("owner plane") == 1
        assert env.control("no such control") is None
        with pytest.raises(ValueError, match="no such control"):
            env.set_control("no such control", 1)
        obs, _ = env.reset(seed=0)
        area = env.area("gth_testcore owner plane")
        assert area is not None
        plane = np.frombuffer(area, np.uint16).reshape(HEIGHT, WIDTH)
        square = (obs == [255, 255, 255]).all(axis=2)
        assert square.any() and ((plane == 0xFF00) == square).all()
        assert env.area("no such area") is None
        env.step(act(RIGHT))
        assert env.area("gth_testcore owner plane") != area, "a copy, taken at the call"


def test_reset_runs_the_script_and_frameskip_frames_and_steps_hold_slots(env: RetroEnv):
    obs, info = env.reset(seed=0)
    assert obs.shape == (HEIGHT, WIDTH, 3) and obs.dtype == np.uint8
    assert frame_number(obs) == 2, "a one-frame script, then one frame with no buttons"
    assert not (obs == [255, 0, 0]).all(axis=2).any(), "no button held"
    assert info == {"episode_frame": 2, "credit": 1, "ram": {"score": 0}}
    obs, reward, terminated, truncated, info = env.step(act(shot=1))
    assert (reward, terminated, truncated) == (1.0, False, False)
    assert info == {"episode_frame": 3, "credit": 1, "ram": {"score": 1}}
    assert cell(obs, CELL_A) == [255, 0x80, 0x80], "shot holds A"
    assert cell(obs, CELL_B) == [0, 3, 0], "B not held: background of frame 3"
    assert ram(env)[:4] == bytes([0, 0, 0, 1])
    other, reward, *_ = env.step(act(bomb=1))
    assert reward == 0.0
    assert cell(other, CELL_B) == [255, 0, 0] and cell(other, CELL_A) == [0, 4, 0]
    unmapped, *_ = env.step(act(aux1=1, aux2=1))
    assert not (unmapped == [255, 0, 0]).all(axis=2).any(), "aux1 and aux2 press nothing"


def test_action_spaces(testcore_path: Path, tmp_path: Path):
    with retro_env(testcore_path, tmp_path) as env:
        env.reset()
        assert env.action_space["direction"].n == 9
        assert env.action_space["buttons"].n == 4, "every game has the four slots"
        bad_actions = (
            {"direction": 0, "buttons": [0, 0]},
            {"direction": 0, "buttons": [2, 0, 0, 0]},
            {"direction": 9, "buttons": [0, 0, 0, 0]},
            {"direction": -1, "buttons": [0, 0, 0, 0]},
            {"direction": 1.5, "buttons": [0, 0, 0, 0]},
            {"direction": True, "buttons": [0, 0, 0, 0]},
            {"buttons": [0, 0, 0, 0]},
            3,
        )
        for bad in bad_actions:
            with pytest.raises(ValueError, match="action"):
                env.step(bad)
    with retro_env(testcore_path, tmp_path, action_format="flat") as flat:
        flat.reset()
        assert flat.action_space.n == 144
        for bad in (-1, 144, 1.5, True, act()):
            with pytest.raises(ValueError, match="action"):
                flat.step(bad)


def test_flat_and_dict_actions_press_the_same_buttons(testcore_path: Path, tmp_path: Path):
    game = config()
    actions = [game.decode(flat) for flat in range(game.n_actions)]

    def play(action_format: str, to_action) -> list[bytes]:
        with retro_env(testcore_path, tmp_path, action_format=action_format) as env:
            env.reset()
            return [env.step(to_action(*a))[0].tobytes() for a in actions]

    def dict_action(direction: int, buttons: int) -> dict[str, Any]:
        return act(direction, *(buttons >> i & 1 for i in range(4)))

    assert play("flat", game.encode) == play("dict", dict_action)


def test_atari_actions_map_to_direction_and_shot():
    game = config()  # A is shot, B is bomb.
    # ALE's order (docs/actions.md, "Atari"): 1 FIRE, 3 RIGHT, 16 DOWNRIGHTFIRE.
    assert game.from_atari(0) == game.encode(NEUTRAL, 0)
    assert game.from_atari(1) == game.encode(NEUTRAL, 0b0001)
    assert game.from_atari(3) == game.encode(RIGHT, 0)
    assert game.from_atari(16) == game.encode(DOWN_RIGHT, 0b0001)
    for atari in range(18):
        assert game.to_atari(game.from_atari(atari)) == atari
    assert game.to_atari(game.encode(RIGHT, 0b0010)) is None, "bomb is mapped"
    assert game.to_atari(game.encode(RIGHT, 0b1001)) == 11, "aux2 is unmapped: RIGHTFIRE"
    for bad in (lambda: game.from_atari(18), lambda: game.to_atari(144)):
        with pytest.raises(ValueError, match="out of range"):
            bad()
    mask = _native.GameConfig.atari_mask([0, 1, 3, 4, 11, 12])
    assert [i for i, on in enumerate(mask) if on] == [0, 1, 3, 4, 11, 12]
    with pytest.raises(ValueError, match="out of range"):
        _native.GameConfig.atari_mask([18])


def test_constructor_checks_its_choices(testcore_path: Path, tmp_path: Path):
    with pytest.raises(ValueError, match="action_format"):
        make(testcore_path, tmp_path, action_format="multibinary")
    with pytest.raises(ValueError, match="reset_state"):
        make(testcore_path, tmp_path, reset_state=b"state")
    with pytest.raises(ConfigError, match="score_delta needs the RAM variables \\['score'\\]"):
        make(testcore_path, tmp_path, config(ram=False))
    with pytest.raises(ConfigError, match=r"score_delta needs the RAM variables \['score'\]"):
        make(testcore_path, tmp_path, config(ram=False), reward=functools.partial(score_delta))
    with retro_env(testcore_path, tmp_path, config(ram=False), reward=lambda p, c: 0.5) as env:
        env.reset()
        assert env.step(act())[1] == 0.5, "any callable"

    @dataclasses.dataclass
    class Unhashable:
        def __call__(self, previous, current) -> float:
            return 0.0

    with retro_env(testcore_path, tmp_path, reward=Unhashable()) as env:
        env.reset()

    bad = [
        ("sticky_prob", 1.0),
        ("sticky_prob", -0.1),
        ("sticky_prob", True),
        ("sticky_prob", float("nan")),
        ("noop_max", -1),
        ("noop_max", 1.5),
        ("max_episode_frames", 0),
        ("max_episode_frames", 10.0),
        ("maxpool", 1),
        ("grayscale", None),
        ("later_episodes", "soft"),
        ("later_episodes", None),
    ]
    for name, value in bad:
        with pytest.raises(ValueError, match=name):
            make(testcore_path, tmp_path, **{name: value})
    with pytest.raises(ValueError, match=r"noop_max \+ frameskip \(5 \+ 5\) must be below"):
        make(testcore_path, tmp_path, noop_max=5, frameskip=5, max_episode_frames=10)
    with retro_env(testcore_path, tmp_path, noop_max=5, max_episode_frames=10) as env:
        env.frameskip = 4
        with pytest.raises(ValueError, match="max_episode_frames"):
            env.frameskip = 5
        assert (env.sticky_prob, env.noop_max, env.max_episode_frames) == (0.0, 5, 10)


def test_ram_variables_are_checked_when_the_env_is_made(testcore_path: Path, tmp_path: Path):
    past_end = 'past_end = { memory = "system_ram", offset = 254, size = 4, encoding = "le" }\n'
    with pytest.raises(HarnessError, match=r"RAM variable past_end: .* past the end"):
        make(testcore_path, tmp_path, config(extra_ram=past_end))
    # The PRNG output, seeded by the content, isn't BCD: a read fails only mid-episode.
    garbage = 'prng = { memory = "system_ram", offset = 4, size = 4, encoding = "bcd" }\n'
    content = tmp_path / "seed.gthc"
    content.write_bytes(b"any bytes seed the PRNG")
    with (
        retro_env(testcore_path, tmp_path, config(extra_ram=garbage), content_path=content) as env,
        pytest.raises(HarnessError, match=r"RAM variable prng: byte .* isn't packed BCD"),
    ):
        env.reset()
        for _ in range(20):
            env.step(act())


def test_signed_ram_variables_read_twos_complement(testcore_path: Path, tmp_path: Path):
    # The PRNG's 32 bits as le and sle: the same bytes, signed when the top bit is set.
    both = (
        'prng_le = { memory = "system_ram", offset = 4, size = 4, encoding = "le" }\n'
        'prng_sle = { memory = "system_ram", offset = 4, size = 4, encoding = "sle" }\n'
    )
    content = tmp_path / "seed.gthc"
    content.write_bytes(b"any bytes seed the PRNG")
    seen = set()
    with retro_env(testcore_path, tmp_path, config(extra_ram=both), content_path=content) as env:
        _, info = env.reset()
        for _ in range(40):
            values = info["ram"]
            signed = int.from_bytes(ram(env)[4:8], "little", signed=True)
            assert values["prng_sle"] == signed
            assert values["prng_le"] == signed % 2**32
            seen.add(signed < 0)
            *_, info = env.step(act())
    assert seen == {True, False}, "the PRNG crosses the sign bit"


def test_frameskip_advances_k_frames_and_is_settable(env: RetroEnv):
    env.frameskip = 4
    obs, info = env.reset()
    assert info["episode_frame"] == 5 and frame_number(obs) == 5
    obs, *_, info = env.step(act(DOWN_RIGHT))
    assert info["episode_frame"] == 9 and frame_number(obs) == 9
    white = np.argwhere((obs == 255).all(axis=2))
    assert tuple(white.min(axis=0)) == (112 + 8, 152 + 8), "2 pixels per frame"
    env.frameskip = 3
    _, reward, _, _, info = env.step(act(shot=1))
    assert info["episode_frame"] == 12 and reward == 3.0
    assert ram(env)[:4] == bytes([0, 0, 0, 3]), "A scores once per frame held"
    for bad in (0, -1, 1.5, True):
        with pytest.raises(ValueError, match="frameskip"):
            env.frameskip = bad
    assert env.frameskip == 3


def test_reset_starts_every_episode_identically(env: RetroEnv):
    assert env.resets_to_load_state
    first = env.reset()[0]
    for _ in range(5):
        env.step(act(RIGHT, shot=1))
    again, info = env.reset()
    assert np.array_equal(first, again)
    assert info["ram"] == {"score": 0} and ram(env)[:4] == bytes(4), "the score is back to 0"


def test_chain_soft_resets_later_episodes(testcore_path: Path, tmp_path: Path):
    """Under ``later_episodes="chain"`` an unseeded reset after the first is the core's soft
    reset: the test core's keeps its RAM (the score) and starts the frame number over. The
    first reset and seeded ones start from the load state, so a seed still replays."""

    def episode(env: RetroEnv, seed: int | None) -> tuple[int, int, int]:
        obs, info = env.reset(seed=seed)
        start = (info["ram"]["score"], frame_number(obs), info["episode_frame"])
        for _ in range(3):
            env.step(act(shot=1))
        return start

    with retro_env(testcore_path, tmp_path, later_episodes="chain") as env:
        assert env.later_episodes == "chain"
        assert episode(env, None) == (0, 2, 2), "the first reset loads (script + 1 frame)"
        assert episode(env, None) == (3, 2, 2), "chained: the score carries on"
        assert episode(env, None) == (6, 2, 2)
        assert episode(env, 5) == (0, 2, 2), "a seeded reset loads"
        assert episode(env, None) == (3, 2, 2)
        assert episode(env, None) == (6, 2, 2)
        # options["state"] replaces the soft reset too.
        info = env.reset()[1]
        state = env.save_state()
        assert env.reset(options={"state": state})[1]["ram"]["score"] == info["ram"]["score"]
    with retro_env(testcore_path, tmp_path, later_episodes="reload") as env:
        assert [episode(env, None) for _ in range(3)] == [(0, 2, 2)] * 3


def test_chain_needs_a_scripted_reset(testcore_path: Path, tmp_path: Path):
    sha1 = hashlib.sha1(b"state").hexdigest()
    text = f"""
core = "gth_testcore"
settle_frames = 0
orientation = 0
content = {{ file = "none.gthc", size = 0, sha1 = "{"0" * 40}", crc32 = "00000000" }}
buttons = {{ a = "shot" }}
reset = {{ state = {{ file = "s.state", sha1 = "{sha1}" }} }}
episode = {{ terminate = "0" }}
"""
    game = _native.GameConfig.parse(text, "test config")
    with pytest.raises(ValueError, match="chain soft-resets the core"):
        make(testcore_path, tmp_path, game, later_episodes="chain", reset_state=b"state")


def test_savestate_round_trip_reproduces_frames_and_ram(env: RetroEnv):
    env.reset()
    for action in (act(shot=1), act(RIGHT), act(DOWN_RIGHT, shot=1)):
        env.step(action)
    state = env.save_state()
    actions = [act(shot=1), act(DOWN_RIGHT), act(), act(bomb=1), act(shot=1, bomb=1)]

    def play() -> list[tuple[bytes, bytes, float]]:
        steps = [env.step(a) for a in actions]
        return [(s[0].tobytes(), ram(env), s[1]) for s in steps]

    obs, info = env.reset(options={"state": state})
    first = play()
    assert frame_number(obs) == 6, "the state was at frame 5"
    assert info == {"episode_frame": 1, "credit": 1, "ram": {"score": 2}}
    assert [s[2] for s in first] == [1.0, 0.0, 0.0, 0.0, 1.0], "rewards from the state's score"
    assert np.array_equal(env.reset(options={"state": state})[0], obs)
    assert play() == first
    with pytest.raises(HarnessError, match="savestate"):
        env.reset(options={"state": state[:10]})


def test_deterministic_over_1000_frames(env: RetroEnv):
    env.reset()
    env.step(act(RIGHT))
    state = env.save_state()

    def run() -> str:
        digest = hashlib.sha256()
        digest.update(env.reset(options={"state": state})[0].tobytes())
        for i in range(1000):
            h = (i * 2_654_435_761) >> 16
            obs = env.step(act(h % 9, (h >> 4) & 1, (h >> 5) & 1))[0]
            digest.update(obs.tobytes())
            digest.update(ram(env))
        return digest.hexdigest()

    assert run() == run()


def test_second_core_in_a_process_fails_cleanly(env: RetroEnv, testcore_path: Path, tmp_path):
    with pytest.raises(CoreLoadError, match="another core is loaded"):
        make(testcore_path, tmp_path)
    env.reset()
    env.step(act(shot=1))  # the first is untouched
    env.close()
    env.close()  # idempotent
    with pytest.raises(ValueError, match="closed"):
        env.step(act(shot=1))
    with retro_env(testcore_path, tmp_path) as second:
        assert second.reset()[1]["episode_frame"] == 2


def test_resize_rotate_and_crop(testcore_path: Path, tmp_path: Path):
    with retro_env(testcore_path, tmp_path) as full:
        full.reset()
        frame = full.step(act(shot=1))[0]
    # The A cell is 20 pixels wide at x = 160..180, y = 0..20.
    cropped = config(crop="crop = [160, 0, 20, 20]")
    with retro_env(testcore_path, tmp_path, cropped, obs_size=(20, 20)) as crop:
        crop.reset()
        assert np.array_equal(crop.step(act(shot=1))[0], frame[:20, 160:180])
    with retro_env(testcore_path, tmp_path, config(90), obs_size=(WIDTH, HEIGHT)) as tate:
        tate.reset()
        assert np.array_equal(tate.step(act(shot=1))[0], np.rot90(frame, k=-1))
    with retro_env(testcore_path, tmp_path, obs_size=(84, 84), interpolation="bilinear") as small:
        assert small.reset()[0].shape == (84, 84, 3)
        assert small.observation_space.shape == (84, 84, 3)
    with retro_env(testcore_path, tmp_path, obs_size=(84, 84), interpolation="bicubic") as cubic:
        assert cubic.reset()[0].shape == (84, 84, 3)
    for bad in ({"interpolation": "cubic"}, {"obs_size": (0, 4)}):
        with pytest.raises((ValueError, HarnessError)), retro_env(testcore_path, tmp_path, **bad):
            pass
    off_screen = config(crop="crop = [300, 0, 40, 10]")
    with (
        retro_env(testcore_path, tmp_path, off_screen) as bad_crop,
        pytest.raises(HarnessError, match="crop"),
    ):
        bad_crop.reset()


def luma(rgb: np.ndarray) -> np.ndarray:
    """BT.601 in the pipeline's fixed point, as gth_frame::luma."""
    r, g, b = (rgb[..., i].astype(np.uint32) for i in range(3))
    return ((19595 * r + 38470 * g + 7471 * b + 32768) >> 16).astype(np.uint8)


def test_grayscale_is_one_channel_of_luma(testcore_path: Path, tmp_path: Path):
    actions = [act(shot=i % 2, bomb=int(i % 3 == 0), direction=RIGHT) for i in range(20)]
    with retro_env(testcore_path, tmp_path) as rgb_env:
        rgb = [rgb_env.reset(seed=0)[0]] + [rgb_env.step(a)[0] for a in actions]
    with retro_env(testcore_path, tmp_path, grayscale=True) as env:
        assert env.grayscale and not env.maxpool
        assert env.observation_space.shape == (HEIGHT, WIDTH, 1)
        gray = [env.reset(seed=0)[0]] + [env.step(a)[0] for a in actions]
    for color, one in zip(rgb, gray, strict=True):
        assert one.shape == (HEIGHT, WIDTH, 1) and one.dtype == np.uint8
        np.testing.assert_array_equal(one[..., 0], luma(color))
    assert cell(gray[2], CELL_A) == [luma(np.array([255, 0x80, 0x80]))], "red stays visible"
    with retro_env(testcore_path, tmp_path, obs_size=(84, 84), grayscale=True) as small:
        assert small.reset()[0].shape == (84, 84, 1)
        assert small.observation_space.shape == (84, 84, 1)


def shown(obs: np.ndarray) -> bool:
    """Whether the A cell shows A held (red) in an RGB observation."""
    return obs[0, CELL_A * 20 + 10, 0] == 255


def test_maxpool_keeps_the_last_two_frames(testcore_path: Path, tmp_path: Path):
    # Sticky actions vary the buttons within a step: a no-shot step whose first frame
    # sticks to the shot before it scores 1 but ends without A held.
    options = {"obs_size": (HEIGHT, WIDTH), "frameskip": 2, "sticky_prob": 0.5}
    seen = {}
    for maxpool in (False, True):
        with retro_env(testcore_path, tmp_path, maxpool=maxpool, **options) as env:
            assert env.maxpool is maxpool
            env.reset(seed=3)
            steps = []
            for i in range(300):
                obs, reward, *_ = env.step(act(shot=i % 2))
                steps.append((i % 2, reward, bool(shown(obs)), frame_number(obs)))
            seen[maxpool] = steps
    stuck = [i for i, (shot, reward, *_) in enumerate(seen[True]) if not shot and reward == 1]
    assert stuck, "some no-shot steps stick for their first frame"
    for i, ((_, _, plain, number), (_, _, pooled, pooled_number)) in enumerate(
        zip(seen[False], seen[True], strict=True)
    ):
        # The same seed and actions run the same frames; green is the later frame's number.
        assert number == pooled_number
        # A held on either of the step's last two frames shows when pooled; only the last
        # frame shows without pooling.
        assert pooled == (plain or i in stuck), i
    assert not any(plain for _, _, plain, _ in (seen[False][i] for i in stuck))


def test_maxpool_is_settable_and_reaches_back_a_step_at_frameskip_1(
    testcore_path: Path, tmp_path: Path
):
    with retro_env(testcore_path, tmp_path, maxpool=True, grayscale=True) as env:
        env.reset(seed=0)
        env.step(act(shot=1))
        pooled = env.step(act())[0]
        # The previous step's frame, A held, pooled with this one's.
        assert cell(pooled, CELL_A) == [luma(np.array([255, 0x80, 0x80]))]
        assert cell(env.step(act())[0], CELL_A) == [luma(np.array([0, 5, 0]))]
        env.maxpool = False
        assert not env.maxpool
        env.step(act(shot=1))
        assert cell(env.step(act())[0], CELL_A) == [luma(np.array([0, 7, 0]))]
        env.maxpool = True
        env.step(act(shot=1))
        assert cell(env.step(act())[0], CELL_A) == [luma(np.array([255, 0x80, 0x80]))]
        with pytest.raises(ValueError, match="maxpool"):
            env.maxpool = 1  # type: ignore[assignment]


@pytest.mark.parametrize("protocol", ["off", "on"])
@pytest.mark.parametrize("action_format", ["dict", "flat"])
def test_gymnasium_check_env(
    testcore_path: Path, tmp_path: Path, action_format: str, protocol: str
):
    options = {"obs_size": (64, 64), "frameskip": 2, "action_format": action_format}
    if protocol == "on":
        # check_env resets with a seed twice and compares: sticky actions and no-ops must
        # follow it.
        options |= {"sticky_prob": 0.25, "noop_max": 7, "max_episode_frames": 50}
        options |= {"maxpool": True, "grayscale": True}
    with retro_env(testcore_path, tmp_path, **options) as env:
        check_env(env, skip_render_check=True)


def test_a_core_logs_its_warnings_and_errors_on_stderr(
    testcore_path: Path, tmp_path: Path, capfd: pytest.CaptureFixture[str]
):
    """The host gives every core a log callback (docs/libretro.md, "Core logs"): the load fails
    here without one, and PCE Fast crashes on a disc. Debug and info lines are dropped."""
    options = {"gth_testcore_log": "on"}
    core = _native.Core(
        testcore_path, None, tmp_path, options, 0, 8, 8, None, 0, "area", False, False
    )
    core.close()
    assert capfd.readouterr().err.splitlines() == [
        "gth-testcore warning, level 2 of 3.0",
        "gth-testcore error, level 3 of 3.0",
    ]


def test_native_core_info(testcore_path: Path, tmp_path: Path):
    core = _native.Core(testcore_path, None, tmp_path, {}, 0, 8, 8, None, 0, "area", False, False)
    try:
        assert core.system_info()["library_name"] == "gth-testcore"
        av = core.av_info()
        assert (av["base_width"], av["base_height"], av["fps"]) == (320, 240, 60)
        assert core.memory(0) is None, "no save RAM"
        assert core.read_mapped(0, 256) == core.memory(2), "the system RAM"
        assert core.read_mapped(253, 4) is None, "past the region's end"
        assert core.option("gth_testcore_step") == "2", "the default"
        assert core.option("no_such_option") is None
        frame = core.native_frame()
        assert (frame.shape, frame.dtype) == ((240, 320, 3), np.uint8)
        core.step(1, 0, 0.0)
        # The core's own size, not the 8x8 observation; the background's green is the frame.
        frame = core.native_frame()
        assert frame.shape == (240, 320, 3)
        assert frame[239, 0].tolist() == [0, 1, 0]
        assert core.resets_to_load_state
        assert not core.closed
    finally:
        core.close()
    assert core.closed


def test_native_core_captures_audio(testcore_path: Path, tmp_path: Path):
    options = {"gth_testcore_sound": "on"}
    core = _native.Core(
        testcore_path, None, tmp_path, options, 0, 8, 8, None, 0, "area", False, False
    )

    def taken() -> np.ndarray:
        audio = core.take_audio()
        assert (audio.dtype, audio.ndim, audio.shape[1]) == (np.int16, 2, 2)
        return audio

    try:
        assert core.av_info()["sample_rate"] == 48_000
        assert core.audio_capture is False
        core.step(4, 0, 0.0)
        assert len(taken()) == 0, "dropped while off"

        core.audio_capture = True
        assert core.audio_capture is True
        first = 5
        for hide in (False, True):
            core.hide_unseen_frames = hide
            core.step(4, 0, 0.0)
            audio = taken()
            # Every frame of the step, drawn or not.
            np.testing.assert_array_equal(audio, numbered_sound(first, first + 3))
            first += 4
        assert audio[:2].tolist() == [[7200, -7201], [7201, -7202]], "left, right"
        assert len(taken()) == 0, "taken once"

        core.step(1, 0, 0.0)
        core.audio_capture = True
        core.reset()
        core.run_inputs([(0, 2)])
        # Kept, across a reset and capture being set again, until taken.
        kept = np.concatenate([numbered_sound(13, 13), numbered_sound(1, 2)])
        np.testing.assert_array_equal(taken(), kept)

        core.step(1, 0, 0.0)
        core.audio_capture = False
        core.step(1, 0, 0.0)
        assert len(taken()) == 0, "turning it off discards what was kept"
        core.audio_capture = True
        core.step(1, 0, 0.0)
        np.testing.assert_array_equal(taken(), numbered_sound(5, 5))
    finally:
        core.close()
    # Its memory is its own (docs/native.md, "Arrays").
    np.testing.assert_array_equal(audio, numbered_sound(9, 12))
    with pytest.raises(ValueError, match="closed"):
        core.take_audio()
    with pytest.raises(ValueError, match="closed"):
        core.audio_capture = True


def test_audio_capture_gives_each_step_its_sound(testcore_path: Path, tmp_path: Path):
    game = config(core_options='gth_testcore_sound = "on"')
    with retro_env(testcore_path, tmp_path, game, frameskip=4, max_episode_frames=10) as env:

        def taken() -> np.ndarray:
            audio = env.take_audio()
            assert (audio.dtype, audio.ndim, audio.shape[1]) == (np.int16, 2, 2)
            return audio

        assert env.audio_sample_rate == 48_000
        assert env.audio_capture is False
        env.reset()
        env.step(act())
        assert len(taken()) == 0, "off until set"

        env.audio_capture = True
        assert env.audio_capture is True
        env.reset()
        # The script's one frame and the first observation's four end the reset's sound.
        np.testing.assert_array_equal(taken()[-5 * 800 :], numbered_sound(1, 5))
        for first, last in ((6, 9), (10, 11)):
            *_, truncated, _ = env.step(act())
            np.testing.assert_array_equal(taken(), numbered_sound(first, last))
        assert truncated, "the last step was cut to the cap"

        env.audio_capture = False
        env.reset()
        assert len(taken()) == 0
        with pytest.raises(ValueError, match="audio_capture must be True or False"):
            env.audio_capture = 1  # type: ignore[assignment]


def test_steps_per_second(testcore_path: Path, tmp_path: Path):
    """Throughput at the default observation size (recorded, not asserted)."""
    with retro_env(
        testcore_path, tmp_path, obs_size=(256, 256), frameskip=4, action_format="flat"
    ) as env:
        actions = [i % env.action_space.n for i in range(500)]
        env.reset()
        start = time.perf_counter()
        for action in actions:
            env.step(action)
        elapsed = time.perf_counter() - start
    profile = _native.build_info()["profile"]
    print(
        f"\nRetroEnv on gth-testcore: {len(actions) / elapsed:.0f} steps/s"
        f" ({profile} build, frameskip 4, 256x256, RAM read and reward every step)"
    )


# Protocol knobs (docs/evaluation.md): sticky actions, no-op starts, the episode cap.


def shot_rewards(env: RetroEnv, pairs: int) -> list[tuple[float, float]]:
    """Steps nothing, then the shot, ``pairs`` times; each pair's two rewards. The test core
    scores 1 per frame A is held."""
    return [(env.step(act())[1], env.step(act(shot=1))[1]) for _ in range(pairs)]


def test_sticky_actions_repeat_the_previous_frame_at_their_probability(
    testcore_path: Path, tmp_path: Path
):
    with retro_env(testcore_path, tmp_path, obs_size=(8, 8), sticky_prob=0.25) as env:
        env.reset(seed=0)
        pairs = shot_rewards(env, 2000)
    # At frameskip 1, a nothing step scoring 0 held nothing (it can stick on the shot before
    # it, and then holds A). The next shot step then scores 0 exactly when its frame sticks,
    # and its draw is independent of the ones before: Binomial(n, 0.25) over those steps.
    shots = [shot for nothing, shot in pairs if nothing == 0.0]
    assert set(shots) == {0.0, 1.0}
    n, stuck = len(shots), shots.count(0.0)
    assert n > 1000, n
    bound = 5 * (n * 0.25 * 0.75) ** 0.5
    assert abs(stuck - 0.25 * n) < bound, (stuck, n, bound)


def test_sticky_frames_within_a_step_and_off_at_0(testcore_path: Path, tmp_path: Path):
    with retro_env(testcore_path, tmp_path, obs_size=(8, 8), frameskip=4, sticky_prob=0.5) as env:
        env.reset(seed=1)
        rewards = {shot for _, shot in shot_rewards(env, 500)}
    # A shot step holds A from its first unstuck frame on: 4 - k frames, k stuck frames first.
    assert rewards <= {0.0, 1.0, 2.0, 3.0, 4.0}
    assert {1.0, 2.0, 3.0, 4.0} <= rewards, "a step sticks for some of its frames"
    with retro_env(testcore_path, tmp_path, obs_size=(8, 8), frameskip=4) as env:
        env.reset(seed=1)
        assert {shot for _, shot in shot_rewards(env, 50)} == {4.0}, "sticky_prob 0: never"


def play_seeded(env: RetroEnv, seed: int | None, steps: int) -> tuple[list[Any], bytes]:
    """An episode from ``reset(seed=seed)`` with fixed actions: its rewards and frame counts,
    and a hash of its observations."""
    obs, info = env.reset(seed=seed)
    digest = hashlib.sha1(obs.tobytes())
    trace: list[Any] = [info["episode_frame"]]
    for i in range(steps):
        obs, reward, *_ = env.step(act(direction=RIGHT if i % 3 else NEUTRAL, shot=i % 2))
        digest.update(obs.tobytes())
        trace.append(reward)
    return trace, digest.digest()


def test_sticky_actions_and_no_ops_follow_the_seed(testcore_path: Path, tmp_path: Path):
    options = {"obs_size": (32, 32), "frameskip": 2, "sticky_prob": 0.25, "noop_max": 30}
    with retro_env(testcore_path, tmp_path, **options) as env:
        first = play_seeded(env, 3, 200)
        continued = play_seeded(env, None, 200)
        assert play_seeded(env, 3, 200) == first, "the same seed plays the same episode"
        assert continued != first, "without a seed the RNG runs on"
        assert play_seeded(env, None, 200) == continued, "...as it did after the first"
        assert play_seeded(env, 4, 200) != first
    with retro_env(testcore_path, tmp_path, **options) as env:
        assert play_seeded(env, 3, 200) == first, "a new env with the same seed"


def test_no_op_starts_are_uniform_in_1_to_noop_max(testcore_path: Path, tmp_path: Path):
    with retro_env(
        testcore_path, tmp_path, obs_size=(8, 8), frameskip=2, noop_max=3, max_episode_frames=10
    ) as env:
        counts = [0] * 4
        _, info = env.reset(seed=0)
        for _ in range(600):
            # The one-frame script, the no-ops, then frameskip frames for the observation.
            noops = info["episode_frame"] - 1 - 2
            counts[noops] += 1
            _, info = env.reset()
        _, seeded = env.reset(seed=11)
        assert env.reset(seed=11)[1] == seeded
    # Binomial(600, 1/3): 200 expected for each of 1..3, standard deviation 11.5; 5 sigma.
    assert counts[0] == 0, "no-op starts have at least one frame"
    assert all(abs(count - 200) < 58 for count in counts[1:]), counts
    with retro_env(testcore_path, tmp_path, obs_size=(8, 8), noop_max=0) as env:
        assert all(env.reset(seed=seed)[1]["episode_frame"] == 2 for seed in range(20)), (
            "noop_max 0: none"
        )
    with retro_env(testcore_path, tmp_path, obs_size=(8, 8), noop_max=1) as env:
        assert all(env.reset(seed=seed)[1]["episode_frame"] == 3 for seed in range(20))


def test_no_ops_hold_nothing(testcore_path: Path, tmp_path: Path):
    with retro_env(testcore_path, tmp_path, noop_max=20, max_episode_frames=None) as env:
        obs, info = env.reset(seed=5)
        noops = info["episode_frame"] - 2
        assert 1 <= noops <= 20
        assert frame_number(obs) == 2 + noops
        assert info["ram"]["score"] == 0, "nothing held"


def test_the_cap_truncates_on_its_frame(testcore_path: Path, tmp_path: Path):
    with retro_env(
        testcore_path, tmp_path, obs_size=(8, 8), frameskip=3, max_episode_frames=10
    ) as env:
        _, info = env.reset(seed=0)
        assert info["episode_frame"] == 1 + 3, "the script's frame isn't capped"
        results = [env.step(act(shot=1)) for _ in range(3)]
        assert [r[3] for r in results] == [False, False, True]
        assert [r[1] for r in results] == [3.0, 3.0, 1.0], "the last step stops on the cap"
        assert results[-1][4]["episode_frame"] == 1 + 10
        _, info = env.reset()
        assert not env.step(act())[3], "a reset starts the count again"
    with retro_env(
        testcore_path, tmp_path, obs_size=(8, 8), noop_max=6, max_episode_frames=40
    ) as env:
        for seed in range(5):
            _, info = env.reset(seed=seed)
            frames = info["episode_frame"] - 1
            truncated = False
            while not truncated:
                _, _, _, truncated, info = env.step(act())
                frames += 1
            assert frames == 40 and info["episode_frame"] == 41, "no-ops count"
    with retro_env(testcore_path, tmp_path, obs_size=(8, 8)) as env:
        env.reset(seed=0)
        assert not any(env.step(act())[3] for _ in range(500)), "None: no cap"


def scripted_config(settle_frames: int, wait: int = 0) -> _native.GameConfig:
    """The test core with a reset script of ``wait`` neutral frames then nine that score 3, and
    ``settle_frames``; with
    settle frames, the lag option on (the frame after a load shows what the process ran
    before it, as FBNeo's Toaplan drivers' does), which they are for: 0 says the core's
    savestates hold everything."""
    lag = "on" if settle_frames else "off"
    wait_step = f"\n  {{ press = [], frames = {wait} }}," if wait else ""
    text = f"""
core = "gth_testcore"
settle_frames = {settle_frames}
orientation = 0
content = {{ file = "none.gthc", size = 0, sha1 = "{"0" * 40}", crc32 = "00000000" }}
buttons = {{ a = "shot", b = "bomb" }}
episode = {{ terminate = "score >= 1000" }}
[reset]
script = [{wait_step}
  {{ press = ["start"], frames = 2 }},
  {{ press = [], frames = 3 }},
  {{ press = ["a"], frames = 3 }},
  {{ press = ["b"], frames = 1 }},
]
[ram]
score = {{ memory = "system_ram", offset = 0, size = 4, encoding = "bcd" }}
[core_options]
gth_testcore_lag = "{lag}"
"""
    return _native.GameConfig.parse(text, "scripted config")


def fixed_actions(steps: int) -> list[dict[str, Any]]:
    """A fixed mix of directions and buttons."""
    actions = []
    for i in range(steps):
        h = (i * 2_654_435_761) >> 16
        actions.append(act(h % 9, (h >> 4) & 1, (h >> 5) & 1))
    return actions


def play_episodes(env: RetroEnv, episodes: int, steps: int) -> list[Any]:
    """Every observation, reward, end flag, info and the whole RAM of ``episodes`` episodes
    of the same fixed actions, the first reset seeded."""
    seen: list[Any] = []
    for episode in range(episodes):
        obs, info = env.reset(seed=7 if episode == 0 else None)
        seen.append((obs.tobytes(), info, ram(env)))
        for action in fixed_actions(steps):
            obs, reward, terminated, truncated, info = env.step(action)
            seen.append((obs.tobytes(), reward, terminated, truncated, info, ram(env)))
    return seen


@pytest.mark.parametrize("settle_frames", [0, 1, 2])
@pytest.mark.parametrize(
    "options",
    [
        # The first observation is the frame after the script's last, pooled with it.
        {"frameskip": 1, "maxpool": True},
        {"frameskip": 2, "sticky_prob": 0.25, "noop_max": 5, "max_episode_frames": 60},
    ],
    ids=["maxpool", "sticky"],
)
def test_cached_resets_play_as_the_script_does(
    testcore_path: Path, tmp_path: Path, settle_frames: int, options: dict[str, Any]
):
    """A reset that loads the state cached after the script's head (RetroEnv._reload) gives
    the same episodes as one that runs the whole script: every observation, reward, info and
    the RAM, over episodes after the first."""
    game = scripted_config(settle_frames)
    played = {}
    for cache in (False, True):
        with retro_env(testcore_path, tmp_path, game, obs_size=(HEIGHT, WIDTH), **options) as env:
            env._cache_script = cache
            played[cache] = play_episodes(env, episodes=3, steps=40)
            assert (env._script_state is not None) is cache
    assert played[True] == played[False]


def background_red(obs: np.ndarray) -> int:
    """The background's red: with the lag option, the frame before's number, low 7 bits."""
    return int(obs[100, 0, 0])


@pytest.mark.parametrize("settle_frames", [1, 2])
def test_the_tail_covers_the_inexact_frame_after_a_load(
    testcore_path: Path, tmp_path: Path, settle_frames: int
):
    """The tail covers the inexact frame after a load: under the lag option the first frame
    after a settled load draws the last settle frame's number as red instead of the frame
    before's, and at frameskip 1 with maxpool the first observation pools the script's last
    frame, so that frame must not be the first after the load. In a 128-frame script the
    last settle frame is frame 128, whose number wraps the lag's 7 bits to 0: an inexact
    last frame would draw red 0 where the live script draws 127, and the frame after it
    draws 0 either way, so the pooled first observation shows 127 only when the script's
    last frame is exact. Catches a tail of settle_frames frames at settle_frames 1 (the
    FBNeo games' value) and a tail of one frame at 1 and 2; at 2 a tail of two frames is
    already exact, since only the first frame after a load can differ."""
    game = scripted_config(settle_frames, wait=128 - 9)
    reds = {}
    for cache in (False, True):
        with retro_env(
            testcore_path, tmp_path, game, obs_size=(HEIGHT, WIDTH), maxpool=True
        ) as env:
            env._cache_script = cache
            reds[cache] = []
            for _ in range(3):
                obs, info = env.reset()
                assert info["episode_frame"] == 128 + 1
                reds[cache].append(background_red(obs))
                env.step(act(RIGHT, shot=1))
    assert reds[True] == reds[False] == [127] * 3


@pytest.mark.parametrize("settle_frames", [0, 1])
def test_cached_resets_skip_the_script_s_head(
    testcore_path: Path, tmp_path: Path, settle_frames: int
):
    """The first reset runs the whole script; later ones load the cached state and run only
    the script's last settle_frames + 1 frames, but still count the whole script in
    ``info["episode_frame"]``."""
    tail = settle_frames + 1
    with retro_env(testcore_path, tmp_path, scripted_config(settle_frames)) as env:
        core = env._core
        before = core.frames_run
        assert env.reset(seed=0)[1]["episode_frame"] == 9 + 1
        assert core.frames_run - before == 9 + 1, "the script and the observation's frame"
        for _ in range(3):
            env.step(act(shot=1))
        for seed in (None, 3):
            before = core.frames_run
            _, info = env.reset(seed=seed)
            assert core.frames_run - before == tail + 1, "the tail and the observation's frame"
            assert info["episode_frame"] == 9 + 1
            assert info["ram"] == {"score": 3}


def test_short_scripts_and_chains_run_the_whole_script(testcore_path: Path, tmp_path: Path):
    """A script no longer than its tail caches nothing, and a chained reset runs the whole
    script after its soft reset."""
    with retro_env(testcore_path, tmp_path) as env:
        for _ in range(2):
            before = env._core.frames_run
            env.reset()
            assert env._core.frames_run - before == 1 + 1, "the one-frame script"
        assert env._script_state is None
    with retro_env(testcore_path, tmp_path, scripted_config(0), later_episodes="chain") as env:
        for _ in range(3):
            before = env._core.frames_run
            env.reset()
            assert env._core.frames_run - before == 9 + 1
