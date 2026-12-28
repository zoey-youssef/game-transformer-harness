"""games/gunbird and games/s1945 (FBNeo's Psikyo driver) on the real core and the user's ROMs:
their recordings replay in a fresh process, and a savestate loaded into another core gives the
frames the live run did and, a few steps on, the live run's whole savestate (docs/performance.md,
"FBNeo and savestates"). Four things FBNeo's
savestates didn't hold make them depend on what the process ran before a load, each added by
a commit on our FBNeo fork (docs/cores.md, "Forks"):

- the sprite lists the driver copies out of sprite RAM at each vblank and draws two frames
  later (double-buffered sprites); without them the first two frames after a load show the
  sprites of whatever the process last ran, and settling can't help, since the settle frames
  buffer later sprite RAM than the saved run drew;
- the YM2610's resampling position and carried samples (Gunbird), and the LFO and envelope
  counters of its FM core; without them the chip's phases and volumes drift from the saved
  run's from the first frame after a load (the sound CPU could see it through the ADPCM flags);
- the YMF278B's render position and carried samples (Strikers 1945), which the scan used to
  zero on a load; without them its slots run ahead of the saved run's.

Settle frames stay at 1: FBNeo's libretro port repeats (dupes) the first frame a process
runs, since retro_get_system_av_info flags its video buffer for reallocation, so a fresh
process that loads a state and draws at once shows a cleared frame. The settle frame absorbs
it (docs/games.md, "Settle frames").

Their sprite-list labels (docs/recording-format.md, "Sprite labels") are checked against the
drawn frames, frame-exactly, and `gth capture`'s scripts (docs/recording-format.md, "Scripted
captures") export with them. Both games' owner planes (docs/recording-format.md, "Sprite
masks") are checked against the frames' colours, the palette and the sprites' boxes, and
Gunbird's against its lists' boxes at both read timings (conftest.py's `SpriteCoverage`).

Their RAM variables (games/<id>/README.md) are checked on a scripted session that scores and
loses every ship, on a continue, through the attract demo (never play) and through a whole
game to the ending, with every step's `[reward]`; their searches still narrow to the config's
addresses. Gunbird's item table, which `[ram]` can't hold, leads the ship to a power-up, and over
a scripted session the items, the power and the bombs explain each other.

Our fork's skips of both games' wait loops and of Gunbird's sprite-list copy, on the 68000 and
the Z80 (docs/cores.md, "Wait loops"), are checked against the same play with every pass run.

Skips without the ROM or the pinned core, as on CI (docs/testing.md); an FBNeo build without
the fork's commits isn't the pinned one, so it skips too."""

import collections
import hashlib
import itertools
import random
import tomllib

import numpy as np
import pytest

from gtharness import _native
from gtharness.capture import CREDIT_EVERY, PULSE, capture, player_name
from gtharness.env import GAMES_DIR, RetroEnv
from gtharness.ramsearch import assert_ram, run_script
from gtharness.record import Record
from gtharness.rewards import TERMS, GameReward, score_delta
from gtharness.shards import SPRITE_VISIBLE, Shard, ShardOptions, export_shards
from ram_support import poke_work_ram

GAMES = ["gunbird", "s1945"]
# The core's own picture size, so frames compare unresized.
OBS = (224, 320)
# The frame the check's resets from the state show is the fifth after the load, past the two
# frames the sprite lists are drawn late; the first frame after the load (ColdLoad.warm_first)
# is where those show.
# Steps with no button held from the state on (conftest.py's STATE_STEP), after which the live run's
# whole savestate is compared with the loaded cores'. The sound chips' state (the YM2610's and
# YMF278B's carried samples, the FM core's counters) doesn't reach the frames or RAM a recording
# checks, so only the savestate shows it.
SETTLED_STEPS = 15


@pytest.mark.parametrize("game_id", GAMES)
def test_recordings_replay_and_states_load_alike_in_a_fresh_process(game_id, replay_and_cold_load):
    load = replay_and_cold_load(game_id, obs=OBS, settle_frames=1, settled_steps=SETTLED_STEPS)
    # Why settling stays on: unsettled, a fresh FBNeo process dupes its first frame, so the
    # frame it shows right after the load is the cleared one, not the game's.
    assert not np.array_equal(load.fresh_first_unsettled, load.warm_first)
    assert not load.fresh_first_unsettled.any()


@pytest.mark.parametrize("game_id", GAMES)
def test_a_recording_of_play_replays_in_a_fresh_process(game_id, play_replays):
    play_replays(game_id)


# The sprite-label check's run: from the reset (a game's start), random actions at one frame a
# step; it uses the frames where only pixels near sprites changed.
SPRITE_FRAMES = 2400


def _boxes(shard, frame_index: int, shape: tuple[int, int]) -> np.ndarray:
    """The union of frame index ``frame_index``'s visible sprite boxes."""
    mask = np.zeros(shape, bool)
    for sprite in shard.sprites(frame_index):
        if sprite["flags"] & SPRITE_VISIBLE:
            x, y = max(int(sprite["x"]), 0), max(int(sprite["y"]), 0)
            mask[y : max(int(sprite["y"]) + int(sprite["height"]), 0),
                 x : max(int(sprite["x"]) + int(sprite["width"]), 0)] = True  # fmt: skip
    return mask


@pytest.mark.parametrize("game_id", GAMES)
def test_sprite_labels_are_the_frame_s_own(game_id, rom, core, tmp_path):
    """Each frame's sprite list is the one that frame draws, not its neighbour's: where the
    background stands still, every pixel that changes from frame f - 1 to f lies in a sprite
    box of one of the two frames. Shifting the labels a frame either way leaves the leading or
    trailing edge of each moving sprite uncovered, so the right alignment covers best by a
    clear margin (docs/recording-format.md, "Sprite labels")."""
    content = rom(game_id)
    path = core(game_id)
    data = path.parent.parent
    env = RetroEnv.from_game(
        game_id,
        data,
        frameskip=1,
        obs_size=OBS,
        action_format="flat",
        reward=lambda previous, current: 0.0,
        sticky_prob=0.0,
        max_episode_frames=None,
        noop_max=0,
        credits=1,
        later_episodes="reload",
        maxpool=False,
        grayscale=False,
        rom_dir=content.parent,
        core_path=path,
        record=Record(
            directory=tmp_path / "rec",
            recorder="scripted",
            player="random",
            license="CC0-1.0",
            checks_every=60,
        ),
    )
    rng = np.random.default_rng(5)
    try:
        env.reset()
        for _ in range(SPRITE_FRAMES):
            env.step(int(rng.integers(0, env.config.n_actions)))
    finally:
        env.close()
    options = ShardOptions(
        obs_size=OBS,
        crop=None,
        orientation=0,
        frameskip="recorded",
        filter="all",
        chunk_samples=256,
        interpolation="area",
        maxpool=False,
        grayscale=False,
        sprites=True,
        sprite_masks=False,
    )
    (result,) = export_shards(
        env.recordings, tmp_path / "shards", data, options, jobs=1, rom_dir=content.parent,
        core_path=path,
    )  # fmt: skip
    assert result.error is None, result.error
    with Shard(result.shard) as shard:
        # Unrotated and uncropped, the observation is the native screen.
        assert shard.sprite_hw == "psikyo" and shard.sprite_screen == (OBS[1], OBS[0])
        frames = np.concatenate([shard.frames(c) for c in range(shard.frame_chunks)])
        frames = frames.astype(np.int16)
        shown = shard.episode_frame.astype(np.int64) - 1  # the frame index each sample shows
        assert (np.diff(shown) == 1).all()
        cache: dict[int, np.ndarray] = {}

        def boxes(frame_index: int) -> np.ndarray:
            if frame_index not in cache:
                cache[frame_index] = _boxes(shard, frame_index, OBS)
            return cache[frame_index]

        uncovered = {-1: 0, 0: 0, 1: 0}
        used = 0
        for i in range(2, len(frames) - 2):
            f = int(shown[i])
            changed = np.abs(frames[i] - frames[i - 1]).sum(-1) > 0
            near = boxes(f - 2) | boxes(f - 1) | boxes(f) | boxes(f + 1)
            if not changed.any() or (changed & ~near).any():
                continue  # nothing moved, or the background did
            used += 1
            for shift in uncovered:
                covered = boxes(f - 1 + shift) | boxes(f + shift)
                uncovered[shift] += int((changed & ~covered).sum())
    assert used >= 200, f"only {used} frames with a still background"
    # Measured at the pin: 0 pixels uncovered at the right timing against 82,476 a frame off
    # (gunbird, 1,193 frames used), 27 against 41,555 (s1945, 754); one frame late or early
    # is worse.
    assert uncovered[0] * 1.3 < min(uncovered[-1], uncovered[1]), uncovered


