"""The PC Engine games with RAM variables, and the arcade and Mega Drive games mapped the same way,
on the pinned core and the user's ROMs, one table for all of them (tests/pce_ram.toml;
docs/games.md, "RAM variables of a PC Engine game"): whole random games through GAME OVER, a
whole game to the ending, continues, the attract demo, and the search scripts. scripts/pce_ram.py
has the runs and the rules they check on every frame, and measures the table. Skips without the
ROMs or the core, as on CI (docs/testing.md)."""

import importlib.util
import itertools
import shutil
import statistics
import tomllib
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from gtharness import _native
from gtharness.env import GAMES_DIR, RetroEnv
from gtharness.errors import HarnessError
from gtharness.rewards import (
    GameReward,
    SteadyScore,
    lost_a_life,
    points_gained,
    score_delta,
    stages_cleared,
)
from gtharness.shards import Shard, ShardOptions, export_shards

ROOT = Path(__file__).parent.parent
spec = importlib.util.spec_from_file_location("pce_ram", ROOT / "scripts" / "pce_ram.py")
pce_ram = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pce_ram)

GAMES = pce_ram.table()
every_game = pytest.mark.parametrize("game", GAMES)


@pytest.fixture
def machine(rom, core):
    """``machine(game)``: the game on its core, closed after the test."""
    machines = []

    def load(game: str):
        machines.append(pce_ram.Machine(game, rom(game), core(game)))
        return machines[-1]

    yield load
    for loaded in machines:
        loaded.core.close()


def scripts(game: str) -> list[Path]:
    return sorted((GAMES_DIR / game / "searches").glob("*.toml"))


@every_game
def test_the_config_has_what_training_needs(game: str):
    """Needs no ROM: the variables, an episode that ends, a script per variable, a README, and the
    picture check's numbers for a game with both `scroll` and `boss`, or the fights for one with
    `boss` alone."""
    config = _native.GameConfig.load(GAMES_DIR / game / "game.toml")
    needed = {"score", "lives", "game_over", "playing", "stage", "cleared"}
    assert needed <= set(config.ram_names)
    over = dict.fromkeys(config.ram_names, 0)
    assert not config.terminated(over | {"playing": 1, "lives": 1})
    assert config.terminated(over | {"playing": 1, "game_over": 1})
    assert config.terminated(over | {"cleared": 1})
    assert {path.stem for path in scripts(game)} == set(pce_ram.raw_variables(game))
    assert (GAMES_DIR / game / "README.md").is_file()
    both = {"scroll", "boss"} <= set(config.ram_names)
    assert [name in GAMES[game] for name in ("scrolling", "fight_lost")] == [both, both]
    alone = "boss" in config.ram_names and not both
    assert ("fights" in GAMES[game]["held"]) == alone
    assert not alone or "boss" in GAMES[game]["demo"]["still"]


@pytest.mark.parametrize("game", [game for game in GAMES if "fights" in GAMES[game]["held"]])
def test_boss_is_on_where_the_pinned_game_had_a_fight(game: str):
    """Needs no ROM: the config's `boss` at every set of values its variables had in the whole game
    `pin` played, which the other tests play only the first stages of."""
    held = GAMES[game]["held"]
    text = (GAMES_DIR / game / "game.toml").read_text(encoding="utf-8")
    assert held["names"] == pce_ram.boss_inputs(tomllib.loads(text))
    for boss, seen in ((1, held["on"]), (0, held["off"])):
        assert seen
        for values in seen:
            ram = dict(zip(held["names"], values, strict=True))
            assert pce_ram.boss_of(text, ram) == boss, ram


@pytest.mark.parametrize("game", [game for game in GAMES if "points" in GAMES[game]])
def test_a_stages_points_weigh_as_much_as_its_clear(game: str):
    """Needs no ROM: `[reward]` pays 1 for a stage, takes 1 for a ship, and its score weight makes
    the median stage of the whole games in `points` come to about 1."""
    weights = _native.GameConfig.load(GAMES_DIR / game / "game.toml").reward_weights
    assert (weights["stage_clear"], weights["life_loss"]) == (1.0, -1.0)
    stages = len(GAMES[game]["held"]["stages"])
    assert len(GAMES[game]["points"]) >= 3
    assert all(len(row) in (stages, stages + 1) for row in GAMES[game]["points"])
    typical = statistics.median(itertools.chain(*GAMES[game]["points"]))
    assert 0.75 <= weights["score"] * typical <= 1.33


def test_every_game_with_a_reward_has_its_points():
    """Needs no ROM. Five games have theirs only in their README's "Reward"."""
    elsewhere = {"samuraia", "gunbird2", "tengai", "s1945ii", "s1945iii"}
    paid = {g for g in GAMES if raw_reward(g)} - elsewhere
    assert paid == {game for game in GAMES if "points" in GAMES[game]}


def raw_reward(game: str) -> dict | None:
    return pce_ram.raw_config(game).get("reward")


def test_every_hucard_with_ram_variables_is_in_the_table():
    """Needs no ROM. Gunhed came first and has a test file of its own."""
    found = set()
    for path in GAMES_DIR.glob("*-pce/game.toml"):
        if _native.GameConfig.load(path).ram_names:
            found.add(path.parent.name)
    assert found == {game for game in GAMES if game.endswith("-pce")}


@every_game
def test_random_games_to_game_over(machine, game: str):
    """Every frame keeps the rules (`pce_ram.Game`), every ship lost is counted once, and the
    episode ends at GAME OVER."""
    loaded = machine(game)
    for pinned in GAMES[game]["games"]:
        assert pce_ram.random_game(loaded, pinned["seed"]) == pinned


@pytest.mark.parametrize("game", [game for game in GAMES if "hud" in GAMES[game]])
def test_the_picture_shows_the_score_and_the_ships(machine, game: str):
    """On every frame of the random games: the score's digits and the ships in reserve, read off
    the picture, are the variables' (`pce_ram.screen`)."""
    assert pce_ram.screen(machine(game), GAMES[game]) == GAMES[game]["screen"]


@pytest.mark.parametrize("game", [game for game in GAMES if "scrolling" in GAMES[game]])
def test_the_picture_moves_with_the_scroll_and_a_fight_holds_it(machine, game: str):
    """The whole game against its pictures, whose background's shift is measured without the RAM
    (`pce_ram.scrolling`): outside the fights the picture moves when `scroll` does, and stands when
    it doesn't. One fight a stage, over before the stage is, in which `scroll` is 0; each has the
    WARNING near its start, the same sign on the picture in all of them. The ship's way left or
    right doesn't move `scroll`. Then the last ship lost in each fight: `boss` stays 1 through
    GAME OVER and a continue, and goes with the game."""
    loaded, entry, states = machine(game), GAMES[game], {}
    assert pce_ram.follows_ship(loaded) == 0
    found = pce_ram.scrolling(loaded, entry, states)
    assert found == entry["scrolling"]
    moved, stood, _ = found["moves"]
    assert moved > 0.95 * (moved + stood) and moved > 500
    moved, stood, _ = found["stands"]
    assert moved <= 1 and stood >= 10
    assert found["sign"] > 600
    ends = [*entry["held"]["stages"], entry["held"]["cleared"]]
    starts = [0, *ends[:-1]]
    assert len(found["fights"]) == len(ends)
    for (on, off, _), start, end in zip(found["fights"], starts, ends, strict=True):
        assert start < on < off < end
    assert pce_ram.fight_lost(loaded, entry, states) == entry["fight_lost"]


