"""Strikers 1945: how far a stage has come, its bosses, the scroll and the bombs, read from the RAM
as games/s1945/README.md, "The stage's script and the bosses" says, on the pinned core and the
user's ROM: a whole game through both loops, then every boss of loop 1 fought four times, and ships
lost, a continue and a GAME OVER at each; and the attract demo. The other variables are
tests/test_psikyo.py's. Skips without the ROM or the core, as on CI (docs/testing.md)."""

import importlib.util
import itertools
from collections import Counter
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).parent.parent
spec = importlib.util.spec_from_file_location("pce_ram", ROOT / "scripts" / "pce_ram.py")
pce_ram = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pce_ram)

# README's table: each stage's script, in the order of the whole game below: its first address, the
# step at which its boss comes, and its last address.
SCRIPTS = [
    (0x3FA7C, 0x3FCFA, 0x3FD3E),
    (0x40B02, 0x40D48, 0x40D48),
    (0x40638, 0x408FC, 0x408FC),
    (0x3F5CC, 0x3F9D0, 0x3F9F8),
    (0x3F194, 0x3F3EC, 0x3F5CA),
    (0x403F6, 0x4057E, 0x405B2),
    (0x400D4, 0x402C2, 0x402EE),
    (0x3FDB8, 0x40038, 0x40044),
]
# The scripts only the sixth row's boss runs, as seen in 12 fights: it may come before its step.
SIXTH_BOSS = (0x302B6, 0x31A08)
OBJECTS, SIZE, SCRIPT = 0x18000, 0x100, 0x5C
LIVES, BOMBS, MODE, STATE = 0x1154, 0x1158, 0x2226, 0x2228
QUEUE, QUEUE_AT, BOSS_TUNES = 0x6934, 0x6974, (42, 43, 44)
STAGES = 16


def word(work: np.ndarray, offset: int) -> int:
    return int(work[offset]) | int(work[offset + 1]) << 8


def running(work: np.ndarray) -> np.ndarray:
    """The address of the script in each of the 128 object slots."""
    slots = work[OBJECTS : OBJECTS + 128 * SIZE].reshape(128, SIZE)[:, SCRIPT : SCRIPT + 4]
    high, low = slots[:, :2].copy().view("<u2")[:, 0], slots[:, 2:].copy().view("<u2")[:, 0]
    return high.astype(np.int64) << 16 | low


def scripts(work: np.ndarray) -> list[tuple[int, int]]:
    """(stage's row in SCRIPTS, address) of each object that runs a stage's script."""
    at = running(work)
    return [
        (row, int(address))
        for address in at[(at >= 0x3F194) & (at <= 0x40D48)]
        for row, (first, _, last) in enumerate(SCRIPTS)
        if first <= address <= last
    ]


def boss(work: np.ndarray) -> bool:
    """README's reading of "a boss is on screen": nothing remembered from other frames."""
    if work[MODE] != 1 or word(work, STATE) != 1 or word(work, 0x2222):
        return False
    at = running(work)
    if ((at >= SIXTH_BOSS[0]) & (at <= SIXTH_BOSS[1])).any():
        return True
    # Without a script: the fight outlives its object.
    return all(address >= SCRIPTS[row][1] for row, address in scripts(work))


class Tunes:
    """The boss tunes the game has queued since the last look."""

    def __init__(self, work: np.ndarray):
        self.at = work[QUEUE_AT]

    def new(self, work: np.ndarray) -> list[int]:
        found = []
        while self.at != work[QUEUE_AT]:
            found.append(word(work, QUEUE + 2 * int(self.at)))
            self.at = (self.at + 1) % 32
        return [tune for tune in found if tune in BOSS_TUNES]


@pytest.fixture
def machine(rom, core):
    loaded = pce_ram.Machine("s1945", rom("s1945"), core("s1945"))
    loaded.fire = (2, 2)
    yield loaded
    loaded.core.close()


def keep(machine) -> None:
    """Puts `lives` back to 3 when the last ship flies, so that the game goes on."""
    if machine.work[LIVES] == 1:
        machine.write(LIVES, 3)


def icon(machine) -> tuple[np.ndarray, np.ndarray]:
    """The HUD's bomb, 20 by 16 pixels: which stay the same while the ground moves, and their
    colours. Its outline pulses, so this is the bomb's body. The game starts with two."""
    machine.reset()
    pictures = []
    for _ in range(60):
        machine.run(0)
        pictures.append(machine.picture[298:318, 4:36])
    frames = np.array(pictures)
    first, second = frames[:, :, :16], frames[:, :, 16:]
    return ((first == first[0]) & (second == first[0])).all(axis=(0, 3)), first[0]