CAPTURE_FRAMES = 2400  # past random-play's first game start (a credit cycle every 480 frames)


@pytest.mark.parametrize("game_id", GAMES)
def test_captures_export_with_sprite_labels(game_id, rom, core, tmp_path):
    """`gth capture`'s scripts (docs/recording-format.md, "Scripted captures") record the game
    from its reset, and the recordings replay without desync into shards with every frame's
    sprite list, losing only the coin and start presses' samples. The reset starts a game, so
    `attract` holds nothing in it (the ship is lost, then GAME OVER and attract mode) while
    random-play moves and shoots, and two seeds' sprites diverge."""
    content = rom(game_id)
    path = core(game_id)
    data = path.parent.parent
    runs = [("attract", None), ("random-play", 0), ("random-play", 1)]
    recordings = [
        capture(
            game_id,
            data,
            tmp_path / "rec",
            script=script,
            frames=CAPTURE_FRAMES,
            frameskip=1,
            seed=seed,
            license="CC0-1.0",
            checks_every=60,
            rom_dir=content.parent,
            core_path=path,
        )
        for script, seed in runs
    ]
    options = ShardOptions(
        obs_size=(112, 160),
        crop=None,
        orientation=0,
        frameskip=1,
        filter="all",
        chunk_samples=256,
        interpolation="area",
        maxpool=False,
        grayscale=False,
        sprites=True,
        sprite_masks=False,
    )
    results = export_shards(
        recordings, tmp_path / "shards", data, options, jobs=3, rom_dir=content.parent,
        core_path=path,
    )  # fmt: skip
    sprites = []
    for (script, seed), result in zip(runs, results, strict=True):
        assert result.error is None, result.error
        with Shard(result.shard) as shard:
            assert shard.meta["recording"]["player"] == player_name(script, seed)
            assert shard.meta["frames"] == CAPTURE_FRAMES
            assert len(shard.sprite_offsets) == CAPTURE_FRAMES + 1
            # Coin and start presses label no sample (the last observation is no sample either).
            presses = int((~shard.frame_labelled).sum())
            assert shard.meta["samples"] == CAPTURE_FRAMES - 1 - presses
            expected = 0 if script == "attract" else 5 * 2 * PULSE  # five credit cycles
            assert presses == expected
            drawn = np.diff(shard.sprite_offsets.astype(np.int64)) > 0
            assert drawn.mean() > 0.5, "most frames draw sprites"
            records = np.concatenate([shard.sprite_chunk(c) for c in range(shard.sprite_chunks)])
            offsets = shard.sprite_offsets.astype(np.int64)
            sprites.append([records[a:b].tobytes() for a, b in itertools.pairwise(offsets)])

    def differing(a, b):
        return sum(x != y for x, y in zip(a[CREDIT_EVERY:], b[CREDIT_EVERY:], strict=True))

    # The first frames, before the coin shows (on frame 13 at the pin), are the same in every
    # capture.
    assert sprites[0][:13] == sprites[1][:13] == sprites[2][:13]
    after = CAPTURE_FRAMES - CREDIT_EVERY
    # Measured at the pin: all 1,920 frames differ, from attract for both seeds and between
    # the seeds, in both games.
    left_attract = [differing(sprites[0], sprites[other]) for other in (1, 2)]
    assert min(left_attract) > after / 2, f"random-play holds nothing: {left_attract}"
    seeds = differing(sprites[1], sprites[2])
    assert seeds > after / 2, f"the seeds' inputs reach a game in play: {seeds} of {after} frames"


# The owner plane's check: frames of random play from the reset, of which it recolours ten.
MASK_FRAMES = 2400
MASK_CHECKED = 10


def _calc_col(palette: bytes) -> np.ndarray:
    """``int64[4096]``: the board's 4,096 palette entries as `_rgb555` of what FBNeo draws
    (psikyo_palette.cpp's CalcCol of the ``Palette`` area's host-order xRGB555 words, each
    channel's 5 bits widened to 8 by repeating the top ones)."""
    c = np.frombuffer(palette, "<u2")[:0x1000].astype(np.int64)
    r, g, b = (c & 0x7C00) >> 7, (c & 0x03E0) >> 2, (c & 0x001F) << 3
    return _rgb555(np.stack([r | r >> 5, g | g >> 5, b | b >> 5], -1))


def _rgb555(pixels: np.ndarray) -> np.ndarray:
    """Each ``[..., 3]`` 8-bit pixel's top 5 bits per channel, packed: the same for a CalcCol
    colour and for that colour after the core's 16-bit output (RGB565 or 0RGB1555) and the
    frame pipeline's widening back to 8 bits, so it compares them exactly."""
    q = pixels.astype(np.int64) >> 3
    return q[..., 0] << 10 | q[..., 1] << 5 | q[..., 2]