@every_game
def test_continues_get_back_to_the_same_stage(machine, game: str):
    entry = GAMES[game]
    loaded = machine(game)
    if "continued" not in entry:
        assert loaded.config.continue_inputs == []
        return
    assert pce_ram.continued(loaded, entry) == entry["continued"]


CHOICES = [(game, choice) for game in GAMES for choice in GAMES[game].get("choices", [])]


@pytest.mark.parametrize(
    ("game", "choice"), CHOICES, ids=[f"{game}-{choice['what']}" for game, choice in CHOICES]
)
def test_what_else_people_choose(machine, game: str, choice: dict):
    """Recordings take other planes, teams and courses than the reset script: their ships, stages,
    clear and extra ships read right too (`pce_ram.chosen_game`)."""
    found = pce_ram.chosen_game(machine(game), GAMES[game], choice)
    assert found == {key: choice[key] for key in choice if key not in pce_ram.CHOICE}


@every_game
def test_the_attract_demo_is_not_play(machine, game: str):
    """Without input from power-on, and again after a game, past its menu, through demos that lose
    ships (the table says how often): `playing` is 0 on every frame, and 1 again once Run starts
    a game. It turns 1 in the reset script and stays 1, by the rules of `pce_ram.Start`, as in the
    starts from the demo."""
    loaded, pinned = machine(game), GAMES[game]["demo"]
    assert pce_ram.demo(loaded, pinned) == pinned["falls"]
    loaded.reset()
    first = loaded.ram["stage"]
    loaded.power_on()
    start = pce_ram.Start(loaded.ram, first)
    for buttons, frames in loaded.config.reset_inputs:
        for _ in range(frames):
            loaded.run(buttons)
            start.step(loaded.ram)
    assert start.ram["playing"] == 1


@every_game
def test_a_whole_game_and_the_search_scripts(machine, game: str, tmp_path: Path):
    """The ship kept alive through every stage to the ending, with one boss fight a stage where the
    game has `boss` and no `scroll`; two ships lost from places before and after the end of each
    stage, with `stage` never going back, and the last ship, with a continue after it, late stages
    and high scores among them; then each search script on the savestates of that run and of the
    others: it leaves its variable's bytes, and `copies`. A few minutes a game; a slow one plays
    only its first stages (`tested`)."""
    loaded, entry = machine(game), GAMES[game]
    wanted: dict[str, list[int]] = {"play": [], "held": [], "demo": []}
    for path in scripts(game):
        for step in tomllib.loads(path.read_text(encoding="utf-8"))["step"]:
            run, frame = Path(step["state"]).stem.split("-")
            wanted[run].append(int(frame))
    held = dict.fromkeys(itertools.chain(wanted.pop("held"), *pce_ram.boundary_frames(entry)))
    settings = {key: entry["held"][key] for key in pce_ram.HELD if key in entry["held"]}
    ends, stop = entry.get("tested"), pce_ram.tested_until(entry)
    whole = pce_ram.held_game(loaded, settings, held, stop=stop)
    paid = whole.pop("points", None)
    if ends:
        assert whole == {
            key: entry["held"][key][:ends] for key in ("stages", "fights") if key in entry["held"]
        }
    else:
        assert settings | whole == entry["held"]
        if "points" in entry:
            assert paid == entry["points"][0]
    assert pce_ram.lose_near(loaded, entry, held) == entry["near"][:ends]
    if "continued" in entry:
        assert pce_ram.continue_near(loaded, entry, held) == entry["near_continued"][:ends]

    states = pce_ram.save_moments(loaded, entry, wanted)
    states |= {f"held-{frame}": state for frame, state in held.items()}
    searches = tmp_path / "searches"
    shutil.copytree(GAMES_DIR / game / "searches", searches)
    (searches / "states").mkdir(exist_ok=True)
    for name, state in states.items():
        (searches / "states" / f"{name}.state").write_bytes(state)
    copies = entry.get("copies", {})
    for name, variable in pce_ram.raw_variables(game).items():
        search, _ = _native.RamSearch.run_script(loaded.core, searches / f"{name}.toml")
        key = "address" if loaded.map else "offset"
        found = [(c[key], pce_ram.view(c)) for c in search.candidates(10)]
        offsets = sorted([variable[key], *copies.get(name, [])])
        assert found == [(offset, pce_ram.view(variable)) for offset in offsets], name


@every_game
def test_an_episode_of_the_env_ends_at_game_over(rom, core, game: str):
    """Through `RetroEnv`, idle: one credit ends at GAME OVER with the last ship counted, and
    with a second the episode goes on, if the game has a continue. Where the game has a
    `[reward]`, it takes 1 for each ship, once, and pays the points."""
    rom(game)
    config = _native.GameConfig.load(GAMES_DIR / game / "game.toml")
    reward = GameReward(config) if config.reward_weights else score_delta
    core_path = core(game)
    credits = 2 if "continued" in GAMES[game] else 1
    env = RetroEnv.from_game(
        game,
        core_path.parent.parent,
        frameskip=4,
        obs_size=(16, 16),
        action_format="flat",
        reward=reward,
        sticky_prob=0.0,
        max_episode_frames=None,
        noop_max=0,
        credits=credits,
        later_episodes="reload",
        maxpool=False,
        grayscale=False,
        core_path=core_path,
    )
    try:
        _, info = env.reset()
        first, resumed, lost, total = info["ram"], [], 0, 0.0
        assert first["playing"] == 1 and first["score"] == 0 and first["stage"] in (0, 1)
        for _ in range(20000):
            credit = info["credit"]
            _, step_reward, terminated, truncated, info = env.step(0)
            if reward is not score_delta:
                terms = info["reward_terms"]
                assert step_reward == pytest.approx(reward.total(terms))
                lost, total = lost + terms["life_loss"], total + step_reward
            if info["credit"] > credit:
                resumed.append(info["ram"])
            if terminated or truncated:
                break
        assert terminated and info["ram"]["game_over"] == 1 and info["credit"] == credits
        assert [ram["lives"] for ram in resumed] == [first["lives"]] * (credits - 1)
        assert all(ram["game_over"] == 0 and ram["playing"] == 1 for ram in resumed)
        if reward is not score_delta:
            # `lives` counts the ship in play where it is 1 before the last loss.
            losses = GAMES[game]["games"][0]["losses"]
            in_play = losses[-2][1] if len(losses) > 1 else 1
            assert lost == (first["lives"] + 1 - in_play) * credits
            assert -lost <= total < 0
    finally:
        env.close()


PSIKYO = ("gunbird", "s1945")
"""Two games whose own tests are in tests/test_psikyo.py."""
JUNK = (
    "`score` and `stage` read the boot RAM test's junk, the demo's and (Gunbird) a stage of 255 at"
    " the character select; they can't be 0 where `playing` is, as it is between the stages too"
)