def moved(before: np.ndarray, after: np.ndarray, rows: int) -> float:
    """The share of the picture that is `rows` lower in `after`."""
    return float((before[40:260] == after[40 + rows : 260 + rows]).all(axis=2).mean())


def test_a_whole_game_s_stages_bosses_scroll_and_bombs(machine):
    """Random play with bombs through both loops to the ending, on every frame: one object runs the
    stage's script, which never goes back; each of the 16 bosses comes once, with its tune at most
    200 frames after, and the flag goes off for good as `boss_down` turns 1. Whenever the picture
    can be read, it shows `bombs` icons; and it moves by what one of the two scrolls says. During
    each boss's last 600 frames the script stands still and the background moves."""
    body, colours = icon(machine)
    assert 60 <= body.sum() <= 160
    machine.reset()
    hud = machine.picture[8:18, 4:20]
    bright = hud[:, :, 0] > 200
    tunes = Tunes(machine.work)
    on, off, downs, heard, seen = [], [], [], [], {}
    was = {"boss": False, "boss_down": 0, "address": (None, 0)}
    bombs, stock, moves = [], Counter(), Counter()
    trail, before = [], None
    for frame in pce_ram.play(machine, machine.random_play(1, tap=0.03), []):
        keep(machine)
        work, ram = machine.work, machine.ram
        if ram["cleared"]:
            break
        stage = scripts(work)
        assert len(stage) <= 1, (frame, stage)
        # None in the few frames between two stages. In this game no boss is hurt so fast that the
        # script's object goes too (the next test); `STATE` is 1 only while ships can be lost.
        assert stage or word(work, STATE) != 1, frame
        if stage:
            row, address = stage[0]
            assert was["address"][0] != row or address >= was["address"][1], (frame, stage)
            was["address"] = (row, address)
            if word(work, STATE) == 1:  # `stage` goes up a little before the script changes
                assert seen.setdefault(ram["stage"], row) == row, frame
        flag = boss(work)
        if flag != was["boss"]:
            (on if flag else off).append(frame)
        if ram["boss_down"] > was["boss_down"]:
            downs.append(frame)
        was |= {"boss": flag, "boss_down": ram["boss_down"]}
        heard += [frame] * len(tunes.new(work))
        trail = [*trail, (was["address"], (ram["scroll"], ram["scroll_back"]))][-600:]
        if off and off[-1] == frame:
            addresses, scrolls = zip(*trail, strict=True)
            assert len(set(addresses)) == 1 and len(set(scrolls)) > 50, frame

        bombs = [*bombs, ram["bombs"]][-4:]
        if frame % 25 == 0 and word(work, STATE) == 1:  # not under the fades between stages
            picture = machine.picture
            shown = np.abs(picture[8:18, 4:20].astype(int) - hud)[bright].max(axis=1) < 40
            if picture.mean() > 10 and shown.mean() > 0.9 and len(set(bombs)) == 1:
                slots = [picture[298:318, x : x + 16] for x in range(4, 68, 16)]
                shares = [(slot == colours).all(axis=2)[body].mean() for slot in slots]
                assert all(share > 0.9 for share in shares[: ram["bombs"]]), (frame, shares)
                assert all(share < 0.7 for share in shares[ram["bombs"] :]), (frame, shares)
                stock[ram["bombs"]] += 1
        if frame % 100 == 0:
            before = (machine.picture, ram)
        elif frame % 100 == 4 and before and ram["playing"] and before[1]["playing"]:
            by = [ram[name] - before[1][name] for name in ("scroll", "scroll_back")]
            if any(0 < rows < 40 for rows in by):
                shares = [moved(before[0], machine.picture, rows) for rows in range(40)]
                best = max(shares[rows] for rows in by if 0 <= rows < 40)
                moves["right" if best > 0.9 * max(shares) else "wrong"] += 1
    assert [seen[stage] for stage in range(8)] == list(range(8)), seen
    assert ram["stage"] == STAGES - 1 and sorted(list(seen.values())[8:]) == list(range(8)), seen
    assert len(on) == len(off) == len(heard) == STAGES, (on, off, heard)
    assert all(0 <= tune - start <= 200 for start, tune in zip(on, heard, strict=True)), (on, heard)
    # One more time, under the scene between the loops.
    assert [frame for frame in downs if frame in off] == off and len(downs) == STAGES + 1, downs
    assert sorted(stock) == [0, 1, 2, 3] and min(stock.values()) >= 10, stock
    print(dict(stock), dict(moves))
    assert moves["right"] > 0.9 * moves.total() and moves.total() > 1000, moves