@pytest.mark.parametrize("game_id", GAMES)
def test_owner_planes_recolour_the_frames(game_id, rom, core, tmp_path):
    """The owner plane (docs/recording-format.md, "Sprite masks") says who drew each pixel
    last: wherever it names sprite i, the frame's colour is one of the 16 palette entries of
    sprite i's palette (palette * 16 + the tile's pixel, CalcCol of the ``Palette`` area as
    the frame drew it), and wherever it names a tilemap layer, one of that layer's 1,024
    entries (0x800 and 0xC00 on). Ten frames are checked, five of them with the most pixels
    where a layer drew over a listed sprite's box (tilemap over sprite). Another sprite's
    palette, the control, matches far less, so the check tells palettes apart; that every
    sprite-coded pixel of every sample lies in its list entry's box tells apart neighbouring
    entries, which often share a palette. The shard's
    planes are the live core's (`RetroEnv.area`), read with its palettes after the reset and
    each step; frames drawn during a palette change are skipped, as their colours predate
    the change."""
    content = rom(game_id)
    path = core(game_id)
    data = path.parent.parent
    env = RetroEnv.from_game(
        game_id,
        data,
        frameskip=1,
        obs_size=OBS,
        action_format="flat",
        reward=lambda previous, current: 0.0,
        sticky_prob=0.0,
        max_episode_frames=None,
        noop_max=0,
        credits=1,
        later_episodes="reload",
        maxpool=False,
        grayscale=False,
        rom_dir=content.parent,
        core_path=path,
        record=Record(
            directory=tmp_path / "rec",
            recorder="scripted",
            player="random",
            license="CC0-1.0",
            checks_every=60,
        ),
    )
    rng = np.random.default_rng(7)
    palettes, planes = [], []

    def read_areas() -> None:
        palette, plane = env.area("Palette"), env.area("Psikyo owner plane")
        assert palette is not None and plane is not None
        palettes.append(palette)
        planes.append(plane)

    try:
        if env.control("owner plane") is not None:  # a core that keeps the plane on request
            env.set_control("owner plane", 1)
        env.reset()
        read_areas()  # the reset's observation is the first sample's
        for _ in range(MASK_FRAMES):
            env.step(int(rng.integers(0, env.config.n_actions)))
            read_areas()
    finally:
        env.close()
    options = ShardOptions(
        obs_size=OBS,
        crop=None,
        orientation=0,
        frameskip="recorded",
        filter="all",
        chunk_samples=256,
        interpolation="area",
        maxpool=False,
        grayscale=False,
        sprites=True,
        sprite_masks=True,
    )
    (result,) = export_shards(
        env.recordings, tmp_path / "shards", data, options, jobs=1, rom_dir=content.parent,
        core_path=path,
    )  # fmt: skip
    assert result.error is None, result.error
    with Shard(result.shard) as shard:
        codes = shard.sprite_mask_codes
        first, layers = int(codes["first_sprite"]), codes["layers"]
        masks = np.concatenate([shard.sprite_masks(c) for c in range(shard.frame_chunks)])
        frames = np.concatenate([shard.frames(c) for c in range(shard.frame_chunks)])
        assert masks.shape == (len(shard), OBS[0], OBS[1])
        # Sample 0 shows the reset's frame and sample i the one after step i - 1: each
        # sample's plane is the live run's at that point (the last observation is no sample).
        assert len(shard) == len(planes) - 1
        for i in range(len(shard)):
            assert masks[i].tobytes() == planes[i], f"sample {i}'s plane"

        # Every pixel coded as sprite k lies in list entry k's decoded box. Neighbouring
        # entries often share a palette (a bullet stream, one enemy's parts) but not a place,
        # so this catches an index off by one or a list from the other buffer half, which the
        # palette check below would let through.
        in_box = 0
        for i in range(len(shard)):
            sprites = shard.sample_sprites(i)
            ys, xs = np.nonzero((masks[i] >= first) & (masks[i] < first + len(sprites)))
            k = masks[i][ys, xs].astype(np.int64) - first
            x, y = sprites["x"].astype(np.int64)[k], sprites["y"].astype(np.int64)[k]
            w, h = sprites["width"].astype(np.int64)[k], sprites["height"].astype(np.int64)[k]
            outside = (xs < x) | (xs >= x + w) | (ys < y) | (ys >= y + h)
            assert not outside.any(), (
                f"sample {i}: {int(outside.sum())} sprite pixels outside their sprite's box, "
                f"first at {(int(xs[outside][0]), int(ys[outside][0]))} for entry "
                f"{int(k[outside][0])}"
            )
            in_box += len(k)
        assert in_box > 1_000_000, in_box  # 34,034,790 / 62,827,962 at the pin

        # Tilemap over sprite: where layer n drew last over the box of a listed sprite the
        # driver draws before it (priority <= n + 1, psikyo_tile.cpp's PsikyoTileRender).
        over = np.zeros(len(shard), np.int64)
        for i in range(len(shard)):
            lowest = np.full(OBS, 4, np.int64)  # the lowest priority of a box over each pixel
            for sprite in shard.sample_sprites(i):
                if sprite["flags"] & SPRITE_VISIBLE:
                    x, y = max(int(sprite["x"]), 0), max(int(sprite["y"]), 0)
                    box = lowest[y : max(int(sprite["y"]) + int(sprite["height"]), 0),
                                 x : max(int(sprite["x"]) + int(sprite["width"]), 0)]  # fmt: skip
                    np.minimum(box, int(sprite["priority"]), out=box)
            for n in range(2):
                over[i] += int(((masks[i] == layers[f"tilemap{n}"]) & (lowest <= n + 1)).sum())
        # A frame drawn while the game rewrote its palette (a fade) used the colours from
        # before the step's writes, so only frames whose step left the palette unchanged are
        # checked: the colours read after the step are the frame's own.
        steady = np.array([i > 0 and palettes[i] == palettes[i - 1] for i in range(len(shard))])
        over[~steady] = -1
        busiest = np.argsort(-over, kind="stable")[: MASK_CHECKED // 2]
        rest = np.setdiff1d(np.nonzero(steady)[0], busiest)
        rest = rest[np.linspace(0, len(rest) - 1, 4 * MASK_CHECKED).astype(int)]
        checked = np.concatenate([busiest, rng.choice(rest, MASK_CHECKED // 2, replace=False)])
        assert over[busiest].min() > 0, "no frame draws a layer over a sprite"

        counts = {"sprite": [0, 0], "control": [0, 0], "layer": [0, 0], "backdrop": [0, 0]}
        for i in checked:
            colours = _calc_col(palettes[i])
            plane, frame = masks[i], frames[i]
            sprites = shard.sample_sprites(i)
            drawn = (plane >= first) & (plane < first + len(sprites))
            index = plane[drawn].astype(np.int64) - first
            block = sprites["palette"].astype(np.int64)[index][:, None] * 16 + np.arange(16)
            other = (block + 16) % 0x200  # the next palette, for the control
            pixels = _rgb555(frame[drawn])
            for name, entries in (("sprite", block), ("control", other)):
                ok = (colours[entries] == pixels[:, None]).any(-1)
                counts[name][0] += int(ok.sum())
                counts[name][1] += len(ok)
            for n, base in enumerate((0x800, 0xC00)):
                at = plane == layers[f"tilemap{n}"]
                ok = np.isin(_rgb555(frame[at]), colours[base : base + 0x400])
                counts["layer"][0] += int(ok.sum())
                counts["layer"][1] += len(ok)
            # The backdrop is the clear colour, entry 0x800 or 0x80F.
            backdrop = _rgb555(frame[plane == int(codes["backdrop"])])
            counts["backdrop"][0] += int(np.isin(backdrop, colours[[0x800, 0x80F]]).sum())
            counts["backdrop"][1] += len(backdrop)
    # Measured at the pin, Gunbird / Strikers 1945: 111,981 / 230,725 sprite pixels, all
    # matching, 18% / 25% for the control (neighbouring palettes share colours); 604,819 /
    # 486,075 layer pixels, all matching; 1,440 / 2,626-2,627 layer pixels over sprite boxes in
    # the five busiest frames; 2,103 / 1,994 of 2,400 frames with a steady palette. The reset
    # starts a game, whose layers cover the whole screen, so no checked frame shows the
    # backdrop (attract mode's did, all matching); any backdrop pixel must still match.
    sprite, control, layer, _ = (ok / max(total, 1) for ok, total in counts.values())
    assert counts["sprite"][1] > 10_000 and counts["layer"][1] > 10_000, counts
    assert sprite == 1.0, counts
    assert layer == 1.0 and counts["backdrop"][0] == counts["backdrop"][1], counts
    assert control < {"gunbird": 0.3, "s1945": 0.6}[game_id], counts


COVERAGE_FRAMES = 2400


def test_the_coverage_check_tells_gunbird_s_read_timing(rom, core, tmp_path, sprite_coverage):
    """The sprite boards' coverage check (conftest.py's `SpriteCoverage`, docs/recording-
    format.md, "Sprite labels") on a random-play capture's owner planes: every pixel a sprite
    drew lies in the boxes of the sample's own list (Psikyo is read before the frame), and the
    list an after-frame read would give (shift +1) covers less, as does the one a
    frame earlier."""
    content = rom("gunbird")
    path = core("gunbird")
    data = path.parent.parent
    recording = capture(
        "gunbird",
        data,
        tmp_path / "rec",
        script="random-play",
        frames=COVERAGE_FRAMES,
        frameskip=1,
        seed=0,
        license="CC0-1.0",
        checks_every=60,
        rom_dir=content.parent,
        core_path=path,
    )
    options = ShardOptions(
        obs_size=OBS,
        crop=None,
        orientation=0,
        frameskip=1,
        filter="all",
        chunk_samples=256,
        interpolation="area",
        maxpool=False,
        grayscale=False,
        sprites=True,
        sprite_masks=True,
    )
    (result,) = export_shards(
        [recording], tmp_path / "shards", data, options, jobs=1, rom_dir=content.parent,
        core_path=path,
    )  # fmt: skip
    assert result.error is None, result.error
    with Shard(result.shard) as shard:
        codes = shard.sprite_mask_codes
        pixels = np.concatenate(
            [
                sprite_coverage.from_plane(shard.sprite_masks(c), codes)
                for c in range(shard.frame_chunks)
            ]
        )
        score = sprite_coverage.score(shard, pixels)
    # Measured at the pin: 1.0 at shift 0, 0.9836 at -1 and 0.9843 at +1. Psikyo's sprites
    # move a pixel or two a frame and overlap, so a neighbour's boxes cover most of a frame's
    # sprite pixels: the right timing is the one that covers them all.
    assert score[0] == 1.0, score
    assert max(score[-1], score[1]) < 0.995, score


# RAM variables (games/<id>/game.toml's [ram], games/<id>/README.md) and the reset, which coins,
# starts a one-player game and ends where the ship first answers the d-pad: a scripted session
# from the reset taps the shot until every ship is lost, and pins where the score rises, the
# lives fall and the episode ends, while a RAM search over every view, filtered with the same
# values, narrows to the config's score alone.
RAM_FRAMESKIP = 3
SHOT = 1  # flat action: no direction, the shot slot (game.toml: b)
NOOP = 0
RIGHT = 3 * 16  # flat action: right (docs/actions.md), no button
RIGHT_MASK = 1 << 7  # RetroPad right
# Per game, measured at the pin with the shot tapped (held, it fires once, so scores
# nothing): the score at some steps after the reset, the (step, lives) of each death, the
# last being GAME OVER, where the episode terminates.
RAM_PINS = {
    "gunbird": {
        "scores": {43: 500, 100: 500, 260: 700, 400: 700},
        "deaths": [(230, 2), (465, 1), (533, 0)],
    },
    "s1945": {
        # At step 99 the HUD's copy (0x22cc) still shows 3000: a step behind.
        "scores": {18: 500, 73: 1500, 84: 2500, 99: 3500, 302: 4500},
        "deaths": [(121, 2), (222, 1), (310, 0)],
    },
}
# Where the ship starts, in the upright screen's pixels (x from the left, y from the bottom).
START_XY = {"x": 64, "y": 64}
# Their RAM at the reset's end, the mode flags included (game.toml).
START_RAM = {"score": 0, "lives": 3, "stage": 0, "playing": 1, "game_over": 0, "cleared": 0}
# The variables only one of them maps, there too.
EXTRA_START_RAM = {"gunbird": {"power": 0, "bombs": 2}, "s1945": {"bombs": 2, "boss_down": 0}}


def _start_ram(game_id, frameskip):
    """The variables after the reset, whose no-op step scrolls Strikers 1945 on."""
    at = {1: 45, RAM_FRAMESKIP: 46}[frameskip]
    scrolls = {"scroll": at, "scroll_back": at} if game_id == "s1945" else {}
    return {**START_RAM, **START_XY, **EXTRA_START_RAM[game_id], **scrolls}


def _env(game_id, core_path, frameskip):
    return RetroEnv.from_game(
        game_id,
        core_path.parent.parent,
        frameskip=frameskip,
        obs_size=(16, 16),  # nothing looks at the observations
        action_format="flat",
        reward=score_delta,
        sticky_prob=0.0,
        max_episode_frames=None,
        noop_max=0,
        credits=1,
        later_episodes="reload",
        maxpool=False,
        grayscale=False,
        core_path=core_path,
    )


@pytest.mark.parametrize("game_id", GAMES)
def test_the_reset_starts_a_game_with_the_ship_under_control(game_id, rom, core):
    """The reset leaves a one-player game at its start (3 ships, score 0, past the boot frames
    whose garbage score_delta would pay) and ends where the ship first answers the d-pad, so a
    policy's first action counts: a 1-frame press of right moves the ship 2 pixels, the same
    press on the frame right after the script (where the reset runs its no-op frame, at
    frameskip 1) moves it too, and on the script's last frame moves nothing."""
    rom(game_id)
    env = _env(game_id, core(game_id), frameskip=1)
    try:
        _, info = env.reset()
        assert info["ram"] == _start_ram(game_id, 1)
        _, reward, terminated, truncated, info = env.step(RIGHT)
        for _ in range(20):  # the ship answers a few frames late
            assert (reward, terminated, truncated) == (0.0, False, False)
            _, reward, terminated, truncated, info = env.step(NOOP)
        assert (info["ram"]["x"], info["ram"]["y"]) == (START_XY["x"] + 2, START_XY["y"])

        # The script ends exactly where a press starts to count: on the frame right after it
        # a press moves the ship, on its last frame the same press is lost.
        script = env._config.reset_inputs
        assert script[-1][0] == 0, script
        for inputs, moved in (
            ([*script, (RIGHT_MASK, 1), (0, 20)], 2),
            ([*script[:-1], (0, script[-1][1] - 1), (RIGHT_MASK, 1), (0, 21)], 0),
        ):
            env._core.reset()
            env._core.run_inputs(inputs)
            ram, terminated = env._core.read_ram(env._config)
            assert not terminated
            assert (ram["x"], ram["y"]) == (START_XY["x"] + moved, START_XY["y"])
    finally:
        env.close()


@pytest.mark.parametrize("game_id", GAMES)
def test_ram_score_rises_and_lives_fall_and_the_episode_ends_at_game_over(game_id, rom, core):
    rom(game_id)
    env = _env(game_id, core(game_id), frameskip=RAM_FRAMESKIP)
    pins = RAM_PINS[game_id]
    try:
        _, info = env.reset()
        assert info["ram"] == _start_ram(game_id, RAM_FRAMESKIP)
        search = _native.RamSearch(env._core, "system_ram", _native.ram_search_views())

        scores, deaths, total = {}, [], 0.0
        for step in itertools.count(1):
            lives = info["ram"]["lives"]
            _, reward, terminated, truncated, info = env.step(SHOT if step % 2 else NOOP)
            total += reward
            assert not truncated
            # terminate = "lives == 0 || cleared": GAME OVER, and nothing before it.
            assert terminated == (info["ram"]["lives"] == 0), (step, info["ram"])
            # The mode flags: in play throughout, GAME OVER on the step lives reaches 0.
            assert info["ram"]["playing"] == 1 and not info["ram"]["cleared"], info["ram"]
            assert info["ram"]["game_over"] == int(terminated), (step, info["ram"])
            if step in pins["scores"]:
                scores[step] = info["ram"]["score"]
                left = search.filter(env._core, "equals", pins["scores"][step])
            if info["ram"]["lives"] != lives:
                deaths.append((step, info["ram"]["lives"]))
                if info["ram"]["lives"]:  # (at GAME OVER it goes back to the start's)
                    # The ship's y drops below the screen when it is hit, before lives falls.
                    assert info["ram"]["y"] < 0, info["ram"]
            if terminated:
                break
            assert step < 2000, "no GAME OVER"
        assert scores == pins["scores"]
        assert deaths == pins["deaths"]
        assert_ram(info["ram"], "stage", 0)
        assert total == info["ram"]["score"] == max(pins["scores"].values())
        # The score's view and the 2-byte view of its low word (the score is below 65536).
        assert left == 2
        found = search.candidates(left)
    finally:
        env.close()
    variable = tomllib.loads((GAMES_DIR / game_id / "game.toml").read_text())["ram"]["score"]
    # Both lie in the score's bytes, and the config's view is one of them.
    start, end = variable["offset"], variable["offset"] + variable["size"]
    assert all(start <= c["offset"] < end for c in found), found
    assert "be4-swap16" in {c["view"] for c in found if c["offset"] == start}, found


# Per game, at the pin: the step at which the first stage clear raises `stage`, playing as
# test_lives_stay_up_through_a_stage_clear does: at the boss kill in Strikers 1945, as the
# next stage starts (after the stage-clear scenes) in Gunbird.
STAGE_CLEAR_STEP = {"gunbird": 3553, "s1945": 2392}
STAGE_STEPS_AFTER = 1500  # through the stage-clear screens and well into the next stage
STAGE_FLY_OFF = 300  # the most steps between the ship's fly-off and `stage` going up


@pytest.mark.parametrize("game_id", GAMES)
def test_lives_stay_up_through_a_stage_clear(game_id, rom, core):
    """`lives == 0` ends an episode only at GAME OVER, not at a stage clear: played from the
    reset (the shot tapped, a seeded random direction every 20 steps) with the lives byte put
    back to 3 through a savestate whenever it reaches 1, the first boss falls, and through the
    clear and on into the next stage lives never reads 0 and the episode never ends. The ship
    flies off the top at the clear, so y passes 272 there (448 in gunbird, 386 in s1945): it
    first does within STAGE_FLY_OFF steps of `stage` going up, and in Strikers 1945 it is
    still above 272 after `stage` goes up (with the clear), while in Gunbird it is all over by
    then (`stage` goes up as the next stage starts)."""
    rom(game_id)
    env = _env(game_id, core(game_id), frameskip=RAM_FRAMESKIP)
    lives = tomllib.loads((GAMES_DIR / game_id / "game.toml").read_text())["ram"]["lives"]
    rng = random.Random(0)
    try:
        env.reset()
        cleared, top, top_after, fly_off = None, 0, 0, None
        for step in range(STAGE_CLEAR_STEP[game_id] + STAGE_STEPS_AFTER):
            if step % 20 == 0:
                direction = rng.randrange(9)
            _, _, terminated, truncated, info = env.step(direction * 16 + step % 2)
            ram = info["ram"]
            assert ram["lives"] > 0 and not terminated and not truncated, (step, ram)
            if cleared is None and ram["stage"] == 1:
                cleared = step
            if cleared is not None:
                assert ram["stage"] >= 1, (step, ram)
                top_after = max(top_after, ram["y"])
            top = max(top, ram["y"])
            if fly_off is None and ram["y"] > 272:
                fly_off = step
            if ram["lives"] == 1:
                poke_work_ram(env, lives["offset"], 3)
        assert cleared == STAGE_CLEAR_STEP[game_id]
        assert top > 272 and fly_off is not None, top
        assert abs(fly_off - cleared) < STAGE_FLY_OFF, (fly_off, cleared)
        assert (top_after > 272) == (game_id == "s1945"), (top_after, fly_off, cleared)
    finally:
        env.close()


def _search(game_id, core_path, script):
    env = _env(game_id, core_path, frameskip=1)
    try:
        env.reset()
        search, counts = run_script(env, GAMES_DIR / game_id / "searches" / script)
        return search.candidates(counts[-1])
    finally:
        env.close()


@pytest.mark.parametrize("game_id", GAMES)
def test_lives_search_script_finds_the_configs_address(game_id, rom, core):
    """games/<id>/searches/lives.toml narrows to the config's lives byte (and its BCD view):
    the evidence for the address, rerun so a core bump that moves it is caught."""
    rom(game_id)
    found = _search(game_id, core(game_id), "lives.toml")
    variable = tomllib.loads((GAMES_DIR / game_id / "game.toml").read_text())["ram"]["lives"]
    assert {(c["memory"], c["offset"]) for c in found} == {(variable["memory"], variable["offset"])}
    assert (variable["size"], variable["encoding"]) in {(c["size"], c["encoding"]) for c in found}


@pytest.mark.parametrize("game_id", GAMES)
@pytest.mark.parametrize("axis", ["x", "y"])
def test_position_search_scripts_keep_the_configs_word(game_id, axis, rom, core):
    """games/<id>/searches/{x,y}.toml keep the config's word (read as le2: a search has no
    signed view, and the ship's position is positive while it is in play) among a few words
    that follow the ship: copies that lag it or are offset from it (game.toml, [ram.x])."""
    rom(game_id)
    found = _search(game_id, core(game_id), f"{axis}.toml")
    variable = tomllib.loads((GAMES_DIR / game_id / "game.toml").read_text())["ram"][axis]
    assert (variable["size"], variable["encoding"]) == (2, "sle")
    words = {(c["offset"], c["view"]) for c in found}
    assert (variable["offset"], "le2") in words, sorted(words)
    # At the pin: 5 (Gunbird) or 6 (Strikers 1945) aligned words, the ship's and its copies.
    assert len({offset for offset, view in words if view == "le2" and offset % 2 == 0}) <= 6, words


@pytest.mark.parametrize(
    ("game_id", "name", "copies"),
    [("gunbird", "power", []), ("gunbird", "bombs", []), ("s1945", "bombs", [0x22D2])],
)
def test_power_and_bomb_searches_find_the_configs_address(game_id, name, copies, rom, core):
    """games/<id>/searches/{power,bombs}.toml narrow to the config's byte, and its known copies."""
    rom(game_id)
    found = _search(game_id, core(game_id), f"{name}.toml")
    variable = tomllib.loads((GAMES_DIR / game_id / "game.toml").read_text())["ram"][name]
    assert [(c["memory"], c["offset"], c["size"], c["encoding"]) for c in found] == [
        (variable["memory"], offset, variable["size"], variable["encoding"])
        for offset in [variable["offset"], *copies]
    ]


# Gunbird's table of items (games/gunbird/README.md, "Items"), in 16-bit words.
ITEMS, ITEM_WORDS, ITEM_SLOTS = 0x37EC // 2, 0x2C // 2, 32
ITEM_P, ITEM_B = 0x3551C, 0x35534
ITEM_COINS = (0x3554C, 0x35564)


def _gunbird_items(env):
    """{slot: (kind, x, y)} of the items on screen."""
    ram = np.frombuffer(env._core.memory(2), dtype="<i2")
    table = ram[ITEMS : ITEMS + ITEM_SLOTS * ITEM_WORDS].reshape(ITEM_SLOTS, ITEM_WORDS)
    return {
        slot: (int(w[16]) << 16 | int(w[17]) & 0xFFFF, int(w[0]), int(w[2]))
        for slot, w in enumerate(table)
        if w[18] != -1
    }


def _moved_on(item, now):
    """Whether a slot that held ``item`` a frame ago holds another now (``now``, None if free): a
    slot is often free for a frame or more, but an item can take it on the very frame it empties.
    An item moves a few pixels a frame at most, the scroll included."""
    return now is None or now[0] != item[0] or max(abs(now[1] - item[1]), abs(now[2] - item[2])) > 6


def _at_ship(item, ram, reach=30):
    return abs(item[1] - ram["x"]) <= reach and abs(item[2] - ram["y"]) <= reach


GUNBIRD_SHIP_STATE, GUNBIRD_LEVEL_3_COUNT, GUNBIRD_CLOCK = 0x326, 0x31C, 0x212
GUNBIRD_PLAYS, GUNBIRD_HIT, GUNBIRD_LAST_HIT = 17, 1, 69
GUNBIRD_ITEM_FRAMES = 40_000
GUNBIRD_ITEM_SEED = 35
# What the session holds at the pin, so that each rule is put to the test.
GUNBIRD_ITEM_PINS = {
    **{"P": 103, "B": 5, "coin": 9},  # picked up
    **{"picked up in a scene": 2, "refilled": 2},  # while the ship is in a scene; slot reused
    **{"left": 8, "wiped": 2},  # gone at the screen's edge, or as a stage starts
    **{"lost": 68, "lost at level 3": 6, "level 3 ran out": 3, "bomb": 28},
    **{"touched at a level": 11, "touched at level 0": 4},  # a P or a B appears at the ship
}


def test_gunbird_s_power_bombs_and_items_explain_each_other(rom, core):
    """games/gunbird/README.md, "RAM variables" and "Items", over a scripted session
    (`_gunbird_item_session`), with a seed whose session holds every case the README names. The
    rules hold for other seeds too: 0 to 39 were run at the pin."""
    rom("gunbird")
    env = _env("gunbird", core("gunbird"), frameskip=1)
    try:
        assert _gunbird_item_session(env, GUNBIRD_ITEM_SEED) == GUNBIRD_ITEM_PINS
    finally:
        env.close()


def _gunbird_word(work, offset):
    return int.from_bytes(work[offset : offset + 2], "little")


def _past_the_edge(item):
    return not (-8 < item[1] < 232 and -8 < item[2] < 328)


def _took_effect(item, before, ram):
    """Whether the frame's change of RAM holds what picking up ``item`` does."""
    points = ram["score"] - before["score"]
    if item[0] == ITEM_P:
        return ram["power"] > before["power"] or (before["power"] == 3 and points >= 2000)
    return ram["bombs"] > before["bombs"] if item[0] == ITEM_B else points >= 200


def _gunbird_item_session(env, seed):
    """Plays Gunbird frame by frame from the reset, with seeded moves (half the time towards an
    item) and bombs, and checks on each frame in play that every change of `power` and `bombs` has
    its cause and every item that goes has its effect or leaves at the screen's edge; what is left
    at a stage's clear is wiped as the next stage starts. A ship lost leaves a P 11 frames after the
    hit, and from level 3 a second at 21; the last leaves one at each, whatever its level. These
    are the game's own frames, fewer than the emulator's when the game slows down. The lives
    byte is put back to 3 through a savestate until the last ships. Returns how often each
    case came."""
    rng = random.Random(seed)
    up, down, left, right, shot, bomb = (1 << b for b in (4, 5, 6, 7, 0, 8))
    seen = collections.Counter()
    born_at, hit, losses, last_hit = [], None, [], None
    env.reset()
    ram, _ = env._core.read_ram(env._config)
    work = env._core.memory(2)
    items = _gunbird_items(env)
    goal = move = 0
    for frame in itertools.count(1):
        if frame % 20 == 1:
            goal, move = rng.random() < 0.5, rng.choice([0, up, down, left, right])
        buttons = move
        near = [i for i in items.values() if i[0] in (ITEM_P, ITEM_B)] or list(items.values())
        if goal and near:
            _, x, y = min(near, key=lambda i: abs(i[1] - ram["x"]) + abs(i[2] - ram["y"]))
            buttons = right if x > ram["x"] + 4 else left if x < ram["x"] - 4 else 0
            buttons |= up if y > ram["y"] + 4 else down if y < ram["y"] - 4 else 0
        buttons |= shot if frame % 6 < 3 else 0
        buttons |= bomb if frame % 900 < 4 else 0
        before, before_items, before_work = ram, items, work
        env._core.run_inputs([(buttons, 1)])
        ram, _ = env._core.read_ram(env._config)
        items, work = _gunbird_items(env), env._core.memory(2)
        state, was = work[GUNBIRD_SHIP_STATE], before_work[GUNBIRD_SHIP_STATE]
        now = _gunbird_word(work, GUNBIRD_CLOCK)
        gone = [i for slot, i in before_items.items() if _moved_on(i, items.get(slot))]
        born = [
            i
            for slot, i in items.items()
            if slot not in before_items or _moved_on(before_items[slot], i)
        ]
        born_at += [now] * sum(i[0] == ITEM_P for i in born)
        assert {i[0] for i in born} <= {ITEM_P, ITEM_B, *ITEM_COINS}, (frame, born)
        if last_hit is not None:
            if now == last_hit + 25:
                break
            continue
        if was == GUNBIRD_PLAYS and state in (GUNBIRD_HIT, GUNBIRD_LAST_HIT):
            if state == GUNBIRD_LAST_HIT:
                assert (before["lives"], ram["lives"]) == (1, 0), (frame, ram)
                last_hit = now
                continue
            # Or a scene, before a boss or from a stage's clear on: then no loss follows.
            hit = (now, ram["power"])
        if ram["playing"] and not before["playing"]:  # the next stage starts
            assert all(_moved_on(i, items.get(slot)) for slot, i in before_items.items()), frame
            seen["wiped"] += len(before_items)
        if ram["playing"] and before["playing"]:
            # An item can leave beside a ship at the screen's edge: there its effect tells.
            left_screen = [
                i
                for i in gone
                if _past_the_edge(i) and not (_at_ship(i, before) and _took_effect(i, before, ram))
            ]
            picked = [i for i in gone if i not in left_screen]
            assert all(_at_ship(i, before) for i in picked), (frame, picked, before)
            seen["left"] += len(left_screen)
            seen["picked up in a scene"] += len(picked) if was == GUNBIRD_HIT else 0
            seen["refilled"] += sum(slot in items for slot, i in before_items.items() if i in gone)
            ps = sum(i[0] == ITEM_P for i in picked)
            bs = sum(i[0] == ITEM_B for i in picked)
            coins = len(picked) - ps - bs
            seen.update(P=ps, B=bs, coin=coins)
            raised = min(3, before["power"] + ps) - before["power"]
            assert ram["score"] - before["score"] >= 2000 * (ps - raised) + 200 * coins
            if ram["lives"] < before["lives"]:  # 60 frames after the hit
                assert now == hit[0] + 60 and not picked, (frame, hit)
                losses.append(hit)
                assert (ram["power"], ram["bombs"]) == (0, 2), (frame, ram)
                seen["lost"] += 1
            else:
                power = ram["power"] - before["power"] - raised
                bombs = ram["bombs"] - before["bombs"] - bs
                count = _gunbird_word(before_work, GUNBIRD_LEVEL_3_COUNT)
                if power:
                    touched = any(i[0] == ITEM_P and _at_ship(i, ram) for i in born)
                    ran_out = before["power"] == 3 and count <= 1
                    assert power == -1 and touched != ran_out, (frame, before, ram, born)
                    seen["touched at a level" if touched else "level 3 ran out"] += 1
                if bombs:
                    dropped = any(i[0] == ITEM_B and _at_ship(i, ram) for i in born)
                    assert bombs == -1 and (dropped or buttons & bomb), (frame, before, ram)
                    assert not dropped or before["power"] == 0, (frame, before)
                    seen["touched at level 0" if dropped else "bomb"] += 1
        if frame < GUNBIRD_ITEM_FRAMES and ram["lives"] == 1:
            poke_work_ram(env, 0x328, 3)
            ram = {**ram, "lives": 3}
        assert frame < GUNBIRD_ITEM_FRAMES + 20_000, "the last ship isn't lost"
    for at, level in losses:
        assert at + 11 in born_at and (level < 3 or at + 21 in born_at), (at, level)
    assert {last_hit + 11, last_hit + 21} <= set(born_at), (last_hit, born_at[-4:])
    seen["lost at level 3"] = sum(level == 3 for _, level in losses)
    return dict(seen)


def test_gunbird_s_item_table_leads_the_ship_to_a_power_up(rom, core):
    """games/gunbird/README.md, "Items": bombs the first enemies from the reset, which leaves a P,
    and steers for it by the table alone. The P's slot is free again on the frame `power` goes
    up, with the ship at it."""
    rom("gunbird")
    env = _env("gunbird", core("gunbird"), frameskip=1)
    up, down, left, right = (1 << b for b in (4, 5, 6, 7))  # RetroPad bits
    try:
        _, info = env.reset()
        assert _gunbird_items(env) == {}
        env._core.run_inputs([(1 << 8, 8)])  # the bomb (A)
        ram, _ = env._core.read_ram(env._config)
        assert (ram["bombs"], ram["power"]) == (info["ram"]["bombs"] - 1, 0)
        for _ in range(400):
            before = _gunbird_items(env)
            powerups = [(x, y) for kind, x, y in before.values() if kind == ITEM_P]
            buttons = 0
            if powerups:
                (x, y), *_ = powerups
                buttons |= right if x > ram["x"] + 4 else left if x < ram["x"] - 4 else 0
                buttons |= up if y > ram["y"] + 4 else down if y < ram["y"] - 4 else 0
            env._core.run_inputs([(buttons, 1)])
            ram, _ = env._core.read_ram(env._config)
            if ram["power"]:
                break
            assert len(_gunbird_items(env)) >= len(before)
        assert ram["power"] == 1 and len(powerups) == 1, (ram, before)
        assert ITEM_P not in {kind for kind, _, _ in _gunbird_items(env).values()}
        assert abs(x - ram["x"]) <= 24 and abs(y - ram["y"]) <= 28, (x, y, ram)
    finally:
        env.close()


def _psikyo_env(game_id, rom, core, credits, record=None, **overrides):
    """A Psikyo game on the pinned core with its `[reward]` table, at the RAM tests' settings
    unless ``overrides`` (RetroEnv arguments) say otherwise."""
    content = rom(game_id)
    core_path = core(game_id)
    config = _native.GameConfig.load(GAMES_DIR / game_id / "game.toml")
    options = (
        dict(
            core_path=core_path,
            content_path=content,
            system_dir=core_path.parent.parent / "system",
            frameskip=RAM_FRAMESKIP,
            obs_size=(16, 16),
            action_format="flat",
            reward=GameReward(config),
            reset_state=None,
            sticky_prob=0.0,
            max_episode_frames=None,
            credits=credits,
            noop_max=0,
            later_episodes="reload",
            maxpool=False,
            grayscale=False,
            record=record,
            game_id=game_id,
        )
        | overrides
    )
    env = RetroEnv(config, **options)
    return env, content, core_path


def _gunbird_env(rom, core, credits, record=None, **overrides):
    """Gunbird's `_psikyo_env`."""
    return _psikyo_env("gunbird", rom, core, credits, record, **overrides)


# Per game, its `[reward]` weights (game.toml): a point's is the score's.
REWARD_WEIGHTS = {
    "gunbird": {"stage_clear": 1.0, "life_loss": -1.0, "score": 0.00001},
    "s1945": {"stage_clear": 1.0, "life_loss": -1.0, "score": 0.00004},
}


@pytest.mark.parametrize("game_id", GAMES)
def test_the_reward_on_one_credit(game_id, rom, core):
    """The `[reward]` table (game.toml) on one credit, as training runs it: every step's
    reward is -1.0 per ship lost plus the score weight per point, each of the three ships
    gives exactly one -1.0 on the step `lives` falls (the last on the GAME OVER step, where
    `game_over` goes 1 with it, counted once), and the score terms sum to the final score: on
    one credit the continue screen is never reached, so its added 1 can't count."""
    env, _, _ = _psikyo_env(game_id, rom, core, credits=1)
    point = REWARD_WEIGHTS[game_id]["score"]
    try:
        assert env.config.reward_weights == REWARD_WEIGHTS[game_id]
        _, info = env.reset()
        losses, points, total = [], [], 0.0
        for step in itertools.count(1):
            before = info["ram"]
            _, reward, terminated, truncated, info = env.step(SHOT if step % 2 else NOOP)
            ram, terms = info["ram"], info["reward_terms"]
            assert not truncated
            assert reward == pytest.approx(-terms["life_loss"] + point * terms["score"])
            assert terms["life_loss"] == int(ram["lives"] == before["lives"] - 1), (step, ram)
            assert terms["stage_clear"] == 0 and terms["score"] == ram["score"] - before["score"]
            total += reward
            if terms["life_loss"]:
                losses.append((step, ram["lives"], ram["game_over"]))
            points.append(terms["score"])
            if terminated:
                break
            assert step < 2000, "no GAME OVER"
    finally:
        env.close()
    assert [(lives, over) for _, lives, over in losses] == [(2, 0), (1, 0), (0, 1)], losses
    assert [step for step, _, _ in losses] == [step for step, _ in RAM_PINS[game_id]["deaths"]]
    final = info["ram"]["score"]
    assert sum(points) == final > 100
    assert total == pytest.approx(-3.0 + point * final)


@pytest.mark.parametrize("game_id", GAMES)
def test_continues_and_their_recording_replays_through_them(game_id, rom, core, tmp_path):
    """With two credits the env runs the game's continue script (game.toml) at the first GAME
    OVER: the ships come back (3) with the score's ones digit counting the continue, the
    episode goes on to the second GAME OVER, and its recording marks the continue and exports
    in a fresh process without a desync, the `playing` filter going past the continue. The
    game's reward (`GameReward`) counts every ship lost, the continue's included, and the
    points scored, not the continue's added 1."""
    record = Record(
        directory=tmp_path / "recordings",
        recorder="scripted",
        player="unit test",
        license="CC0-1.0",
        checks_every=60,
    )
    env, content, core_path = _psikyo_env(game_id, rom, core, credits=2, record=record)
    point = REWARD_WEIGHTS[game_id]["score"]
    data = core_path.parent.parent
    try:
        _, info = env.reset()
        credits, total, sums = [], 0.0, dict.fromkeys(TERMS, 0)
        for step in itertools.count(1):
            _, reward, terminated, truncated, info = env.step(SHOT if step % 2 else NOOP)
            assert not truncated
            terms = info["reward_terms"]
            total += reward
            sums = {name: sums[name] + terms[name] for name in TERMS}
            if info["credit"] != (credits[-1][1] if credits else 1):
                credits.append((step, info["credit"], dict(info["ram"])))
                # The continue's step: the last ship lost, no points (the continue's 1 isn't).
                assert terms == {"stage_clear": 0, "life_loss": 1, "score": 0}, terms
            if terminated:
                break
            assert step < 4000, "no second GAME OVER"
        ((step_2, credit, ram),) = credits
        assert step_2 == RAM_PINS[game_id]["deaths"][-1][0], "the first GAME OVER's step"
        assert credit == 2 and ram["lives"] == 3 and ram["score"] % 10 == 1, ram
        assert ram["playing"] == 1 and ram["game_over"] == 0, ram
        assert info["credit"] == 2 and info["ram"]["lives"] == 0
        final = info["ram"]["score"]
        assert sums == {"stage_clear": 0, "life_loss": 6, "score": final - 1}, (sums, final)
        assert final > 100, "points scored"
        assert total == pytest.approx(-6.0 + point * (final - 1))
    finally:
        env.close()
    (path,) = env.recordings
    continues = tomllib.loads((path / _native.META_TOML).read_text())["credit"]["continues"]
    assert len(continues) == 1
    (result,) = export_shards(
        [path],
        tmp_path / "shards",
        data,
        ShardOptions(
            obs_size=(16, 16),
            crop="game",
            orientation="game",
            frameskip="recorded",
            filter="playing",
            chunk_samples=256,
            interpolation="area",
            maxpool=False,
            grayscale=False,
            sprites=False,
            sprite_masks=False,
        ),
        jobs=1,
        rom_dir=content.parent,
        core_path=core_path,
    )
    assert result.error is None, result.error
    with Shard(result.shard) as shard:
        credit = shard.credit
        assert credit[0] == 1 and credit[-1] == 2 and (np.diff(credit.astype(int)) >= 0).all()
        names = list(shard.meta["ram_names"])
        (ends,) = shard.continue_ram.tolist()
        assert dict(zip(names, ends, strict=True))["lives"] == 0, "the continue screen"


# Per game, at the pin, from power-on with no input: frames the attract demo plays through
# (two of its games and the titles around them), and the frame of the reset script on which
# `playing` first reads 1.
ATTRACT = {
    "gunbird": {"frames": 12000, "first_playing": 800},
    "s1945": {"frames": 12000, "first_playing": 954},
}


@pytest.mark.parametrize("game_id", GAMES)
def test_the_attract_demo_is_not_play(game_id, rom, core):
    """From power-on with no input the title and the attract demo cycle, the demo setting
    `lives` while it plays (3, then 0 at its end); `playing` reads 0 on every frame there (the
    mode is 4 on the title, 8 in the demo), so neither the demo's end nor the power-on RAM
    counts as a ship lost (the rule gth-play and the ROM sweep rewind on, frame by frame). In
    the reset script `playing` turns 1 on the pinned frame, after the select screen, and stays
    1 to the script's end."""
    env, _, _ = _psikyo_env(game_id, rom, core, credits=1)
    config = env.config
    try:
        env._core.reset()
        before, demos = None, 0
        for frame in range(1, ATTRACT[game_id]["frames"] + 1):
            env._core.run_inputs([(0, 1)])
            ram, _ = env._core.read_ram(config)
            assert ram["playing"] == 0, (frame, ram)
            if before is not None and before["lives"] == 0 and ram["lives"] == 3:
                demos += 1
            before = ram
        assert demos >= 2, "two demo games seen"
        env._core.reset()
        playing = []
        for buttons, frames in config.reset_inputs:
            for _ in range(frames):
                env._core.run_inputs([(buttons, 1)])
                playing.append(env._core.read_ram(config)[0]["playing"])
        first = ATTRACT[game_id]["first_playing"]
        assert playing.index(1) + 1 == first and all(playing[first - 1 :]), "in play"
    finally:
        env.close()


# Per game, a whole game at the pin, in steps after the reset (frameskip 3; the step's last
# frame from power-on is the script's frames + 3 + 3 * step, and 196 more, the continue
# script's, from the continue on): credit 1's deaths, the step whose GAME OVER the continue
# answers, the steps at which `stage` goes up, the step the ending sets `cleared`, the
# reset's frames, the highest `stage` at which `playing` can read 0 (loop 1's, between its
# stages and at its end) and the most points one step scores.
WHOLE_GAME = {
    # Gunbird's `stage` goes up as the next stage starts: 7 stages a loop, 2 loops, 13 ups.
    "gunbird": {
        "deaths": [(1186, 2), (1306, 1)],
        "continue": 1373,
        "stages": [
            *(3461, 6217, 9155, 12997, 16943, 22605),  # loop 1's stages 2 to 7 start
            29113,  # loop 2's first stage starts
            *(31607, 34299, 37387, 41091, 44977, 50586),  # loop 2's stages 2 to 7 start
        ],
        "cleared": 56887,
        "reset_frames": 892,
        "loop_1": 6,
        "most_points": 5000,
    },
    # Strikers 1945's goes up at each boss kill but the last: 8 stages a loop, 2 loops, 15 ups.
    "s1945": {
        "deaths": [(115, 2), (222, 1)],
        "continue": 368,
        "stages": [
            *(2379, 4935, 7687, 10096, 12639, 15471, 18147),  # loop 1's bosses 1 to 7
            22317,  # loop 1's last boss
            *(25293, 27592, 30358, 32884, 35379, 38160, 41089),  # loop 2's bosses 1 to 7
        ],
        "cleared": 45425,  # loop 2's last boss: the ending
        "reset_frames": 1047,
        "loop_1": 8,
        "most_points": 50000,
    },
}


@pytest.mark.parametrize("game_id", GAMES)
def test_the_ram_through_a_whole_game(game_id, rom, core):
    """The RAM variables over a scripted game to its ending, on two credits: the shot tapped
    and a seeded random direction every 20 steps, from the reset. Credit 1 loses its three
    ships (the last one's GAME OVER answered by the continue script on the same step); from
    the continue on, the lives byte is put back to 3 through a savestate whenever it reads 1,
    so the game goes on through both loops' bosses to the ending. `stage` goes up by one at
    the pinned steps, and never down; `playing` reads 0 only under loop 1's stage-clear
    scenes (loop 2's have none, and loop 1's end reads 64, so 0 too) and at the ending, and no
    ship is lost while it does; `cleared` reads 1 only at the ending, where the episode ends
    (`terminate = "lives == 0 || cleared"`) with ships left. Every step's reward is the
    `[reward]` table's: +1.0 a stage, -1.0 a ship, the score weight a point. Takes about 90
    seconds a game."""
    env, _, _ = _psikyo_env(game_id, rom, core, credits=2)
    pins = WHOLE_GAME[game_id]
    point = REWARD_WEIGHTS[game_id]["score"]
    lives = tomllib.loads((GAMES_DIR / game_id / "game.toml").read_text())["ram"]["lives"]
    rng = random.Random(0)
    try:
        _, info = env.reset()
        deaths, stages, credit_2, sums = [], [], None, dict.fromkeys(TERMS, 0)
        most_points = 0
        before = dict(info["ram"])
        for step in itertools.count(1):
            if step % 20 == 1:
                direction = rng.randrange(9)
            _, reward, terminated, truncated, info = env.step(direction * 16 + step % 2)
            ram, terms = info["ram"], info["reward_terms"]
            expected = terms["stage_clear"] - terms["life_loss"] + point * terms["score"]
            assert reward == pytest.approx(expected), (step, reward, terms)
            most_points = max(most_points, terms["score"])
            sums = {name: sums[name] + terms[name] for name in TERMS}
            assert not truncated
            if ram["lives"] < before["lives"]:  # the raw byte: life_loss already reads playing
                assert before["playing"] == 1, (step, before, ram)
            if credit_2 is None and info["credit"] == 2:
                credit_2 = step
                assert terms["life_loss"] == 1 and ram["lives"] == 3, (step, terms, ram)
            elif credit_2 is None and ram["lives"] != before["lives"]:
                deaths.append((step, ram["lives"]))
            if ram["stage"] != before["stage"]:
                assert ram["stage"] == before["stage"] + 1 == len(stages) + 1, (step, ram)
                assert terms["stage_clear"] == 1 and ram["playing"] == 1, (step, terms, ram)
                stages.append(step)
            assert ram["game_over"] == 0, (step, ram)  # ships left, or a continue on its step
            assert terminated == bool(ram["cleared"]), (step, ram)
            if terminated:
                break
            if not ram["playing"]:
                # Loop 1's stage-clear scenes, between a boss kill and the next stage's start.
                assert ram["stage"] <= pins["loop_1"], (step, ram)
            assert step < 60_000, "no ending"
            if credit_2 is not None and ram["lives"] == 1:
                poke_work_ram(env, lives["offset"], 3)
                ram = {**ram, "lives": 3}
            before = dict(ram)
        assert deaths == pins["deaths"]
        assert credit_2 == pins["continue"]
        assert stages == pins["stages"]
        assert step == pins["cleared"]
        assert info["credit"] == 2 and ram["stage"] == len(stages) and ram["lives"] > 0, info
        assert ram["playing"] == 0 and sums["stage_clear"] == len(stages), (ram, sums)
        assert env._core.frames_run == pins["reset_frames"] + 3 * step + 196
        # The most points one step scores at the pin, so the score weight keeps a step's score
        # term small next to a stage or a ship (game.toml).
        assert most_points == pins["most_points"], most_points
    finally:
        env.close()


GUNBIRD_SCRIPT_FRAMES = 889
RETRO_MEMORY_SYSTEM_RAM = 2


def _gunbird_episodes(rom, core, cache: bool, options: dict) -> list:
    """Three episodes of the same fixed actions on Gunbird, the first reset seeded: each
    observation's hash, each reward, end flags, info and the whole RAM; with ``cache`` False
    every reset runs the whole script (RetroEnv._reload)."""
    env, _, _ = _gunbird_env(rom, core, credits=1, obs_size=OBS, **options)
    try:
        env._cache_script = cache
        actions = random.Random(5).choices(range(env.config.n_actions), k=150)
        seen = []
        for episode in range(3):
            obs, info = env.reset(seed=11 if episode == 0 else None)
            seen.append(
                (hashlib.sha256(obs).hexdigest(), info, env.memory(RETRO_MEMORY_SYSTEM_RAM))
            )
            for action in actions:
                obs, *rest = env.step(action)
                seen.append(
                    (hashlib.sha256(obs).hexdigest(), *rest, env.memory(RETRO_MEMORY_SYSTEM_RAM))
                )
        assert (env._script_state is not None) is cache
        return seen
    finally:
        env.close()


@pytest.mark.parametrize(
    "options",
    [
        # The first observation is the frame after the script's last, pooled with it.
        {"frameskip": 1, "maxpool": True, "sticky_prob": 0.0, "noop_max": 0},
        {"frameskip": 4, "maxpool": False, "sticky_prob": 0.25, "noop_max": 30},
    ],
    ids=["maxpool", "sticky"],
)
def test_gunbird_s_cached_resets_play_as_its_script_does(rom, core, options):
    """Resets after the first load the state cached after Gunbird's reset script's head and
    run only its tail (docs/games.md, "Reset"): every observation, reward, info and the RAM of
    later episodes are the ones running the whole script gives."""
    options = {**options, "max_episode_frames": 400}
    assert _gunbird_episodes(rom, core, True, options) == _gunbird_episodes(
        rom, core, False, options
    )


def test_gunbird_s_later_resets_skip_the_script(rom, core):
    """The first reset runs the 889-frame script; later ones run its last two frames (settle
    frames + 1) after loading the cached state, and still count the whole script."""
    env, _, _ = _gunbird_env(rom, core, credits=1)
    try:
        core_ = env._core
        assert env.config.settle_frames == 1
        assert sum(frames for _, frames in env.config.reset_inputs) == GUNBIRD_SCRIPT_FRAMES
        for tail in (GUNBIRD_SCRIPT_FRAMES, 2, 2):
            before = core_.frames_run
            _, info = env.reset()
            assert core_.frames_run - before == tail + RAM_FRAMESKIP
            assert info["episode_frame"] == GUNBIRD_SCRIPT_FRAMES + RAM_FRAMESKIP
            for _ in range(20):
                env.step(0)
    finally:
        env.close()


# How often the fork skips passes of each game's loops over WAIT_LOOP_FRAMES of the test's input
# after the reset, with the loops the build knows on the 68000 and on the Z80. Only the pinned
# build's loops are listed: a build that has lost some (Gunbird's two 68000 wait loops alone
# were `(2, None)`, 43,749 skips) fails rather than passing with part of the speed-up gone. The
# emulation is deterministic, so the counts are exact: one loop that is no longer recognised
# changes them, where "more than 0" would pass on the other loops alone. A bump that changes
# them needs the check in docs/cores.md, "Wait loops", step 5.
WAIT_LOOP_FRAMES = 4000
WAIT_LOOP_SKIPS = {
    # The 68000's two wait loops and its sprite-list copy, and the Z80's idle loop
    "gunbird": ((3, 1), {"wait loop skips": 51_747, "z80 wait loop skips": 18_977}),
    # The 68000's main loop and the Z80's idle loop
    "s1945": ((1, 1), {"wait loop skips": 45_029, "z80 wait loop skips": 14_658}),
}


def _play_with_wait_loops(
    game_id: str, rom, core, mode: int
) -> tuple[list[bytes], dict[str, int], dict[str, int]]:
    """Every frame's picture, RAM, sound and (each tenth) savestate of scripted play with the
    core's control ``wait loops`` at ``mode``, its counters for that play, and the skips this build
    should count."""
    env, _, _ = _psikyo_env(game_id, rom, core, credits=1)
    expected_known, expected = WAIT_LOOP_SKIPS[game_id]
    try:
        if env.control("wait loops") is None:
            pytest.skip("this FBNeo build doesn't skip wait loops")
        known = (env.control("wait loops known"), env.control("z80 wait loops known"))
        assert known == expected_known, (
            "a build that knows other loops: count its skips (docs/cores.md)"
        )
        names = [
            n
            for cpu in ("", "z80 ")
            if env.control(cpu + "wait loop skips") is not None
            for n in (cpu + "wait loop skips", cpu + "wait loop mismatches")
        ]
        env.set_control("wait loops", mode)
        env.reset(seed=0)
        before = [env.control(name) for name in names]
        env._core.audio_capture = True
        masks = env.config.joypad_table()
        rng = random.Random(0)
        seen = []
        for frame in range(WAIT_LOOP_FRAMES):
            if frame % 4 == 0:
                mask = rng.choice(masks)
            env._core.run_inputs([(mask, 1)])
            digest = hashlib.sha256(env._core.native_frame().tobytes() + env._core.memory(2))
            digest.update(env._core.take_audio().tobytes())
            if frame % 10 == 0:
                digest.update(env._core.serialize())
            seen.append(digest.digest())
        counts = {n: env.control(n) - b for n, b in zip(names, before, strict=True)}
        return seen, counts, expected
    finally:
        env.close()


@pytest.mark.parametrize("game_id", GAMES)
def test_skipping_wait_loops_changes_nothing(game_id, rom, core):
    """With the loops skipped (1), run in full (0), and run in full while the core compares each
    pass it would have skipped with what the skip would have left (2)."""
    skipped, counts, expected = _play_with_wait_loops(game_id, rom, core, 1)
    full, full_counts, _ = _play_with_wait_loops(game_id, rom, core, 0)
    checked, checked_counts, _ = _play_with_wait_loops(game_id, rom, core, 2)
    assert full_counts == dict.fromkeys(counts, 0)
    assert checked_counts == dict.fromkeys(counts, 0) | expected
    assert counts == checked_counts
    for frames in (skipped, checked):
        first = next((i for i, (a, b) in enumerate(zip(frames, full, strict=True)) if a != b), None)
        assert first is None, f"frame {first} differs from the full run's"