@pytest.mark.parametrize(
    "game",
    [
        *GAMES,
        *(pytest.param(g, marks=pytest.mark.xfail(strict=True, reason=JUNK)) for g in PSIKYO),
    ],
)
def test_a_recording_from_power_on_exports(machine, rom, core, game: str, tmp_path: Path):
    """As a person's recording starts (`power_on_recording`): every variable can be read on every
    frame of the boot, its RAM test included, and `playing` and `game_over` are never both 1 before
    a ship is lost. The reward's score term adds up to the game's own score, so nothing before the
    game is paid as points, nor is a score that reads wrong for a while, up or down; no stage is
    paid."""
    recording, first, ram = power_on_recording(machine(game), game, tmp_path)
    samples = exported(rom, core, game, recording, tmp_path / "all", "all")
    assert samples[-1]["playing"] == 1 and samples[0]["playing"] == 0
    assert ram["score"] >= samples[-1]["score"] > 0
    pays_the_game(game, samples, first)
    pairs = itertools.pairwise(samples)
    alive = itertools.takewhile(lambda pair: not lost_a_life(*pair), pairs)
    assert not [now for _, now in alive if now["playing"] and now["game_over"]]


@pytest.mark.parametrize("game", [*GAMES, *PSIKYO])
def test_the_playing_filter_keeps_the_game_and_nothing_before_it(
    machine, rom, core, game: str, tmp_path: Path
):
    """The same recording, exported with the "playing" filter: from the first sample with
    `playing` 1, though the player pressed buttons on the title and the select screens before, to
    the recording's last. What those screens leave in the RAM is never paid."""
    recording, first, ram = power_on_recording(machine(game), game, tmp_path)
    samples = exported(rom, core, game, recording, tmp_path / "playing", "playing")
    assert samples[0]["playing"] == samples[-1]["playing"] == 1
    # 600 frames of random play are 150 samples.
    assert len(samples) >= 148 and ram["score"] >= samples[-1]["score"]
    pays_the_game(game, samples, first)


@pytest.mark.parametrize("game", [*(game for game in GAMES if "continued" in GAMES[game]), *PSIKYO])
def test_a_continue_pays_for_nothing_but_play(machine, game: str):
    """Each frame of the continue script, twice: a recording of a person who continues has them. No
    step pays more than a few enemies, whatever the RAM holds while the next credit is set up, and
    no stage is paid (but where `restaged` says that `stage` is 0 on the title). After a later
    stage, `pce_ram.continued` checks that."""
    loaded = machine(game)
    restaged = GAMES.get(game, {}).get("restaged", False)
    loaded.reset()
    for seed in (1, 2):
        plays = itertools.islice(loaded.random_play(seed), 60000)
        was = next(ram for _ in pce_ram.play(loaded, plays, []) if (ram := loaded.ram)["game_over"])
        for buttons, frames in loaded.config.continue_inputs:
            for _ in range(frames):
                loaded.run(buttons)
                now = loaded.ram
                assert points_gained(was, now) <= 2000, (was, now)
                assert restaged or not stages_cleared(was, now), (was, now)
                was = now
        assert was["playing"] and not was["game_over"]


@pytest.mark.parametrize("game", [game for game in GAMES if "title_demo" in GAMES[game]])
def test_a_continue_after_a_demo_pays_for_nothing_either(machine, game: str):
    """The last ship is lost in the second stage, and a demo runs on the title before CONTINUE. It
    may not change the `stage`, which would rise again with the continue."""
    loaded, entry = machine(game), GAMES[game]
    held = entry["held"]
    inputs = loaded.random_play(held["seed"], held.get("tap", 0.0))
    pce_ram.to_game_over(loaded, pce_ram.second_stage(loaded, held, inputs), inputs)
    was, demos = loaded.ram, 0
    assert was["stage"] > entry["games"][0]["stage"]
    _, *script = loaded.config.continue_inputs
    for buttons, frames in [(0, entry["title_demo"]), *script]:
        for _ in range(frames):
            loaded.run(buttons)
            now = loaded.ram
            demos += now["demo"] > was["demo"]
            assert points_gained(was, now) <= 2000 and not stages_cleared(was, now), (was, now)
            assert not lost_a_life(was, now), (was, now)
            was = now
    assert demos and was["playing"] and not was["game_over"]


@pytest.mark.parametrize("game", [game for game in GAMES if "new_game" in GAMES[game]])
def test_a_new_game_after_game_over_pays_nothing(machine, game: str):
    """The last ship is lost in the second stage, and the title starts a new game: at once, with the
    cursor taken round the title's modes first (`round`), and after a demo. Neither the last game's
    score and stage are paid nor the demo's."""
    loaded, entry = machine(game), GAMES[game]
    held, new = entry["held"], entry["new_game"]
    inputs = loaded.random_play(held["seed"], held.get("tap", 0.0))
    pce_ram.to_game_over(loaded, pce_ram.second_stage(loaded, held, inputs), inputs)
    assert loaded.ram["score"] > 10000 and loaded.ram["stage"] > entry["games"][0]["stage"]
    over = loaded.core.serialize()
    title = [*new["leave"], ["", 300]]
    for leave in (title, [*title, *new.get("round", [])]):
        assert not pce_ram.new_game(loaded, over, entry, leave, new["pick"])
    assert pce_ram.new_game(loaded, over, entry, [*title, ["", new["demo"]]], new["pick"])


@pytest.mark.parametrize("game", [g for g in GAMES if "ending" in GAMES[g].get("new_game", {})])
def test_a_new_game_after_the_ending_pays_nothing(machine, game: str):
    """The whole game's ending, without input, and a new game from the title after it: at once, and
    after a demo. Neither the last game's score and stage are paid nor the demo's."""
    loaded, entry = machine(game), GAMES[game]
    held, new = entry["held"], entry["new_game"]
    loaded.reset()
    inputs = loaded.random_play(held["seed"], held.get("tap", 0.0))
    for frame in pce_ram.play(loaded, inputs, [tuple(hold) for hold in held["hold"]]):
        if loaded.ram["cleared"]:
            break
        assert frame < held["cleared"]
    assert loaded.ram["score"] == held["score"]
    cleared = loaded.core.serialize()
    ending = new["ending"] if isinstance(new["ending"], list) else [["", new["ending"]]]
    for leave, demos in ((ending, False), ([*ending, ["", new["demo"]]], True)):
        assert bool(pce_ram.new_game(loaded, cleared, entry, leave, new["pick"])) == demos


@pytest.mark.parametrize("game", [g for g in GAMES if "reset" in GAMES[g].get("new_game", {})])
def test_a_new_game_after_a_soft_reset_pays_nothing(machine, game: str):
    """The game's own reset by its buttons (Run with Select), in the second stage and at GAME OVER,
    and a new game from the title after it: the last game's score and stage aren't paid."""
    loaded, entry = machine(game), GAMES[game]
    held, new = entry["held"], entry["new_game"]
    inputs = loaded.random_play(held["seed"], held.get("tap", 0.0))
    played = pce_ram.second_stage(loaded, held, inputs)
    in_play = loaded.core.serialize()
    assert loaded.ram["playing"] and loaded.ram["score"] > 10000
    pce_ram.to_game_over(loaded, played, inputs)
    for state in (in_play, loaded.core.serialize()):
        pce_ram.new_game(loaded, state, entry, new["reset"], new["pick"])