def test_the_boss_flag_through_whole_fights_lost_ships_a_continue_and_a_game_over(machine):
    """Each of loop 1's stages from its start, four times with many bombs and once with few, bombs
    refilled: the flag comes on at most 200 frames before the boss's tune, not after it, and stays
    on until the boss falls. Fast kills are what it needs: the fourth row's boss then takes the
    stage's script away with it, and the sixth's comes before its step in the script. Then a game
    lost at each boss (`lose_at`), 600 frames after its tune, and at both of those moments."""
    machine.reset()
    starts: list[bytes] = []
    for _ in pce_ram.play(machine, machine.random_play(1, tap=0.03), []):
        keep(machine)
        if machine.ram["stage"] == 8:
            break
        playing = scripts(machine.work) and word(machine.work, STATE) == 1
        if playing and machine.ram["stage"] == len(starts):
            starts.append(machine.core.serialize())
    assert len(starts) == 8
    fights, without, early = [], [], []
    for number, start in enumerate(starts):
        for seed, tap in ((1, 0.03), (1, 0.2), (2, 0.2), (3, 0.2), (4, 0.2)):
            machine.core.unserialize(start)
            tunes, on, tune, gone = Tunes(machine.work), 0, 0, 0
            for frame in pce_ram.play(machine, machine.random_play(seed, tap=tap), []):
                for offset in (LIVES, BOMBS):
                    if machine.work[offset] < 3:
                        machine.write(offset, 3)
                work = machine.work
                if machine.ram["boss_down"]:
                    break
                where = (number, seed, tap, frame)
                assert frame < 20000, where
                flag, stage = boss(work), scripts(work)
                on = on or frame * flag
                assert flag == bool(on), where
                if tunes.new(work):
                    tune = frame
                    assert on and tune - on <= 200, where
                    late = bool(stage) and stage[0][1] < SCRIPTS[stage[0][0]][1]
                elif tune and late and frame == tune + 10:
                    early.append((number, machine.core.serialize()))
                elif tune and seed == 1 and tap < 0.1 and frame == tune + 600:
                    fights.append((number, machine.core.serialize()))
                gone += bool(tune) and not stage
                if gone == 100:
                    without.append((number, machine.core.serialize()))
                    gone += 1
            assert tune, (number, seed, tap)
    assert {number for number, _ in without} == {3} and {number for number, _ in early} == {5}
    assert len(fights) == 8
    for number, state in fights + without[:2] + early[:2]:
        lose_at(machine, number, state)


def lose_at(machine, number: int, state: bytes) -> None:
    """From a boss fight in `state`, in stage `number`: the flag stays on through a lost ship, goes
    off about 60 frames after the last one, stays off if no coin comes, and is on again with the
    next credit's ship, also when it's read from a savestate alone."""
    machine.core.unserialize(state)
    assert boss(machine.work), number
    machine.write(LIVES, 2)
    lives = [2]
    for buttons in itertools.islice(machine.random_play(3), 9000):
        machine.run(buttons)
        assert boss(machine.work), number
        if machine.ram["lives"] != lives[-1]:
            lives.append(machine.ram["lives"])
        if not lives[-1]:
            break
    assert lives == [2, 1, 0], number
    over = machine.core.serialize()
    machine.core.run_inputs(machine.config.continue_inputs)
    assert machine.ram["lives"] == 3 and machine.ram["stage"] == number
    assert boss(machine.work), number

    machine.core.unserialize(over)
    flags = []
    for _ in range(3000):
        machine.run(0)
        flags.append(boss(machine.work))
    assert 55 <= flags.index(False) <= 65 and not any(flags[65:]), number


def test_no_boss_outside_a_game(machine):
    """In the attract demo ships can be lost too, and no object runs a stage's script: only the
    mode keeps the flag off there, from power-on and through the reset script."""
    machine.power_on()
    demo = 0
    for _ in range(12000):
        machine.run(0)
        assert not boss(machine.work)
        demo += word(machine.work, STATE) == 1 and not scripts(machine.work)
    assert demo > 1000
    machine.power_on()
    for buttons, frames in machine.config.reset_inputs:
        for _ in range(frames):
            machine.run(buttons)
            assert not boss(machine.work)