@pytest.mark.parametrize("game", [game for game in GAMES if "pause" in GAMES[game]])
def test_a_pause_pays_nothing(machine, game: str):
    """Only a person can press it. In the second stage: every variable of the reward stays as it is
    through a pause, and the end of it pays no more than play does."""
    loaded, entry = machine(game), GAMES[game]
    held, button = entry["held"], pce_ram.MENU[entry["pause"]]
    inputs = loaded.random_play(held["seed"], held.get("tap", 0.0))
    pce_ram.second_stage(loaded, held, inputs)
    was = loaded.ram
    assert was["playing"] and was["score"] > 10000
    loaded.run(button, 6)
    loaded.run(0, 30)
    paused, still = loaded.ram, loaded.picture
    for _ in range(200):
        loaded.run(0)
        assert loaded.ram == paused
    assert (loaded.picture == still).mean() > 0.95, "no pause"
    for name in ("score", "stage", "lives", "playing"):
        assert abs(paused[name] - was[name]) <= (2000 if name == "score" else 0), (was, paused)
    was = paused
    for buttons in (button, button, 0, 0, 0, 0):
        loaded.run(buttons)
        now = loaded.ram
        assert points_gained(was, now) <= 2000 and not stages_cleared(was, now), (was, now)
        assert not lost_a_life(was, now), (was, now)
        was = now
    loaded.run(0, 60)
    assert loaded.ram != paused or (loaded.picture != still).mean() > 0.05, "still paused"


@pytest.mark.parametrize("game", [game for game in GAMES if "timed" in GAMES[game]])
def test_the_timed_modes_are_not_play(machine, game: str):
    """The 2 and 5 minute games, which only a person can choose: until their time is up they pay no
    stage, point or lost ship, and never read as cleared. Nor does the way from there to a normal
    game, which starts at the first stage."""
    loaded, timed = machine(game), GAMES[game]["timed"]
    for menu, frames, after in timed["menus"]:
        loaded.power_on()
        was = loaded.ram
        presses = [[pce_ram.MENU[name]] * n for name, n in menu]
        inputs = itertools.islice(loaded.random_play(3, 0.1), frames)
        hold = [tuple(held) for held in GAMES[game]["held"]["hold"]]
        for buttons in itertools.chain(*presses):
            loaded.run(buttons)
            assert not loaded.ram["playing"]
        scored = 0
        for _ in pce_ram.play(loaded, inputs, hold):
            now = loaded.ram
            assert not now["playing"] and not now["cleared"], now
            paid = points_gained(was, now) + stages_cleared(was, now) + lost_a_life(was, now)
            assert not paid, (was, now)
            scored = max(scored, *(now[name] for name in now if name.startswith("score_")))
            was = now
        assert scored, "no game started"
        over = loaded.core.serialize()
        pce_ram.new_game(loaded, over, GAMES[game], after, [["start", 8], ["", 300]])


def power_on_recording(loaded, game: str, tmp_path: Path) -> tuple[Path, int, dict[str, int]]:
    """A recording as a person makes it: from power-on, with the d-pad pressed on the title, which
    is an input to the "playing" filter, then the reset script's presses and 600 frames of random
    play (or `recorded` of the table). Returns it, the `stage` the game starts with, and the last
    frame's variables."""
    loaded.reset()
    first = loaded.ram["stage"]
    recording = tmp_path / f"{game}.gthrec"
    loaded.power_on()
    loaded.core.start_recording(
        recording, loaded.config, game, None, "human", "player", "CC0-1.0", 60
    )
    (_, title), *script = loaded.config.reset_inputs
    play = itertools.islice(loaded.random_play(1), GAMES.get(game, {}).get("recorded", 600))
    for buttons in itertools.chain(
        [0] * (title - 40),
        [pce_ram.LEFT] * 20,
        [0] * 20,
        *([buttons] * frames for buttons, frames in script),
        play,
    ):
        loaded.core.step(1, buttons, 0.0)
    loaded.core.finish_recording()
    ram = loaded.ram
    loaded.core.close()
    return recording, first, ram


def pays_the_game(game: str, samples: list[dict[str, int]], first: int) -> None:
    """The reward's terms over `samples` are those of a game from its start: the points of its
    score (with `demo.opening`'s), and no stage beyond the `first`."""
    opening = GAMES.get(game, {"demo": {}})["demo"].get("opening", 0)
    pairs = list(itertools.pairwise(samples))
    assert sum(points_gained(*pair) for pair in pairs) == samples[-1]["score"] + opening
    assert not [now for was, now in pairs if stages_cleared(was, now) and now["stage"] > first]


def exported(rom, core, game: str, recording: Path, out: Path, keep: str) -> list[dict[str, int]]:
    """The RAM variables of each sample `recording` exports with the filter `keep`."""
    options = ShardOptions(
        obs_size=(16, 16),
        crop=None,
        orientation="game",
        frameskip=4,
        filter=keep,
        chunk_samples=64,
        interpolation="area",
        maxpool=False,
        grayscale=False,
        sprites=False,
        sprite_masks=False,
    )
    library = core(game)
    (result,) = export_shards(
        [recording],
        out,
        library.parent.parent,
        options,
        jobs=1,
        rom_dir=rom(game).parent,
        core_path=library,
    )
    assert result.error is None
    shard = Shard(result.shard)
    return [dict(zip(shard.meta["ram_names"], map(int, row), strict=True)) for row in shard.ram]


@pytest.mark.parametrize("game", [game for game in GAMES if GAMES[game].get("torn")])
def test_a_score_read_in_mid_addition_is_paid_once(machine, game: str):
    """A long game paid frame by frame, so that each frame that ends in the middle of an addition is
    a step: it dips at least twice, and the reward's points still add up to the score."""
    loaded, held = machine(game), GAMES[game]["held"]
    reward, hold = GameReward(loaded.config), [tuple(hold) for hold in held["hold"]]
    loaded.reset()
    steady, last, dips, total = SteadyScore(reward), loaded.ram, 0, 0
    steady.start(last)
    inputs = itertools.islice(loaded.random_play(11, held["tap"]), 80000)
    for _ in pce_ram.play(loaded, inputs, hold):
        ram = loaded.ram
        dips += ram["score"] < last["score"]
        total += reward.terms(*steady.step(ram))["score"]
        last = ram
    assert dips >= 2 and total == last["score"] > 0


# The tool itself, without a ROM.


def test_match_reads_scores_every_way_they_are_kept():
    dump = np.zeros((3, 32), np.uint8)
    dump[:, 4:7] = [[0x00, 0x00, 0x00], [0x00, 0x12, 0x00], [0x34, 0x12, 0x00]]  # BCD, low first
    dump[:, 10:13] = [[0, 0, 0], [0, 0x12, 0x00], [0, 0x12, 0x34]]  # BCD, high first
    dump[:, 20:24] = [[0, 0, 0, 0], [1, 2, 0, 0], [1, 2, 3, 4]]  # a digit a byte
    dump[:, 28:30] = [[0, 0], [0xB0, 0x04], [0xD2, 0x04]]  # low first
    found = pce_ram.match(dump, {0: 0, 1: 1200, 2: 1234})
    assert (4, "bcd 2 bytes low first", 1) in found
    assert (11, "bcd 2 bytes high first", 1) in found
    assert (20, "digits 4 bytes high first", 1) in found
    assert (28, "2 bytes low first", 1) in found
    assert (5, "bcd 1 bytes low first", 100) in pce_ram.match(dump, {0: 0, 1: 1200})


def test_changes_lists_what_a_byte_held():
    column = np.array([5, 5, 7, 7, 0], np.uint8)
    assert pce_ram.changes(column, 10) == [(0, 5), (2, 7), (4, 0)]
    assert pce_ram.changes(column, 1) == [(0, 5), (2, 7)]


START = {"score": 0, "lives": 2, "game_over": 0, "playing": 1, "stage": 0, "cleared": 0}


def test_the_rules_count_ships_extends_and_stages():
    game = pce_ram.Game(START)
    for frame, new in enumerate(
        [{"lives": 1}, {"score": 500, "lives": 2}, {"stage": 1}, {"lives": 1}, {"lives": 0}], 1
    ):
        game.step(frame, game.before | new)
    game.step(9, game.before | {"game_over": 1})
    assert game.losses == [[1, 1, 0], [4, 1, 0], [5, 0, 0], [9, 0, 1]]
    assert (game.extends, game.stages) == ([2], [3])


def test_a_mapped_variable_has_an_offset_in_the_first_region(monkeypatch, tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "game.toml").write_text("[ram.lives]\naddress = 0x1014\n")
    monkeypatch.setattr(pce_ram, "GAMES_DIR", tmp_path)
    regions = [(0x1000, 0x20), (0x500, 0x10)]
    monkeypatch.setattr(pce_ram, "table", lambda: {"a": {"map": regions}})
    assert pce_ram.raw_config("a")["ram"]["lives"] == {"address": 0x1014, "offset": 0x14}
    assert [pce_ram.address(regions, at) for at in (0x14, 0x20, 0x2F)] == [0x1014, 0x500, 0x50F]
    assert pce_ram.address([], 0x14) == 0x14


@pytest.mark.parametrize(
    "new",
    [
        {"lives": 0},
        {"lives": 4},
        {"score": -1},
        {"stage": -1},
        {"stage": 2},
        {"playing": 0},
        {"game_over": 2},
    ],
)
def test_the_rules_refuse_what_no_game_does(new: dict[str, int]):
    with pytest.raises(HarnessError, match="frame 1"):
        pce_ram.Game(START).step(1, START | new)


def credit(*lives: int, over: int) -> pce_ram.Game:
    """A credit from START with `lives` at these values, 100 frames apart, lost at `over`."""
    game = pce_ram.Game(START)
    for at, count in enumerate(lives, 1):
        game.step(at * 100, game.before | {"lives": count})
    game.step(over, game.before | {"game_over": 1})
    return game


def test_a_credit_loses_as_many_ships_as_it_had():
    credit(1, 0, over=300).over(300, 2)
    credit(1, 2, 1, 0, over=500).over(500, 2)
    with pytest.raises(HarnessError, match="frame 200"):
        credit(1, over=200).over(200, 2)


def test_a_ship_back_at_once_was_never_lost():
    game = pce_ram.Game(START)
    for frame, lives in ((50, 1), (51, 2), (100, 1), (200, 0)):
        game.step(frame, game.before | {"lives": lives})
    game.step(300, game.before | {"game_over": 1})
    with pytest.raises(HarnessError, match="frame 51"):
        game.over(300, 2)


@pytest.mark.parametrize("new", [{"lives": 1}, {"lives": 0}, {"game_over": 1}, {"score": -1}])
def test_the_clear_loses_no_ship(new: dict[str, int]):
    game = pce_ram.Game(START)
    game.clear(7, START | {"cleared": 1, "stage": 1, "playing": 0})
    with pytest.raises(HarnessError, match="frame 7"):
        game.clear(7, START | {"cleared": 1, "stage": 1} | new)


def protected_game(monkeypatch, counted: int, counts: list[int], lives: list[int]) -> None:
    """A game held at byte 3, with `lives` read from the byte `counted`: what the byte 3 and
    `lives` are on each frame."""
    ram = {"ram": {"lives": {"offset": counted}}}
    monkeypatch.setattr(pce_ram, "raw_config", lambda game: ram)
    machine = SimpleNamespace(game_id="a", work=np.array([0, 0, 0, counts[0]]))
    game = pce_ram.Game(START | {"lives": lives[0]})
    protected = pce_ram.Protected(machine, game, [(3, counts[0], 20)])
    for frame, (count, now) in enumerate(zip(counts[1:], lives[1:], strict=True), 1):
        machine.work[3] = count
        game.step(frame, game.before | {"lives": now})
        protected.step(frame)


def test_a_protected_game_loses_only_the_ships_it_counts(monkeypatch):
    monkeypatch.setattr(pce_ram, "OWED", 2)
    protected_game(monkeypatch, 7, [3] * 4, [3] * 4)
    protected_game(monkeypatch, 3, [3, 2, 3, 4, 3], [3, 2, 3, 4, 3])
    # A hit `lives` takes off two frames before the game does.
    protected_game(monkeypatch, 3, [3, 3, 3, 2, 3], [3, 2, 2, 2, 3])
    with pytest.raises(HarnessError, match="1 ships lost in a protected game, 0 by"):
        protected_game(monkeypatch, 7, [3] * 4, [3, 3, 2, 3])
    with pytest.raises(HarnessError, match="1 ships lost in a protected game, 0 by"):
        protected_game(monkeypatch, 3, [3] * 6, [3, 2, 3, 3, 3, 3])
    with pytest.raises(HarnessError, match="0 ships lost in a protected game, 1 by"):
        protected_game(monkeypatch, 3, [3, 2, 2, 2, 2], [3] * 5)


def test_two_ships_in_a_frame_take_the_points_for_two():
    game = pce_ram.Game(START, every=200)
    game.step(1, START | {"score": START["score"] + 200, "lives": START["lives"] + 2})
    assert game.extends == [1, 1]
    for points, won in ((199, 2), (200, 3), (0, 2)):
        with pytest.raises(HarnessError, match="frame 1"):
            pce_ram.Game(START, every=200).step(
                1, START | {"score": START["score"] + points, "lives": START["lives"] + won}
            )


def test_a_score_may_read_low_for_one_frame_only_where_the_entry_says_so():
    def after(*scores: int) -> pce_ram.Game:
        game = pce_ram.Game(START | {"score": 900}, torn=True)
        for frame, score in enumerate(scores, 1):
            game.step(frame, game.before | {"score": score})
        return game

    assert after(10, 1010, 1010).before["score"] == 1010
    assert after(10, 900).before["score"] == 900
    for scores in ((10, 20), (10, 10), (10, 890)):
        with pytest.raises(HarnessError, match="frame 2"):
            after(*scores)


def test_teal_icons_are_counted_by_slot():
    patch = np.full((4, 48, 3), 120, np.uint8)
    patch[1:3, 4:12] = (0, 160, 140)
    patch[1:3, 22:26] = (0, 160, 140)
    assert [pce_ram.filled(patch, 16, least) for least in (1, 8, 9, 17)] == [2, 2, 1, 0]
    patch[:, 32:] = (60, 255, 40)  # a green shot behind the last one
    assert pce_ram.filled(patch, 16, 8) == 2


def test_a_flickering_icon_is_read_from_two_frames():
    ground, icon = np.full((2, 2, 3), 90, np.uint8), np.full((2, 2, 3), 90, np.uint8)
    icon[0] = (0, 80, 250)
    for pair in ((ground, icon), (icon, ground), (icon, icon)):
        assert np.array_equal(pce_ram.flickering(*pair), icon)
    assert np.array_equal(pce_ram.flickering(ground, ground), ground)


def test_ships_are_lost_around_the_end_of_every_stage():
    frames = pce_ram.boundary_frames({"held": {"stages": [5000], "cleared": 9000}})
    assert frames == [[3500, 4600, 4900, 5020, 5100, 5300, 5700, 6500], [7500, 8600, 8900]]


def drawn(values: list[int], shown: list[int]) -> tuple[np.ndarray, np.ndarray]:
    """A picture of each number of `shown`: as many white columns on a moving background."""
    rng = np.random.default_rng(0)
    patches = rng.integers(0, 200, (len(values), 8, 8, 3), np.uint8)
    for patch, number in zip(patches, shown, strict=True):
        patch[:, :number] = 255
    return np.array(values), patches


def test_a_shape_is_what_the_frames_of_a_value_share():
    values, patches = drawn([1, 2, 3] * 40, [1, 2, 3] * 40)
    known = pce_ram.shapes(values, patches)
    assert {value: int(mask.sum()) for value, (mask, _) in known.items()} == {1: 8, 2: 16, 3: 24}
    assert (pce_ram.read_back(patches, known) == values).all()
    assert (pce_ram.read_back(drawn([0] * 9, [0] * 9)[1], known) == -1).all()


def test_a_digit_inside_another_is_read_as_itself():
    """An 8 has every pixel of a 3 and of a 6, and only two more than the 6."""
    sizes = {3: 44, 6: 48, 8: 50}
    white = np.full(64, 0xFFFFFF)
    known = {value: (np.arange(64) < size, white) for value, size in sizes.items()}
    patches = np.zeros((3, 64, 3), np.uint8)
    for patch, size in zip(patches, sizes.values(), strict=True):
        patch[:size] = 255
    assert pce_ram.read_back(patches.reshape(3, 8, 8, 3), known).tolist() == [3, 6, 8]


class Frames:
    """A machine whose RAM on each frame is the next of `rams`, the last one from then on."""

    def __init__(self, *rams: dict[str, int]):
        self.rams, self.ram = list(rams[1:]), rams[0]

    def run(self, _buttons: int, _frames: int = 1) -> None:
        self.ram = self.rams.pop(0) if self.rams else self.ram


def test_a_clear_is_one_the_game_pays_for():
    won = START | {"cleared": 1}
    paid = won | {"score": 1000}
    pce_ram.paid_out(Frames(won, won, paid), [1000, 2], won, 7)
    for rams, pays in (((won, won, won, paid), [1000, 2]), ((won, START, paid), [1000, 9])):
        with pytest.raises(HarnessError, match="frame 7: `cleared`, but"):
            pce_ram.paid_out(Frames(*rams), pays, won, 7)


def test_a_continue_script_clears_no_stage():
    """The title between the two has a `stage` of 0."""
    over = START | {"stage": 2, "playing": 0}
    rams = (over, over | {"stage": 0}, over | {"playing": 1})
    pce_ram.scripted(Frames(*rams), [(0, 2)])
    with pytest.raises(HarnessError, match="frame 2 of a script clears a stage"):
        pce_ram.scripted(Frames(*rams), [(0, 2)], pays=False)


@pytest.mark.parametrize(
    ("falls_at", "after", "right"),
    [(500, 120, True), (560, 120, True), (900, 120, False), (900, 420, True), (2000, 420, False)],
)
def test_the_picture_has_to_lose_a_ship_where_lives_does(falls_at: int, after: int, right: bool):
    """`lives` falls at 500 and 1000; the picture's first ship goes at `falls_at`."""
    ships = []
    for game in range(3):
        for frame in range(1, 1500, 5):
            lives = 3 - (frame >= 500) - (frame >= 1000)
            shown = 2 - (frame >= falls_at) - (frame >= 1000) if frame < 1000 else 0
            ships.append((game, frame, lives, drawn([0], [max(shown, 0)])[1][0]))
    if right:
        assert pce_ram.shown_losses(ships, after) == {"ships": 6}
    else:
        with pytest.raises(HarnessError, match="screen"):
            pce_ram.shown_losses(ships, after)


def test_a_ship_won_in_play_is_read_too():
    """`lives` falls at 500 and is back at 3 from 800 on; the picture follows, or stays."""
    for shows, right in ((3, True), (2, False)):
        ships = []
        for game in range(3):
            for frame in range(1, 1500, 5):
                lives = 2 if 500 <= frame < 800 else 3
                shown = shows if frame >= 800 and game == 0 else lives
                ships.append((game, frame, lives, drawn([0], [shown])[1][0]))
        if right:
            assert pce_ram.shown_losses(ships) == {"ships": 3}
        else:
            with pytest.raises(HarnessError, match="screen"):
                pce_ram.shown_losses(ships)


@pytest.mark.parametrize(("down", "across"), [(0, 0), (0, 5), (1, -3), (4, 0), (45, 8)])
def test_a_shift_is_read_off_two_pictures(down: int, across: int):
    """A ground of random colors moves; a HUD and a few sprites don't move with it."""
    rng = np.random.default_rng(0)
    ground = rng.integers(0, 255, (400, 300, 3), np.uint8)
    before = ground[60:380, 30:270].copy()
    after = ground[60 - down : 380 - down, 30 - across : 270 - across].copy()
    for picture in (before, after):
        picture[:20] = 0
        picture[150:200, 60:120] = 255
    assert pce_ram.shift(before, after) == down


def test_no_shift_is_read_where_none_or_two_fit():
    rng = np.random.default_rng(0)
    first, other = rng.integers(0, 255, (2, 320, 240, 3), np.uint8)
    assert pce_ram.shift(first, other) is None  # another scene
    assert pce_ram.shift(np.zeros_like(first), np.zeros_like(first)) is None  # a dark screen
    stripes = np.repeat(rng.integers(0, 255, (1, 240, 3), np.uint8), 320, axis=0)
    assert pce_ram.shift(stripes, stripes) is None
    halves = first.copy()
    halves[:, 120:] = np.roll(first, 6, axis=0)[:, 120:]  # half of it moves
    assert pce_ram.shift(first, halves) is None


def test_a_sign_is_what_all_fights_share():
    rng = np.random.default_rng(0)
    fights = list(rng.integers(0, 255, (5, 320, 240, 3), np.uint8))
    assert pce_ram.shared(fights) == 0
    for picture in fights:
        picture[:20] = 0  # the HUD
        picture[100:110, 50:150] = (255, 0, 0)
    assert pce_ram.shared(fights) == 1000
    fights[2] = rng.integers(0, 255, (320, 240, 3), np.uint8)  # one starts late
    assert pce_ram.shared(fights) == 0


def bars(*lit: int) -> list[tuple[int, int, int, np.ndarray]]:
    """Frames of one game with a bar of 8 columns, `lit` of them red, and a ship until the last."""
    rows = []
    for frame, columns in enumerate(lit, 1):
        patch = np.full((1, 8, 3), 16, np.uint8)
        patch[:, :columns] = (255, 0, 0)
        rows.append((0, frame, int(frame < len(lit)), patch))
    return rows


def test_an_energy_bar_empties_with_the_ship():
    assert pce_ram.lit_bars(bars(8, 3, 0), [8, 3, 0]) == {"ships": 1}
    assert pce_ram.lit_bars(bars(8, *[0] * pce_ram.EMPTY, 0), [8, *[0] * pce_ram.EMPTY, 0])
    for shown, energy in (
        ((8, 3, 0), [8, 4, 0]),  # another number
        ((8, 3, 2), [8, 3, 2]),  # no ship, energy left
        ((8, *[0] * (pce_ram.EMPTY + 1), 0), [8, *[0] * (pce_ram.EMPTY + 1), 0]),  # too long
    ):
        with pytest.raises(HarnessError):
            pce_ram.lit_bars(bars(*shown), energy)


def tallied(
    monkeypatch, ram: dict, steps: list[dict[str, int]], between: str = ""
) -> pce_ram.Tally:
    """A tally after `steps`, each what changes and how many frames it lasts (`for`)."""
    monkeypatch.setattr(pce_ram, "raw_config", lambda game: {"ram": ram})
    start = START | {"lives": 3} | dict.fromkeys(ram, 0) | {"lives": 3, "ships": 3}
    game = pce_ram.Game(start)
    tally, frame = pce_ram.Tally("a", game, between), 0
    for step in steps:
        for _ in range(step.get("for", 1)):
            frame += 1
            new = {name: value for name, value in step.items() if name != "for"}
            game.step(frame, game.before | new)
            tally.step(frame)
    return tally


SUMMED = {"lives": {"sum": [{"var": "ships"}]}, "ships": {"offset": 7}}


def test_a_lost_ship_is_one_the_game_takes_too(monkeypatch):
    """`lives` falls on the hit and the count 40 frames later; an extra ship may come between."""
    real = [{"lives": 2, "for": 40}, {"ships": 2, "for": 700}]
    assert tallied(monkeypatch, SUMMED, real).settled(740)
    early = [{"lives": 2}, {"lives": 3, "ships": 4, "for": 30}, {"ships": 3, "for": 700}]
    tally = tallied(monkeypatch, SUMMED, early)
    assert (tally.taken, tally.given) == (1, 1)
    assert not tallied(monkeypatch, SUMMED, [{"lives": 2, "for": 100}]).settled(100)


def test_a_tally_looks_at_nothing_from_before_it(monkeypatch):
    """A run after another one counts its frames from 1, so an old loss and extra ship may have the
    numbers of its frames. A `lives` that is the game's own count."""
    monkeypatch.setattr(pce_ram, "raw_config", lambda game: {"ram": {"lives": {"offset": 7}}})
    game = pce_ram.Game(START | {"lives": 3})
    for frame, lives in enumerate([2] * 9 + [3] * 9, 1):
        game.step(frame, game.before | {"lives": lives})
    assert len(game.losses) == 1 and game.extends == [10]
    tally = pce_ram.Tally("a", game)
    for frame in range(1, 30):
        game.step(frame, game.before)
        tally.step(frame)
    assert not tally.taken


def test_an_extra_ship_is_seen_in_every_kind_of_count(monkeypatch):
    below = {"lives": {"sum": []}, "reserve": {"offset": 7}}
    steps = [{"reserve": 255, "for": 9}, {"reserve": 0, "for": 9}]
    tally = tallied(monkeypatch, below, steps)
    assert (tally.taken, tally.given) == (1, 1)
    flags = {"lives": {"sum": []}, "first_down": {"offset": 7}}
    steps = [{"first_down": 1, "for": 9}, {"first_down": 0, "for": 9}]
    tally = tallied(monkeypatch, flags, steps)
    assert (tally.taken, tally.given) == (1, 1)


def test_a_hit_that_costs_no_ship_is_refused(monkeypatch):
    """As Dogyuun's robot takes them: `lives` comes back, and the count never falls."""
    absorbed = [{"lives": 2, "for": 6}, {"lives": 3, "for": 700}]
    with pytest.raises(HarnessError, match="0 by the game's count"):
        tallied(monkeypatch, SUMMED, absorbed)
    own = {"lives": {"offset": 7}}
    with pytest.raises(HarnessError, match="extra ships at"):
        tallied(monkeypatch, own, absorbed)
    flags = {"lives": {"sum": []}, "first_down": {"offset": 7}}
    with pytest.raises(HarnessError, match="0 by the game's count"):
        tallied(monkeypatch, flags, absorbed)
    assert tallied(monkeypatch, flags, [{"lives": 2}, {"first_down": 1, "for": 700}]).taken == 1


def test_the_ship_in_play_counted_into_the_reserve_covers_no_loss(monkeypatch):
    """As Robo Aleste does from one stage to the next: `reserve` up, and down again."""
    ram = {"lives": {"sum": []}, "reserve": {"offset": 7}, "change": {"offset": 9}}
    stage = [{"change": 1}, {"reserve": 1, "for": 300}, {"change": 0, "reserve": 0, "for": 9}]
    absorbed = [{"lives": 2, "for": 200}, {"lives": 3, "for": 700}]
    assert tallied(monkeypatch, ram, stage + absorbed).taken == 1  # the fall covers the loss
    with pytest.raises(HarnessError, match="0 by the game's count"):
        tallied(monkeypatch, ram, stage + absorbed, "change")
    real = [{"reserve": 4}, *stage[:1], {"reserve": 5, "for": 300}, {"change": 0, "reserve": 4}]
    real += [{"lives": 2, "for": 91}, {"reserve": 3, "for": 700}]
    assert tallied(monkeypatch, ram, real, "change").taken == 1


def test_ships_are_lost_from_the_frames_of_absorbed_hits_too():
    entry = {"held": {"stages": [5000, 20000], "cleared": 30000}}
    plain = pce_ram.boundary_frames(entry)
    more = pce_ram.boundary_frames(entry | {"absorbed": [900, 12000]})
    assert more == [[900, *plain[0]], [12000, *plain[1]], plain[2]]


def test_the_offsets_of_lives_are_those_it_sums():
    ram = {"lives": {"offset": 5, "size": 1}, "reserve": {"offset": 7}, "mode": {"offset": 9}}
    assert pce_ram.lives_offsets(ram) == {5}
    ram["lives"] = {"sum": [{"var": "reserve", "when": "mode == 1"}, {"when": "mode == 1"}]}
    assert pce_ram.lives_offsets(ram) == {7}


@pytest.mark.parametrize(("lives", "written"), [(3, 1), (2, 2)])  # in play; just hit
def test_the_last_ship_allows_for_one_the_game_has_still_to_take_off(monkeypatch, lives, written):
    monkeypatch.setattr(pce_ram, "raw_variables", lambda game: {"ships": {"offset": 7}})
    writes = []
    machine = SimpleNamespace(
        game_id="a", ram={"ships": 3, "lives": lives}, write=lambda *args: writes.append(args)
    )
    pce_ram.last_ship(machine, {"games": [{"losses": [[5, 2, 0], [9, 1, 0], [12, 0, 1]]}]})
    assert writes == [(7, written)]


def test_the_last_ship_needs_a_count_it_knows(monkeypatch):
    """A list of flags (Batrider's config, as it is) stays; anything else is refused."""
    entry = {"games": [{"losses": [[5, 2, 0], [9, 1, 0], [12, 0, 1]]}]}
    pce_ram.last_ship(SimpleNamespace(game_id="batrideru"), entry)
    ram = {
        "planes": {"offset": 7},
        "boss_down": {"offset": 8},
        "lives": {"sum": [{"var": "planes"}]},
    }
    monkeypatch.setattr(pce_ram, "raw_config", lambda game: {"ram": ram})
    with pytest.raises(HarnessError, match="no count of ships"):
        pce_ram.last_ship(SimpleNamespace(game_id="a"), entry)


def test_every_game_starts_from_the_first_reset_where_the_core_leaves_something():
    calls = []
    machine = pce_ram.Machine.__new__(pce_ram.Machine)
    machine.core = SimpleNamespace(
        reset=lambda: calls.append("reset"),
        run_inputs=calls.append,
        serialize=lambda: "state",
        unserialize=calls.append,
    )
    machine.config = SimpleNamespace(reset_inputs="script")
    machine.residue, machine.ready = True, None
    machine.reset()
    machine.reset()
    assert calls == ["reset", "script", "state"]
    machine.residue, machine.ready = False, None
    machine.reset()
    machine.reset()
    assert calls[3:] == ["reset", "script"] * 2


def test_the_hold_ends_as_the_entry_says(monkeypatch):
    """0 in its bytes, or `freed`; never in the count of ships."""
    writes = []
    machine = SimpleNamespace(game_id="a", write=lambda *put: writes.append(put))
    monkeypatch.setattr(pce_ram, "raw_config", lambda game: {"ram": {"lives": {"offset": 3}}})
    held = {"hold": [[3, 2, 20], [7, 0, 1]]}
    pce_ram.let_go(machine, held)
    pce_ram.let_go(machine, held | {"freed": 0x80})
    assert writes == [(7, 0), (7, 0x80)]


def test_a_score_is_written_as_the_68k_keeps_it():
    points = {"offset": 0x10, "size": 4, "encoding": "be", "swap16": True}
    written = pce_ram.encoded(points, 0x01020304)
    assert sorted(written) == [(0x10, 2), (0x11, 1), (0x12, 4), (0x13, 3)]
    assert pce_ram.encoded(points | {"scale": 10}, 0x0102030 * 10)[0] == (0x11, 0)
    written = pce_ram.encoded(points | {"encoding": "bcd"}, 299990)
    assert sorted(written) == [(0x10, 0x29), (0x11, 0), (0x12, 0x90), (0x13, 0x99)]
    with pytest.raises(HarnessError, match="can't write"):
        pce_ram.encoded(points | {"encoding": "bcd_le"}, 1)


def test_a_score_in_two_bcd_variables_is_written_to_both():
    low = {"offset": 0x90, "size": 2, "encoding": "bcd", "swap16": True, "scale": 10}
    high = {"offset": 0x92, "size": 1, "encoding": "bcd", "scale": 100000}
    assert sorted(pce_ram.encoded(low, 1234560)) == [(0x90, 0x56), (0x91, 0x34)]
    assert pce_ram.encoded(high, 1234560) == [(0x92, 0x12)]


def test_a_slow_game_is_tested_up_to_some_stage_ends():
    entry = {"held": {"stages": [9000, 20000, 30000], "cleared": 41000}}
    assert len(pce_ram.boundary_frames(entry)) == 4 and pce_ram.tested_until(entry) is None
    entry["tested"] = 2
    assert [frames[3] for frames in pce_ram.boundary_frames(entry)] == [9020, 20020]
    assert pce_ram.tested_until(entry) == 21500


def test_a_tinted_picture_is_told_by_a_mark_that_never_changes():
    """A mark of 20 pixels before a background that moves; the picture flashes red in every fourth
    frame. A mark without a steady pixel tells nothing."""
    rng = np.random.default_rng(1)
    marks = rng.integers(0, 256, (200, 6, 10, 3), dtype=np.uint8)
    nothing = marks.copy()
    marks[:, 1:3, :] = (240, 220, 40)
    marks[::4] = marks[::4] // 2 + np.array([120, 0, 0], np.uint8)
    assert pce_ram.in_own_colors(marks).tolist() == [frame % 4 > 0 for frame in range(200)]
    with pytest.raises(HarnessError, match="steady"):
        pce_ram.in_own_colors(nothing)


@pytest.mark.parametrize(
    ("fights", "right"),
    [
        ([[900, 1500], [2100, 2900]], True),
        ([[900, 1500]], False),
        ([[1, 900], [1500, 1600], [2100, 2900]], False),
        ([[900, 1500], [2100]], False),
    ],
)
def test_every_stage_cleared_had_one_fight_and_it_is_over(fights: list[list[int]], right: bool):
    """Two stages cleared: a fight missing, one too many, or one still on is wrong."""
    assert pce_ram.fought(fights, 2) is right


def test_random_play_presses_the_shot_it_is_given():
    first = list(itertools.islice(pce_ram.random_play(1, 0.5), 2000))
    swapped = list(itertools.islice(pce_ram.random_play(1, 0.5, (1, 0), 256, 1), 2000))
    assert all(buttons & 1 for buttons in first) and any(buttons & 256 for buttons in first)
    both = [(buttons & ~257) | (buttons & 1) << 8 | (buttons & 256) >> 8 for buttons in first]
    assert swapped == both


def test_pin_replaces_only_what_it_measures():
    text = """# top
[a-pce]
games = [
  { seed = 1 },
]
held = { seed = 1 }
near_continued = [[0, "refused"]]
demo = { frames = 5 }

[b-pce]
# why
unsearched = ["x"]
held = { seed = 2 }
demo = { frames = 6 }
"""
    new = ["games = [", "  { seed = 9 },", "]", "held = { seed = 3 }", "demo = { frames = 7 }"]
    changed = pce_ram.replaced(text, "a-pce", new)
    assert changed.partition("[b-pce]")[2] == text.partition("[b-pce]")[2]
    assert tomllib.loads(changed)["a-pce"] == tomllib.loads("\n".join(new))
    changed = pce_ram.replaced(text, "b-pce", new)
    assert changed.partition("[b-pce]")[0] == text.partition("[b-pce]")[0]
    assert "# why\n" in changed
    assert tomllib.loads(changed)["b-pce"] == {"unsearched": ["x"]} | tomllib.loads("\n".join(new))
    assert pce_ram.replaced(changed, "b-pce", new) == changed
