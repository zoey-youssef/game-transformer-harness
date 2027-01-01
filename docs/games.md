# Game configs

Each game the harness runs has `games/<game-id>/game.toml`, parsed and validated by
`gth_config::GameConfig` (`crates/gth-config/src/game.rs`). A config that parses is one the
harness can use: unknown fields, bad values and conditions on missing RAM variables are
errors that name the field. `games/testcore/game.toml` (gth-testcore as a game) uses every
table and RAM variable key (the other forms of `reset` and `content`, a savestate,
`in_parent` and a disc's `tracks`, are tested with configs the tests write), and `RetroEnv.from_game`
(architecture.md, "Observations and RAM") builds an environment from a config.

## Adding a game

1. **Pick the id**: the directory name under `games/`, lowercase with hyphens
   (`lightening-force`). Recordings, savestate paths (`<data_dir>/states/<id>/`) and the
   audit name the game by it, so don't rename it later. The name people see is `title`
   (below, "Fields"), which can change.
2. **Content and BIOS hashes** (below, "Content and BIOS files"): size, SHA-1 and CRC-32 in
   lowercase hex, from the user's own dump, never from a download (docs/roms.md, "Rules").
   On the Mac `~/roms/manifest.md` lists names, sizes and SHA-1s; `shasum -a 1 <file>` and
   Python's `zlib.crc32` give the rest. `gth audit` also prints them: a file named as in
   `content.file` at the top of the ROM directory is reported `bad-hash` with the size and
   hashes found, and for an archive `--json` lists the members that match no expected
   member, with their hashes. An arcade set's `members` are the exception: their names,
   sizes and CRC-32s come from the pinned FBNeo's driver table and their SHA-1s from MAME's
   driver where the CRC-32s agree (docs/roms.md, "Content tables"), and the audit against
   the user's zip is the check.
3. **Audit**: `uv run gth audit <data_dir> --game <id>` (docs/roms.md, "Auditing") must report
   the game `ok` on a machine that has its files: content found by SHA-1, parents beside it,
   BIOS files under `<data_dir>/system`, archive members by hash. Add the game to the content
   table in docs/roms.md, saying where its hashes came from.
4. **Core, frame, buttons and reset**: `core` is the core's name in `cores.lock`
   (docs/cores.md, "Adding a core") and the stem of its library's file name,
   `<core>_libretro.<so|dylib|dll>` (docs/roms.md, "Data directory"), so use the libretro
   build's real name (`mednafen_pce_fast`); `settle_frames` (below, "Settle frames") is 0
   unless the core keeps state outside its savestates; `orientation` and `crop` give the picture a policy sees;
   `[buttons]` maps the game's controls onto the four slots (docs/actions.md); `[reset]` gets
   from power-on to the first controllable frame with a script, or names a savestate.
5. **RAM variables and the episode end** (below). Each is validated in three stages:
   - parsing rejects a bad name, encoding or size, a `scale` that can overflow, an `equals`
     the variable can't take (outside its range, or not a multiple of `scale`), a `sum` that
     reads a name that isn't a plain variable, and a `terminate` condition naming a variable
     that doesn't exist;
   - making a `RetroEnv` checks every variable's bytes against the core's memory and memory
     map, so a memory the core doesn't expose, or bytes outside it or outside one map region,
     fail at once (`HarnessError` naming the variable); a wrong offset that is still in range
     doesn't;
   - neither can tell whether the bytes mean what the name says, so check the values
     against the game: step a `RetroEnv` from reset and compare `info["ram"]` with the screen
     at known points (the score after a kill, the lives after a death, the stage after a
     clear), from the end of the reset script on, where a BCD variable must already hold
     valid digits. Pin those checks in a ROM test (docs/testing.md, "ROM tests"), which
     skips on CI. Finding the addresses in the first place is RAM search (below).
6. **Life-loss detection** (required, like the `[reward]` table): `lives`, `playing` and
   `game_over`, plus `stage`, `cleared` and an `[episode] continue` script where the game has
   them (below, "RAM variables" and "Episode"). The players' rewinds, the reward's
   `life_loss` and the ROM sweep all count deaths by the drop-of-one rule (below,
   "RAM variables"), so check it on the real game, from the reset through GAME OVER:
   - every ship lost takes `lives` down by exactly one, or `game_over` from 0 to 1, and is
     counted once: where `lives` counts the ship in play (Zanac, the Psikyo games),
     `game_over` turns 1 on the step `lives` reaches 0; where it counts the spares
     (Gunhed), `game_over` alone counts the last ship;
   - `terminate` waits until the game can't go on: if points scored as the last ship explodes
     can still earn an extra one (Truxton), end the episode when the game gives up the scene, not at
     the hit. Otherwise the continue script runs, and presses Start, in a live game;
   - nothing else counts: `playing` is 1 whenever the ship can die (under a stage banner
     too: Zanac's ship dies under "AREA n") and 0 at power-on, on the first title and in the
     attract demo, so a demo's deaths and power-on RAM don't count; a continue refilling
     `lives`, a stage clear and the ending don't either (check `terminate` across a stage
     clear: "Example: Gunhed").

   A variable the game can't give (Zanac's `cleared`: no scripted run reaches its ending) is
   left out with the reason in the README; the rest are not optional. The exception is the
   Atari games on the ALE core (below, "Atari (ALE core)"): `lives`, `game_over` and the
   score come from ALE itself and the episode starts in play at ALE's reset (no power-on
   RAM, no attract demo), so they take exactly `score`, `lives` and `game_over`
   (`tests/test_ale.py` pins that) and neither the extra variables nor a `[reward]` table
   (step 8).
7. **Evidence**: commit each variable's search script in `games/<id>/searches/<variable>.toml`,
   and write `games/<id>/README.md`: where each part of the config came from (buttons, reset,
   each address and its source, what its values mean), scoring notes, and how to make any
   savestate a script needs (savestates are never committed: `*.state` is git-ignored).
8. **Reward**: a `[reward]` table (below, "Reward"): `GameReward` refuses a game without one.
   Atari games are exempt (step 6): their reward is the score, ALE's own.
9. **Test**: `tests/test_<id>.py`, ROM tests taking the `rom` and `core` fixtures, so they skip
   with a reason without the ROM or the pinned core (docs/testing.md, "ROM tests"):
   - a scripted session from the reset, recorded, that checks with `assert_ram` that the
     score rises, the lives fall and the episode ends where it should, then replays the
     recording to the end (a desync raises);
   - the life-loss rule on that session with the `[reward]` table: the steps where ships
     are lost, pinned (Zanac's `[(52, 2, 0), (215, 1, 0), (283, 0, 1)]`: step, `lives`,
     `game_over`), `life_loss` 1 on exactly those steps and the GAME OVER step counted once;
   - frame by frame from power-on with no input, through the attract demo: no loss counted
     while `playing` is 0, and `playing` turning 1 where the reset script starts the game
     (Gunhed's `test_the_attract_demo_is_not_play`);
   - a continue (its step, `lives` refilled, no extra loss) and a stage clear (`stage_clear`
     once, the episode going on), where the game has them;
   - one test per search script that it still narrows to the config's address.
10. **Sweep**: record the game's numbers in the ROM sweep (`--record --game <id>`,
   docs/testing.md, "ROM sweep"), which checks from then on the rewind rules on its RAM
   variables, its shown picture (`orientation`, `crop`), that its buttons answer at the
   reset's end, and that its recordings replay. Read the `answers` it records: the d-pad and
   each button should be there, or have a reason not to be. A warning it gives is a rule gap: fix
   the config, or pin the warning in `known_warnings` with the reason and raise it as a bug.
   Run the sweep again whenever a config changes its `[ram]`, `[reset]`, `[episode]`,
   `[buttons]`, `orientation` or `crop`.

A game can land in stages: until its RAM variables are found, a stub with only `[content]`
final (one button, a one-frame reset script, no `[ram]`, `terminate = "0"`) parses and lets
the audit check the content (`games/zanac` did until its config was finished). Say in the
file's header comment what is still a stub. A **play-only entry** is such a stub for a game
nobody plans to train on yet: it lets the app play and record the game, and the receiver take
the recordings.

### Before a game joins training

A training run plays a game some tens of millions of steps, so the emulation is made as cheap
as is worthwhile before the game's first experiment, not after, and never by changing what it
emulates: every speed-up is proven to give the same frames, sound, RAM and savestates.

1. **Measure** where a step's time goes, with the run's settings (docs/performance.md, "Cost
   split"):

   ```sh
   uv run gth bench data --game <game-id> --split --frameskip 4 --obs-size 160 112 \
       --maxpool --grayscale
   ```

   If the core's emulation isn't most of the step, stop here and say so in
   docs/performance.md.
2. **Profile the core** on play of that game: the share of each CPU, the sound chips and the
   drawing, and each CPU's hottest loops (docs/cores.md, "Wait loops", has the steps). A CPU
   that spends most of its instructions in a loop that only waits or copies is the usual find.
3. **Speed it up in our fork** of the core (docs/cores.md, "Forks"), one commit per change:
   - What helps every game (less work per instruction, a faster screen clear) goes in once,
     for all of them.
   - What depends on a game's own program goes in as a mechanism that is shared, with a small
     table per game: the mechanism is written and proven once, and a game that isn't in the
     table runs exactly as before. FBNeo's wait loops are the example.
   - A game gets its table when it is about to join training, not before: an entry is cheap
     to add but needs the game's recordings to prove. Look first at the games on the same
     board that already have one: a shared sound program may wait in the same loop, and then
     the entry is a copy with that program's address and checksum.
4. **Prove it** (docs/cores.md, "Wait loops", step 5, and the table under "Forks"): every
   recording of the game replays with each frame's picture, RAM, savestate and sound equal to
   the pinned build's; the core's checking mode finds no mismatch over them while the skips
   count up; savestates cross between the builds both ways; and the game's ROM test pins its
   count of skips. The other games on the core must come out identical too, and no slower.
   A game with no recordings yet (Strikers 1945 had none when its entries were made) is
   proven on random play from its reset instead, several seeds and some tens of thousands of
   frames each, with the same comparisons, the savestate crossings and planted faults. Its
   first recordings are then replayed both ways as soon as they exist.
5. **Bump the pin** (docs/cores.md, "Bumping a pin") and add the before and after to
   docs/performance.md.

It is done when the profile shows nothing left that is worth its risk: say in
docs/performance.md what remains and why it stays.

A game on a core that is already optimized still needs steps 1 and 2, since the tables are per
program: the general changes help it from the start, its own loops don't until it has
entries. Strikers 1945 runs on Gunbird's board and core, and its 68000 spent two thirds of
its instructions in a wait loop that Gunbird's entries didn't cover: with an entry of its own
in each table a step takes half the host's work (docs/cores.md, "Forks").

### PC Engine HuCards from a table

Play-only PC Engine games differ only in their file, their two buttons and their reset, so
`scripts/pce_configs.py` writes their configs from one table, `scripts/pce_games.toml` (its
header explains an entry):

1. `uv run python scripts/pce_configs.py entry <rom>` prints an entry with the name, size and
   hashes filled in; compare those with No-Intro's. The id ends in `-pce`, since many of these
   games share their name with an arcade set, and is short: it can't change later.
2. Fill in the buttons and the reset, found as for Gunhed (below), and add it to the table. The script
   refuses a reset that presses nothing and a missing button, unless the entry gives the
   reason (`stub`, `unused`), which goes into the config.
3. `uv run python scripts/pce_configs.py write --rom-dir <dir>` writes `games/<id>/game.toml`
   for every entry whose config differs from it, once it has found the ROM and checked its
   hashes.
4. The audit, the content table and the sweep, as for any game (steps 3 and 10 above).

`tests/test_pce_configs.py` compares the table with the configs, so CI, which has no ROMs,
notices when only one of the two changed. A written config says so in its first line, and the
script never overwrites one without that line. When a game gets RAM variables, delete the line
and the game's entry: from then on its config is edited by hand, as Gunhed's is.

### RAM variables of a PC Engine game

What is the same in every HuCard game is in `scripts/pce_ram.py` (its `--help` lists the commands)
and `tests/test_pce_ram.py`, which checks every game in `tests/pce_ram.toml`. The work RAM is the
8 KB `system_ram`, one frame takes a third of a millisecond, and a savestate holds the work RAM
once, so a byte can be written. The steps, for a play-only game whose reset already starts a
game:

1. **Look**: `pce_ram.py look GAME OUT` (random play; `OUT.png` and `OUT.npz`), then the same with
   `--demo` (power-on, no input). Read the score and the lives off the pictures.
2. **Score and lives**: `match OUT FRAME=VALUE ...`, over six or more pictures. A score is often BCD,
   in tens or hundreds, with either byte first, or a digit a byte; what no encoding reads whole
   needs a `sum` of its bytes (`games/super-star-soldier-pce`, `games/soldier-blade-pce`). `lives`
   may count the ship in play: match the HUD's number plus one too.
3. **Keep the ship alive**: a byte that counts down after a new ship appears is often its protection;
   try it first. Else `armour GAME --lives OFFSET --lost FRAME` tries every byte just before the
   first ship is lost and prints the ones that save it. Look at when the ship is hit: where
   `lives` falls much later (Tatsujin: 195 frames), give a byte the hit changes and its frame
   instead, with a `--lead` of 10, which is faster too (`flags` finds one). Then
   `look GAME OUT --hold OFFSET=VALUE:EVERY --frames 300000 --keep 8` plays to the ending. Check in
   the pictures that the ship still flies: a game that hangs loses no ships either.
4. **Stage and ending**: `steps OUT --keep 8 --rising` on that run lists the bytes that count up. The
   last clear should set one too (`cleared`). After the ending some games start over. Look at the
   pictures around each rise: `stage` counts the stages passed, and each rise is paid, so it may
   rise only when a lost ship no longer goes back before it. Note in the README whether the
   boss has to be beaten: Tatsujin's stages follow the scroll, which goes on without that. Its
   byte rises with the stage 2 boss still there, and goes back with a ship lost to it. The test
   loses ships from eight places around the end of every stage (`near` in the table), from 1500
   frames before to 1500 after, and fails if `stage` falls. It loses the last ship from the same
   places and runs the continue script (`near_continued`): the game has to be back in the same
   stage, also after the high scores of the late ones. Where another result is right, the entry's
   `odd` lists it, with the reason beside it.
5. **`playing` and `game_over`**: `flags --on STRETCH ... --off STRETCH ...` lists the bytes that never
   have a value in common in the two: play against the title and the demo, GAME OVER against
   play. `playing` has to be 1 through all of play and GAME OVER, and 0 at power-on, on the first
   title and in the demos, **those after a game too** (`look --stop FRAME`, or `timing --down N`):
   Soldier Blade's flag for the demo from power-on isn't set in the first one after a game. Watch
   `lives` through the reset and continue scripts too: Tatsujin sets it to 3 and takes one off as
   the first ship is launched, so `playing` has to turn 1 only then.
   `game_over` turns on as the last ship is lost, whatever the number of ships won before, and
   never in the whole game of step 3.
6. **Button I**: `button GAME OUT --hold ...` compares pictures with and without a press at 100
   moments of play. Give it the slot of what it does (docs/actions.md): `bomb` only for a bomb.
7. **Write** the config by hand from here on: delete the first line and the entry in
   `scripts/pce_games.toml`, add `[ram]` and `[episode]`, and to `tests/pce_ram.toml` the game's
   `held` (the settings of step 3) and `demo.frames`, with `demo.down` if the menu after GAME OVER
   waits for good (`timing --down`). `timing GAME` measures the reset, the
   continue in the first stage and, once the game is pinned (step 9), in every other, since the wait
   for the ship may differ, and what the variables do after the game. Take the time the presses
   count until from stage 2: in the first stage a new game looks like a continue. Try a continue with no
   credits left, where the game counts them.
8. **Compare with the screen**: `losses GAME OUT` makes a picture after each lost ship, with the
   variables beside it. Look at ten or more. It takes them where the variables change, so it can't
   show a ship lost on the screen that they miss: read the lives and the score off pictures at
   regular intervals of a few more games too (`look GAME OUT --seed N --every 100`), and compare
   them with `steps` and `match`.
9. **Pin**: `pin GAME` measures the rest of the game's entry in `tests/pce_ram.toml`, and
   `searches GAME` writes the search scripts. A script that leaves more than one offset means a
   copy: find which one the game reads by writing both, and name the other in the entry's `copies`
   if nothing ever tells them apart. A byte the runs never move (the top
   digit of the score) goes in the entry's `unsearched`. The test of a game should take at most about
   5 minutes: `tested = N` in a slow one's entry has it play the held game only up to the Nth stage
   end. `pin` still plays it whole, so after a core bump run it again: no change is the full check.
10. **README**, the row in docs/roms.md, the test and the ROM sweep ("Adding a game", steps 7 to
    10). The `[reward]` table can wait until the game joins training (below, "Reward").

Run them with the core `cores.lock` pins (`--data-dir`), as the tests do.

#### Arcade games

The same script, table and tests serve the arcade games on FBNeo (`games/batsugun`,
`games/batsugunsp`, `games/ddonpach`, `games/ket`, `games/ddp3`, `games/esprade`, `games/espgal`,
`games/sstriker`, `games/samesame`, `games/sonicwi2`, `games/1943kai`, `games/samuraia`,
`games/gunbird2`, `games/tengai`, `games/s1945ii`, `games/s1945iii`, `games/dragnblz`,
`games/donpachi`, `games/bgaregga`, `games/batrideru`, `games/bbakraidj`, `games/dogyuun`,
`games/vfive`). What differs:

- **Byte order**: a 68000's work RAM comes as host-endian 16-bit words. A 68k word is `le` at its
  even offset, a long is `be` or `bcd` with `swap16`, and a byte sits at its address with the last
  bit flipped. `match` tries `swap16` too. An SH-2's (Gunbird 2) comes as 32-bit words: a long is
  `le` at its address, a word `le` at its address with the bit of 2 flipped, a byte at its address
  with the last two flipped.
- **Firing**: many of these games fire once a press, so a held shot does nothing more. Compare
  the score of the shot held and tapped at several rates over 8,000 protected frames and several seeds
  (1,000 frames hid a factor of five in 1943 Kai), note them in the README, and give the entry
  `fire = [on, off]`, the frames random play presses and lets go; without it the shot is held.
- **The reset and the continue** begin with a coin. Many games then ask for a ship: the continue
  script picks one with the shot, and `timing` uses the presses of that script. A score that enters
  the ranking may bring a name entry before CONTINUE? (Same! Same! Same!, Sorcer Striker,
  Dogyuun, V-V), so the script has to end that too, and do no harm without one (in V-V, Start
  does). A game may refuse a continue in some scenes (Sorcer Striker's "Stage clear"): it then needs
  `credits=1`.
- **The RAM test at power-on** writes one value after another through all of the RAM, so a flag read
  from one byte may turn on for a few frames. The `demo` run finds that; a second condition cures
  it.
- **A credit's first launch** may take one off the reserve, as Tatsujin's does. Where a byte says
  that a ship is alive, `lives` as the reserve plus that byte needs no exception (Same! Same!
  Same!).
- **A lost ship** may come off the game's count only when the next one arrives, 91 frames after the
  hit in Gunbird 2. `lives` should fall on the hit, or `life_loss` comes late: keep the game's count
  as `ships`, and take one off it while the wait for the next ship runs (`respawn` there).
- **Stages** may be nothing but the scroll. The ranking often prints the stage a game ended in,
  which says what the game itself counts.
- **Position**: `ship GAME` prints the words that follow the d-pad; the ones an axis moves both ways
  and the other doesn't are the ship's, and pictures at the edges give the scale.
- **The picture against the RAM**: with `hud` in the entry (where the score's ones
  digit and the ships in reserve are drawn), `pin` and the test learn what each digit and each
  number of ships looks like, read them off the random games and compare them with `score` and
  `lives` (`screen` in the table), each digit once it has settled for 40 frames. A digit that
  differs fails the test, wherever the variable changes, and so does one left of the number. The
  other keys of `hud`, in the table's header, are for a HUD that comes late, moves, or draws ships
  that turn; `torn` is for a score that a frame may end in the middle of adding to. For a HUD that
  comes a fixed time after the ship, `hud.start` is enough. `hud.mark` is for one that goes at any
  other time, or a game that tints the whole picture (Dragon Blaze's bomb): it names a part of the
  HUD that never changes, and the frames in which that looks otherwise aren't read.
- **IGS PGM** (Ketsui, DoDonPachi III, Espgaluda): the programs share a layout. The ships in
  reserve, the stage (one word, then its double and its fourfold) and the mode are in one block. Five
  bytes after the mode one is 1 only in a real game, but on the ship select too, and for 2 or 3
  frames of a start after a demo it is 1 with all else still the demo's: `playing` takes three flags
  (`started`, `begun` and `demo` or `setup` in `games/ket`, `games/ddp3` and `games/espgal`). A
  boss's state has bit 7 on from its fall, and the ship's timer counts down from 240. The HUD comes
  a moment after the ship (`hud.start`), and Ketsui draws no score of 0 (`hud.blank`).
- **A team of ships** (Armed Police Batrider): the reserve may be a list of who is left, a flag each,
  in place of a count. Name the flags `first_down` and so on, with a `mask`. `pin` and the test
  can't leave one ship there, as they do elsewhere near the ends of stages: they play on until all
  are lost (marking a member as lost makes Batrider reset). Try what an extra ship does, too: here it
  revives a lost member, and is wasted on a whole team. Battle Bakraid's list has two empty places
  more, which extra ships fill.
- **What other people choose**: recordings take other planes, teams and courses than the reset
  script. A value that looks like "flying" may be that plane's speed (Battle Garegga), another team
  may be kept as a shorter list (Battle Bakraid), and another course may be longer. Put some in the
  entry's `choices`: presses from power-on (`boot`, then `menu`), a seed, and a `hold` for a whole
  game. `pin` measures them.
- **An extra ship as the last one goes down**: force it, with `extra` in `choices` (a score just
  below the next extra ship's, written at the last hit). If the game goes on, `game_over` and the
  last of `lives` have to wait for CONTINUE?.
- **Raizing's mode bytes** (Armed Police Batrider, Battle Bakraid): 12 bytes before the round is the
  kind of screen, 0 only in a game and its menus. Bytes that are 255 in a game and 0 in the demos
  aren't what they seem: try a continue, and a game started with a coin during a demo.
  Six bytes before the round, 255 means CONTINUE? or GAME OVER (Battle Garegga too); the byte after
  it is the course.
- **Refilling `lives`**: where no byte keeps the ship through every hit (DoDonPachi), `held.hold`
  may hold `lives` too. The run then loses ships, which its `lost` counts.
- **What keeps the ship alive** may be a flag that it can be hit, as in Dogyuun: then the hold is 0,
  and `held.freed` what ends it. A byte may seem to do it and not: watch that the ship moves, shoots
  and scores, and that bosses fall (V-V has one that stops a boss from dying).
- **Losses that never happened**: a protected game may not lose a ship at all, or, with `lives`
  refilled, only when the byte the game counts them in goes down too. A credit has to lose as many
  ships as it had, none of them back within 30 frames. On the frame `cleared` turns 1 `lives` may
  not fall: a condition that ends with the last stage makes it 0 there, which on the last ship
  reads as a loss.
- **Hits that cost no ship**: a flag in `lives` that says "hit" may also turn on where something else
  takes the hit (Dogyuun's robot), and each one is paid as a ship. A protected game can't show that.
  So where `lives` is a sum, each loss of an unprotected run has to be followed by the game's own
  count, within 600 frames. `absorbed` names frames where such a hit comes soon. Try the late stages
  from savestates: random play from the reset doesn't reach them.
- **After the episode** nothing is checked, but the players go on recording into the ending, and it
  may look like a lost ship there. Their rule knows an ending that puts `lives` to 0 without
  `game_over`, and a GAME OVER after the staff roll (docs/human-play.md, "Rewind"). If the ending
  counts the ships left down for a bonus, make `playing` 0 there, as `ddp3` does.
- **One plane with an energy bar** (1943 Kai): `lives` is 1 until it is lost, and `hud.bar` instead of
  `hud.ships` says where the bar is. The test counts its lit pixels on every frame against
  `energy`.
- **Neo Geo** (Aero Fighters 2): the BIOS keeps the player's mode at the 68k address 0x10fdb6 (0
  outside a game, 1 in play, 2 at CONTINUE?, 3 at GAME OVER), byte 0xfdb7 of `system_ram`. It should
  serve other Neo Geo games too. Its RAM test leaves bytes that are no digits in the score. A `bcd`
  variable fails to read then, and a person's recording, which starts at power-on, can't be exported:
  read the bytes as `le` and take off six for every ten in a `sum` (`games/sonicwi2`). A game may leave
  such a byte in play as well, for a moment (`games/tatsujin-pce`).
- **Outside a game**: rewards pay a rise of `stage` or `score` whatever `playing` says, and attract demos
  move both, as does the RAM test at power-on, which a person's recording has. Make them sums with
  the game's mode in `when`, and name them in `demo.still`. Keep them through all that belongs to a
  game, the scene of `cleared` and those between stages too: a score that falls to 0 there and comes
  back is paid twice.
- **A new game after GAME OVER** may still hold the last one's score and stage for some frames, with the
  flag of play set already. `new_game` in the table starts one, at once and after a demo. So may one
  after the ending, where GAME OVER never came: `new_game.ending`, how many frames after `cleared` the
  title waits, starts that one too, and `new_game.reset` one after the game's soft reset (Run with
  Select on the PC Engine), which a person can press in any stage (`games/super-star-soldier-pce`).
- **A pause** may change the byte that says a game is on (`games/final-soldier-pce`), and with it the
  score and the stage, which would then be paid again as it ends. `pause` in the table names the button.
- **Timed modes** a person can choose on the title have stages and lost ships of their own. Keep them out
  of `playing`, `stage` and `cleared`; `timed` in the table plays them, and goes on to a normal game. A
  byte that says the mode may follow the title's cursor, with the last game still in RAM.
- **An ending random play never reaches**: 1943 Kai's last round repeats until its ship is sunk, and random
  play sinks it only with the byte that marks a round flown again in `held.hold`. A held byte may hide a
  wrong `cleared`, so reach the ending without it too, with a plane that aims (`tests/test_1943kai.py`).
- **A clear that comes too early**: what looks like the last boss's fall may come in the fight as well, in
  some plays only (a flash, in Super Aleste). Play the last stage a dozen times with other seeds, to the
  ending. If the game pays the boss's points just after `cleared`, put them into `held.pays`: the whole
  game and the last ships lost near its end then fail if they don't come. If the held game has no such
  moment, or `tested` stops it before the end, add a test with a seed that does
  (`tests/test_super_aleste.py`).
- **The title between a GAME OVER and its continue** is in a person's recording. If `stage` is 0 there,
  the continue pays the cleared stages again. The test's continues from a later stage find that. Where
  the game keeps the stage in a byte, read it on the title too (`games/power-strike-sms`); else set
  `restaged` and say so in the README.
- **A byte that looks like a state may be the buttons held**, as a demo presses them too. Random play
  presses the shot and one other button, so its tests don't see it. Press every button and pause
  before trusting one; `rom_sweep` does press them all, so run it on every change of a config.
- **The last boss may fall after the last ship**: most games then show GAME OVER. `cleared` needs a ship
  left.
- **Rounds**: a game may start over after its last stage, and not from the first (Batsugun's Special
  Version: four rounds of five, four, three and two stages). A `stage` that falls fails the test's whole
  game. Find the byte that counts the rounds among those that only change there, and make `stage` a
  `sum` of the place in the round and what the rounds before it add.
- **Scroll and bosses**: a stage may scroll on, in a loop, in some of its boss fights and stand in
  others, so look at every stage's before calling a scroll progress. Name `boss` (1 in a fight) and
  `scroll` (0 in it). `pin` and the test then compare both with the pictures of the whole game
  (`scrolling` in the table) and lose a ship in every fight (`fight_lost`). In a game with `boss`
  alone they check one fight a stage, over before the stage is, at the pinned frames
  (`held.fights`), and `demo.still` has to name `boss`. That doesn't show that a boss is on the
  picture then: look at the start and the end of every fight by eye, and at every value in
  `held.off`, what the variables of `boss`'s condition held outside the fights. Where `boss` comes
  from the music, a first form with a tune of its own shows only there (Strikers 1945 III's last
  boss). A `tested` game's test plays the first stages' fights only; for the later ones a test
  without the ROM holds the config to `held.on` and `held.off`.
- **What the picture check can't see**: a `boss` that starts late, where the background goes on in
  the fight. `scrolling.sign` is there for that: the pixels all fights share 36 frames after their
  start, which are the WARNING's (`sign_at` in the table for a game whose sign comes later). It fails
  once `boss` is later than the sign lasts (tried: 60 frames in DoDonPachi, 200 in Batsugun, where 100
  still passes). For less than that, and in a game without such a sign, compare the start of every
  fight with the pictures by eye. A start that isn't in step with the sign can still be right for some
  fights and late for others: look for the byte that the sign itself sets (DonPachi, whose bosses'
  tune starts 289 to 705 frames after it).
- **Finding them**: the words that count at a steady rate in the first frames of a stage are the
  candidates for the scroll (Batsugun's script position, DoDonPachi's layers). Lose a ship outside a
  fight: one of Batsugun's two positions goes back to 0 there. For the flag, compare the bytes in
  the middle of every fight with those before it, over the whole game.
- **Which `scroll` a reward may pay for**: only one that is 0 in a fight, so far `games/batsugun`,
  `games/batsugunsp` and `games/ddonpach`. In `games/s1945` and `games/samuraia` it is the raw layer,
  which runs on at the bosses, and in `games/samesame` the raw position in the course, which has no
  `boss` beside it.
- `pin` can't tell whether `held.hold` protects the ship or stops its explosion. Look at the
  pictures of a hit: Same! Same! Same! has the second.

#### Mega Drive games

`games/musha` and `games/gley-lancer` (Genesis Plus GX) are in the same table. What differs:

- **Byte order**: the 64 KB `system_ram` holds host-endian 16-bit words, as an arcade 68000's does.
- **Buttons**: RetroPad B is the console's B, A is C and Y is A. The shot may be on A (M.U.S.H.A.):
  random play presses the button `[buttons]` calls `shot`, so set that first. A game that never fires
  looks as if it stopped at its first boss.
- **`playing`**: a byte that says which demo ran may keep its value in the next game. `pin` starts
  games from the demo and fails then. The low word of a 68k routine's address can name the scene (Gley
  Lancer).
- **HUD**: `hud.zeros` is the number of places of a score filled up with zeros. A screen that goes
  dark after a lost ship needs `hud.after`.
- **`demo.seed`**: a game whose score enters no ranking, where a name entry would wait for good before
  the menu `demo.down` leaves.
- **Stages**: to see whether `stage` waits for the boss, play protected runs that never fire, from the
  start of every stage, idle as well as with the d-pad alone: one stage in eleven may end by time or
  with a boss that leaves (Gley Lancer's 4 and 10). Look for the boss's bonus in the score, since a
  protected ship can ram a boss to death.
- **Continues**: look at the title after a GAME OVER in a later stage. M.U.S.H.A. has a CONTINUE there,
  but not after its first stage.

#### Master System games

`games/power-strike-sms` and `games/power-strike-ii-sms` (Genesis Plus GX) are in the same table. What
differs:

- **Memory**: `system_ram` is the 8 KB of $C000 to $DFFF, a byte at its address. A score may be BCD
  with its lowest digits first: read 2 bytes with `swap16` and add the third (Power Strike II).
- **50 Hz**: a European cartridge runs at 49.7 frames a second under the core's default region.
- **Buttons**: RetroPad B is button 1 and A is button 2.
- **HUD**: it is made of sprites. The console drops those beyond eight on a line, so digits go missing
  for a frame (`unread`, and `hud.steady` where it happens often).
- **`playing`**: a byte that is right from power-on may be stale after a game or a demo. Look at the
  intro, menu and demos that come after a game too, and at a continued game (Power Strike II's `scene`).
- **Continues** are on the title, in the menu, and may go back to an earlier round.

#### Super Nintendo games

`games/super-aleste` (Snes9x) is in the same table. What differs:

- **Memory**: `system_ram` is the 128 KB of $7E0000 to $7FFFFF, a byte at its address. Much of it, the
  direct page, game flags and object tables, is in the first 8 KB.
- **Power-on**: the core fills the memory with 0x55 (85), not 0, so a variable that means something by
  being small or 0 is also right before the game has written it.
- **Buttons**: each RetroPad button is the console's button of that name. Shooters fire with Y or A and
  drop the bomb with B, where random play on the other consoles expects the shot: it presses the button
  `[buttons]` calls `shot`.
- **Protecting the ship**: the invulnerability after a start may not cover everything. Super Aleste's
  scroll crushes the ship against the bottom edge all the same, so `held.hold` also puts its `y` back at
  mid-height.

#### Mega-CD games

`games/robo-aleste` is in the same table too. What differs from a Mega Drive game:

- **Memory**: a game may run on the Mega-CD's own 68000 and keep its variables in that CPU's 512 KB,
  which Genesis Plus GX maps at 0x80020000. Name them by `address`, and give the entry a `map`: that
  region first, then the others a search should look at. `system_ram` may hold copies for the HUD.
- **Pictures between stages** load over the objects in RAM, so no variable of a game may read those.
- **The code is in RAM** as well, so a hold may change the instruction that takes a hit
  (`held.freed` puts it back). That protects better than a ship's own timers, which can also keep a
  boss from taking harm.
- **The title** comes back after every GAME OVER, and runs demos. `stage` has to stay through both, or a
  CONTINUE in a late stage is paid for all the stages before it. The game keeps that stage in a byte
  of its own for CONTINUE: idle on the title until the demos have run, from several stages, and search
  for what still tells them apart. `title_demo` in the table tests it.

### Example: Gunhed

`games/gunhed` is the worked example; copy its layout for a new game.

- **Content** (steps 1-3): the id `gunhed`, the hashes from `~/roms/manifest.md`, no BIOS.
- **Buttons**: which RetroPad button reaches which console button is the core's mapping
  (`mednafen_pce_fast`: B is II, A is I), and which one fires is the game's, so try each with
  a scripted `RetroEnv` and look at the frames. Note controls the slots can't reach (Gunhed's
  speed change is on Select) in the README.
- **Reset**: find the earliest frames that accept Start by stepping the core from power-on
  with Start held over different windows and saving frames; then find where the d-pad and a
  button first change the picture (two runs from the same savestate, one pressing, one not).
  End the script there (`RetroEnv.reset` then runs `frameskip` more frames before the
  first action), so a policy's first action counts.
- **RAM**: confirm the published addresses and find the rest with one script each, against
  the HUD, from the reset where possible (`points.toml`, `lives.toml`, `bombs.toml`,
  `mode.toml`), else from savestates (`area.toml`). Each must end with the variable
  alone (the BCD and plain views of the same byte count as one); "RAM search" below has the
  tricks that get there.
- **Episode end**: check `terminate` across a stage clear, not only across deaths. Gunhed's
  byte 0x375 looked like a game-over flag in every run that only died, but it is a mode
  byte that is also 0x80 during each area clear, so `!= 0` would have ended every episode
  at the first boss; `game_over` (the same byte with `equals = 64`) names the GAME OVER
  value. `lives` counts the spare ships, so it doesn't drop for the last one: `game_over`
  counts that death for the players' rewinds and the reward. Play the game to its ending
  too (with a cheat's invincibility byte), for `cleared` and what the RAM does there:
  Gunhed's `stage` goes back to 1 at the ending, and its state byte gives both `playing`
  (the attract demo kept out) and `cleared`.
- **Test**: `tests/test_gunhed.py` shoots for 150 steps from the reset (the score reaches
  1300), then flies up into the enemies until GAME OVER, pinning the steps where ships are
  lost, and replays the recording; from a savestate before the Area 1 clear it plays into
  Area 2 and checks the episode goes on. Other tests check the `[reward]` table on one
  credit, a continue and its recording, and the RAM rules over a whole game to the ending.
  The pinned numbers hold on the pinned core.

### Example: Zanac (NES)

`games/zanac` is the worked example for an NES game on `fceumm`:

- **Header and core**: the Project Egg dump's iNES header (mapper 2, CHR-RAM) loads as it is,
  so there is no core option or override; a dump that misloads is fixed in `game.toml`
  (`core_options`), never in the ROM file.
- **Memory**: the work RAM is `system_ram`, 2 KB (CPU $0000-$07FF); sprites are drawn from
  a copy of the OAM at $0200, which a search can use to find what is on screen.
- **Buttons**: RetroPad B and A are the NES B and A.
- **Reset**: the title takes two Start presses (menu, then GAME START); end the script where
  the ship first answers the d-pad.
- **RAM**: the score is one digit per byte (`digits`), which no search view reads: find it
  by dumping the RAM at known scores. The HUD shows no weapon state, so those variables
  have no number to search against (games/zanac/README.md says what is missing).
- **Episode end**: `terminate = "lives == 0"`, where `lives` counts the ship in play; the
  area play flag (`area_playing`) also drops at every area clear and under every banner, so
  it isn't an end. `game_over` is the same byte with `equals = 0`, so it goes 1 on the step
  the last ship is lost and `life_loss` counts that ship once.
- **Continue**: from the title's GAME START / CONTINUE menu, which takes Start only about
  900 frames after GAME OVER; CONTINUE restarts the area with the score at 0.
- **`playing`** is the mode byte with `equals = 15`: 1 from the game's start through GAME
  OVER, banners included (the ship can die under the "AREA n" banner), and 0 at power-on,
  on the first title and in the attract demo, so a demo's deaths don't rewind. No byte is
  exactly 1 at those times.

### Example: Psikyo (FBNeo arcade)

`games/gunbird` and `games/s1945` run live episodes: the reset starts a one-player game and
`lives == 0 || cleared` ends it, at GAME OVER or the ending (each game's README, "Reset" and
"Episode"). Both are vertical, at `orientation = 270`
(each game's README, "Orientation"):

- **Reset**: from power-on, 600 idle frames (a coin counts from about frame 100), Select (the
  coin) for 8, Start for 8, then the shot for 8 to take the default character or plane on
  the select screen, then idle until the ship first answers the d-pad. The last wait is
  measured with a 1-frame press of right from a savestate at each candidate frame, read
  through `x`: the frame where the press first moves the ship ends the script, and a test
  checks that one frame earlier the press is lost. `gth-play --record-from-reset` runs the
  same script (docs/human-play.md).
- **Memory**: FBNeo's 68k work RAM comes as host-endian 16-bit words, so the score, a 68k
  long, is `be` with `swap16`, a 68k word (the ship's `x` and `y`) is `le` or `sle` at its
  even offset, and a 68k byte at X is at offset X^1.
- **Boot**: the RAM variables hold garbage for the first 11 frames from power-on (a ~3e9
  score that `score_delta` would pay); the reset ends long after.
- **Shot**: held, it fires once, so a scoring session taps it (one step on, one off at
  frameskip 3), which a search script can't do in a few steps: the score's search runs from
  Python in `tests/test_psikyo.py` (`_native.RamSearch.filter` after the steps it pins).
- **Lives** counts the ship in play (3 at the start, 0 with GAME OVER) but is 0 in attract
  mode too (s1945's demo sets it while it plays), which is why the reset must start a game
  before `lives == 0` can end an episode. It stays up through a stage clear (a test plays
  through one with the lives byte topped up through a savestate).
- **Position** (`x`, `y`, for evaluation readouts and upper-bound arms only, "RAM
  variables"): found by correlating every RAM word with the d-pad frame by frame, then by
  `searches/x.toml` and `y.toml` ("Scripts", the tips). The searches keep a few words, the
  ship object's and copies of it; the object's is the one that drops to -16 when the ship is
  hit, before `lives` falls.
- **Stage** counts stages cleared; to reach a boss without playing well, the dumps rewrote
  the lives byte through a savestate (find the work RAM's bytes in `core.serialize()`,
  patch, `unserialize`), so there is no committed stage script.
- **Mode**: both games keep a mode byte (Gunbird's 0x274, Strikers 1945's 0x2226) with the
  same values: 1 in play (deaths and the continue screen included), 2 under loop 1's
  stage-clear scenes, 64 at loop 1's end, 0 at the ending (and after a GAME OVER's
  countdown, and at power-on), 4 on the title, 8 in the attract demo. `playing` is mode 1
  and `cleared` mode 0; `game_over` is the `lives` byte at 0. Found by dumping the work RAM
  every other frame from power-on through the title and the demo and through a game, and
  keeping the bytes that hold one value over all of play and never outside it.
- **Continue**: both take a coin from 16 frames after GAME OVER and answer the d-pad about 75
  frames after Start, so they share one continue script; the score's ones digit counts the
  continues. Both need `credits=1` for now (env.py can't yet tell the ending from a GAME OVER).

### Atari (ALE core)

`games/atari-<rom>` (ALE's ROM name with hyphens: `atari-ms-pacman`; the prefix keeps an
arcade game of the same name, such as Phoenix, its own id) runs an Atari 2600 game on the
`ale` core (docs/cores.md, "Forks"), so its frames, rewards, lives and game over are ALE's
own. Every Atari config is the same apart from its ROM and minimal action set; the twelve so
far are the pilot set of the Atari presets (docs/evaluation.md):

- **Content**: the ROM file ale-py 0.12.1 bundles (docs/roms.md, "Atari ROMs"), with its
  size, SHA-1 and CRC-32, and `md5` from ALE's game table (the fork's
  `src/ale/games/supported/<Game>.hpp`), which the core checks before loading and `gth
  audit` prints beside the file's.
- **Buttons**: `b = "shot"`, the joystick's fire button; the d-pad is the joystick. ALE's 18
  actions are the direction and `shot` (docs/actions.md, "Atari").
- **Minimal action set**: `atari_minimal_actions`, ALE's `getMinimalActionSet` for the ROM
  in its default mode and difficulty, for the `atari_minimal` action set.
- **Reset**: `script = []`. The core's load runs ALE's `reset_game()` (its own start-up
  no-ops and starting actions, the mode and the difficulty), so the load state is ALE's
  first frame of an episode, and `RetroEnv.reset` goes back to it.
- **RAM**: `score`, `lives` and `game_over` come from the core's synthetic region at
  `0x10000`, not from the game's RAM: `score` (`sle`, offset 0) is the sum of ALE's rewards
  since the reset, so its per-step change is ALE's reward; `lives` (offset 8) is ALE's
  `lives()`; `game_over` (offset 12) is 1 once ALE's `game_over()`. They feed rewards and
  the episode end only, never a policy.
- **Episode end**: `terminate = "game_over != 0"`, so a lost life isn't terminal (the
  presets' `life_loss_terminal = false`). The core has no frame cap of its own: ALE v5's
  108,000-frame cap is the protocol's `max_episode_frames`.
- **Options**: `ale_mode` and `ale_difficulty` are `"default"`, the game's own, as in ALE
  v5's environments. ALE's sticky actions are the env's `sticky_prob` (docs/actions.md), and
  the core plays none of its own.
- **Tests**: `tests/test_ale.py` checks every config against this recipe and, with the ROMs
  and the pinned core, that episodes are deterministic, a sticky-action recording replays,
  the score is ALE's reward sum (Pong's points in its own RAM), a lost life isn't terminal,
  the 108,000-frame cap truncates and `ale_gray` is ALE's grayscale palette exactly;
  `scripts/ale_parity.py` compares each game frame by frame with ale-py (docs/cores.md, "ALE
  parity").

### Changing the schema

A new `game.toml` field goes in `GameConfig` (`crates/gth-config/src/game.rs`), the table
below, `games/testcore/game.toml` (`test_testcore_config_uses_every_field` checks that it uses
every table and RAM variable key; a variant it can't hold, such as `reset.state`, gets a test
that writes its own config, as in `tests/test_games.py`) and the `_native.GameConfig` getters
`RetroEnv` needs (docs/native.md). Recordings
store their `game.toml`, so a change old files no longer parse under is a recording format
change (docs/recording-format.md, "Versioning").

## Fields

| Field | Required | Meaning |
|---|---|---|
| `title` | no | The name the TV player and the phone app show, as the game's own title screen or box has it, without platform or region; an arcade game that runs as its Japanese version (docs/roms.md) keeps its export name. Omitted: they show the id. Every game in `games/` has one, no two the same on one core (`tests/test_games.py`). It isn't kept in recordings. |
| `core` | yes | The core's name in `cores.lock` (below). |
| `settle_frames` | yes | Frames the core runs after each savestate load before loading it again (below, "Settle frames"): 0 for most cores. |
| `orientation` | yes | Clockwise degrees to turn the frame: 0, or 90 / 270 for vertical (tate) games. Decide by rendering a frame with text (attract mode) at 90 and 270 and keeping the one that reads upright; FBNeo draws its vertical games on their side, the upright screen's left at the top, which is 270 for every vertical game here but `dspirit` (Namco System 1), which is 90. |
| `crop` | no | `[x, y, width, height]` of the core's frame to keep, before rotation, in core pixels. Omitted: the whole frame. |
| `[content]` | yes | The file the core loads, its `parents` and `in_parent`, or a disc's cue sheet and `tracks` (below). |
| `[[bios]]` | no | Files the core needs in the system directory, same form as `content`; `file` may be a relative path (`fbneo/pgm.zip`). |
| `[buttons]` | yes | RetroPad button -> action slot (docs/actions.md). |
| `[reset]` | yes | How an episode starts (below). |
| `[ram.<name>]` | no | Named RAM variables (below). |
| `[episode]` | yes | `terminate`: when an episode ends; `continue`: the inputs that spend another credit there (below). |
| `[reward]` | no | The weight of each reward term (below, "Reward"). Omitted: no config reward for the game yet (a finished game needs one: "Adding a game", step 8). |
| `sprite_hw` | no | The board whose sprite list labels shards (docs/recording-format.md, "Sprite labels"): one of the boards in that section's table, which links each board's doc (docs/sprite-boards/). A board the table marks as a stub parses but fails to bind ("decoder not written"), so set it only once its decoder lands. Omitted: the game has no sprite labels, and `--sprites yes` refuses it. |
| `atari_minimal_actions` | no | An Atari game's minimal action set: the ALE action numbers (0-17, docs/actions.md "Atari"), ascending, that ALE's `getMinimalActionSet` gives for the ROM. A protocol's `action_set = "atari_minimal"` needs it (docs/evaluation.md). Omitted: not an Atari game. |
| `[core_options]` | no | `key = "value"` core options (`SET_VARIABLES` keys). Others keep the core's defaults. |

A new top-level field also needs a decision in `gth receive`: whether a phone recording made
with another value can still be replayed (`GAME_CONFIG_COMPARED` or `GAME_CONFIG_IGNORED`,
docs/upload.md "Statuses"); `tests/receive/test_game_config.py` fails until it is in one.

### Settle frames

Some cores keep state they derive while running outside their savestates, so the first frame
after a load shows what the process ran before it, and a recording doesn't replay in a fresh
process (its first frame hash differs while RAM matches). FBNeo's Toaplan GP9001 drivers
(`bgaregga`, `batsugun`, `batsugunsp`, `batrideru`, `bbakraidj`, `dogyuun`, `sstriker`,
`truxton2`, `vfive`) draw each frame with the palette computed after the previous one, which is
outside the state, and nothing recomputes it on load (docs/performance.md, "FBNeo and
savestates"). `1941` (CPS-1) needs it too: the first frame differed in 7 of 16 states, for a
reason not looked into. With
`settle_frames = n`, every load (`Core::unserialize`, `Core::reset`, the replayer's and the
recorder's start, `RetroEnv.reset`) runs `n` frames with no button held, unseen, and loads
the state again, so the next frame depends only on the state. It isn't quite the frame the
original run showed: that one used the palette from the frame before the state, which the
state doesn't hold, so on a frame where the palette changes the two differ. The frames after
it are exact, which is why gth-play's rewind seek (docs/human-play.md) replays 1 +
`settle_frames` frames past a savestate. Recordings and replays settle alike, so recordings
replay with no desync (for the FBNeo games together with our FBNeo fork's commits,
docs/cores.md, "Forks", which add state whose loss the frames after a load don't recover
from).

Set it to the fewest frames that make the first frame after a load the same whatever ran
before (1 for the FBNeo games above), checked on the game's ROM as `tests/test_bgaregga.py`,
`tests/test_batsugun.py`, `tests/test_psikyo.py`, `tests/test_pgm.py` and
`tests/test_arcade.py` do; 0 loads states as they are, the right value for a core whose
savestates hold everything. A game's value is stored with its recordings (in their
`game.toml`), and a replay refuses a core loaded with another one. Psikyo games (`gunbird`,
`s1945`) hold everything in their states on the pinned build (docs/performance.md, "FBNeo and
savestates"), but keep `settle_frames = 1` too: FBNeo's libretro port dupes the first frame a
process runs, so an unsettled load in a fresh process shows a cleared frame first. The IGS PGM
games (`ket`, `ddp3`, `ddpdojblk`) likewise hold everything in their states on the pinned
build (the PGM driver rebuilds its palette from the loaded palette RAM) and keep 1 for the
same dupe (`tests/test_pgm.py`), as do the other FBNeo games (`tests/test_arcade.py`).
The PGM boards' v3021 calendar chip reads the host's clock in FBNeo's libretro build and is left as it
is; docs/performance.md has the risk and what a game that kept the time in RAM would need.

### Content and BIOS files

```toml
[content]
file = "gunhed.pce"       # the name the core expects
size = 393216             # bytes
sha1 = "..."              # 40 lowercase hex digits
crc32 = "..."             # 8 lowercase hex digits
md5 = "..."               # optional, 32 lowercase hex digits
```

A plain file is identified by size and hashes, whatever its name (docs/roms.md). `md5` is
for a core that identifies its content by MD5 (the ALE core looks ROMs up in ALE's game
table by it): the audit checks it and prints it beside the file's, but the lookup doesn't
need it. An archive
whose own hash depends on how it was packed (an arcade set's zip) gives `members` instead of
`size`/`sha1`/`crc32`, one inline table per file inside it, and is found by name; its
members are checked by the ROM audit (docs/roms.md, "Auditing"), not by the lookup here:

```toml
[content]
file = "ddpdojblk.zip"
members = [
  { name = "prg0.bin", size = 524288, sha1 = "...", crc32 = "..." },
]
parents = [               # the clone's parent set, which the core loads from beside it
  { file = "ddp3.zip", members = [ ... ] },
]
```

`parents` (content only) lists files the core needs next to the content, such as an arcade
clone's parent set; each has the same form as `content`, without `parents`. They are
checked in the directory where the content was found.

That is a split set, where the clone has a zip of its own. In a merged set the parent's zip
holds its clones and no clone zip exists; say so with `in_parent = true` (content only, an
archive with `parents`):

```toml
[content]
file = "ddpdojblk.zip"    # no such file: the clone is inside ddp3.zip
in_parent = true
members = [ ... ]
parents = [{ file = "ddp3.zip", members = [ ... ] }]
```

The harness then finds the first parent and gives the core `<its directory>/ddpdojblk.zip`, a
path that doesn't exist. A core that loads content from its path (`need_fullpath`) takes the
set's name from it and finds the ROMs in the parent's zip: FBNeo tries the clone's zip, then
the parent's. A core that reads content into memory can't, and `RetroEnv` raises
`ConfigError`. A non-merged set is a single zip holding everything, with no `parents`.

The content and its parents have plain file names. A BIOS `file` may be a relative path
under the system directory, for cores that look in a subdirectory: FBNeo reads its BIOS sets
from `system/fbneo/`, so DOJ's PGM BIOS is `file = "fbneo/pgm.zip"`. Paths use `/`, and no
component may be `.`, `..` or contain `\` or `:`, so a path can't leave the system
directory.

### Discs

A CD game (Sega CD and PC Engine CD: nothing here is specific to one system) is a
cue sheet and the track files it names, dumped as Redump does (one `.bin` per track, plus the
`.cue`). Its `[content]` names the cue sheet and lists the tracks in the sheet's order,
with no hashes for the sheet itself: dumping tools write different headers (`REM`,
`CATALOG`), so the tracks are what identify the disc.

```toml
[content]
file = "Robo Aleste (USA).cue"   # the cue sheet the core loads (need_fullpath)
tracks = [                       # one per FILE line, in order: name, size, SHA-1, CRC-32
  { file = "Robo Aleste (USA) (Track 01).bin", size = 14932848, sha1 = "...", crc32 = "..." },
  { file = "Robo Aleste (USA) (Track 02).bin", size = 54712224, sha1 = "...", crc32 = "..." },
]
```

- **Lookup** (`gth_config::find_file`, docs/roms.md): the expected name first, else any
  `.cue` under the ROM directory whose `FILE` lines name, in order, one file beside it per
  track with that track's size and SHA-1, whatever the names, so a renamed dump with its own
  sheet is found. Sizes are compared before anything is hashed, and SHA-1s of files of
  1 MiB or more are cached per process (path, size and modification time), since a disc's
  tracks run to hundreds of MB and are hashed by the lookup, the recorder and the replayer.
- **Rules**: the file ends in `.cue`; a disc has no `members`, `parents` or `in_parent`, and
  only the content can be one; track names are plain file names (the sheet's `FILE` lines
  too: a track must be beside its sheet), each listed once.
- **Layout**: the sheet's `TRACK`, `INDEX`, `PREGAP` and `POSTGAP` lines and its `FILE`
  types decide how a core reads the tracks (modes, pregaps), so the same tracks under
  another layout play with other timing. A recording stores the SHA-1 of the layout,
  normalised (`gth_config::cue_layout`: one line per entry, upper case, single spaces,
  numbers without leading zeros) and without the names, comments, `REM`, `CATALOG`,
  `FLAGS` or other lines in which dumping tools differ; a replay refuses a sheet with
  another layout. The game config doesn't pin a layout: the lookup and the audit check only
  the tracks.
- **Recordings** store each track's SHA-1 and the layout's (docs/recording-format.md,
  "meta.toml"); a replay refuses a disc whose sheet names other tracks or has another
  layout.
- **CHD** (one compressed file) isn't a disc kind yet: Genesis Plus GX loads `.chd` (its
  Makefile builds with `HAVE_CHD`) and plays Robo Aleste's exactly as its cue/bin
  (games/robo-aleste/README.md, "CHD"), but the harness has no identity for it: the tracks'
  hashes are of the uncompressed data. Use cue/bin.

The Sega CD BIOS (Genesis Plus GX) is three files in the system directory, one per region:
`bios_CD_U.bin` (USA), `bios_CD_E.bin` (Europe) and `bios_CD_J.bin` (Japan). Put all three
there (docs/roms.md, "Data directory"), as `gpgx-dump.sh` in ppu does; the core boots the
one for the region it detects on the disc (`genesis_plus_gx_region_detect`, auto by
default). A game's `[[bios]]` lists only its own region's, the one it can't boot without,
and the game pins that region with the core option, so the BIOS it boots doesn't depend on
detection (`games/robo-aleste`).

The PC Engine CD's BIOS (PCE Fast) is the System Card, a HuCard image: `syscard3.pce`, the Super
System Card 3.0, which runs CD-ROM² and Super CD-ROM² games. The core picks the file by its option
`pce_fast_cdbios`, which the game pins too. The card waits for Run before it boots the disc, so
the reset script presses it (`games/winds-of-thunder`).

### Buttons

Keys are RetroPad buttons by their `RETRO_DEVICE_ID_JOYPAD_*` names in lowercase (`b`, `y`,
`a`, `x`, `l`, `r`, `l2`, `r2`, `l3`, `r3`); values are slots: `shot`, `bomb`, `aux1`, `aux2`.
The d-pad isn't listed (the action's direction drives it), and `select` and `start` are
rejected: coin and start are pressed only by reset scripts, never by a policy. Two buttons
may share a slot, which then presses both.

### Reset

The core first goes back to its state right after loading (docs/libretro.md, "Host"), then
one of the two below. (An env made with `later_episodes = "chain"` starts its later episodes
with the core's own soft reset instead, where the last episode ended, then the script; it
refuses a savestate reset: docs/evaluation.md, `start.later_episodes`.)

```toml
[reset]
script = [
  { press = ["select"], frames = 4 },    # coin
  { press = [], frames = 30 },
  { press = ["start"], frames = 4 },
  { press = [], frames = 240 },          # wait for the stage
]
```

```toml
[reset]
state = { file = "stage1.state", sha1 = "..." }   # in <data_dir>/states/<game-id>/
```

A script holds each step's buttons (any RetroPad button) for its frames. An empty script
(`script = []`) starts each episode at the load state itself, for a core whose load already
starts the game: the ALE core's load runs ALE's own game reset ("Atari (ALE core)"). A savestate is made
from the user's ROM, so it lives in the git-ignored data directory, never in `games/`; its
SHA-1 is in `game.toml`, and `RetroEnv` refuses a file that doesn't match (`ConfigError`).
A savestate only fits the core build that made it, so record it again, with its new hash,
when the core in `cores.lock` changes. Either way the environment then runs `frameskip`
no-op frames for the first observation.

`RetroEnv` plays a script in full only on its first reset from the load state. It saves the
core's state there `settle_frames + 1` frames before the script's end (after the script's
*head*), and every later reset from the load state (`later_episodes = "reload"`, and seeded
resets under `"chain"`) loads that state and runs only the script's *tail*, those last
frames, live: an 889-frame script (`gunbird`) then costs 2 frames and a load, 38 times as
many resets per second on the Mac (370 to 9.7 ms per reset, no-op starts included). The tail
is there because the frame right after a load is the only one that may differ from the run
that saved the state ("Settle frames"): after it the last frame drawn, the frame before it
(for `maxpool`), the buttons last held and the core's state outside its savestates are the
ones the whole script leaves, so episodes are the same as without the cache, and
`info["episode_frame"]` still counts the whole script. A core that doesn't
return to its load state (`resets_to_load_state`) or can't save or load the state, and a
script no longer than its tail, run the whole script every time. `tests/test_env.py` (test
core) and `tests/test_psikyo.py` (Gunbird's ROM) check the cached episodes against full
scripts, and the test core's lag option checks that the tail is long enough to make the
frame after the load an exact one.

### RAM variables

```toml
[ram.score]
memory = "system_ram"     # system_ram | save_ram | video_ram | rtc
offset = 0x10
size = 4                  # bytes, 1-8
encoding = "bcd"          # bcd | le | be | sle | digits
swap16 = false            # optional, default false
scale = 10                # optional, default 1
equals = 15               # optional: read as a flag, 1 when the value is 15, else 0

[ram.lives]
address = 0xF80012        # an address in the core's memory map, instead of memory + offset
size = 1
encoding = "le"
mask = 0x0F               # optional, le and be only: keep only these bits

[ram.ships]               # a sum of other variables, instead of bytes ("Sums" below)
sum = [{ var = "lives" }, { when = "score > 0" }]
```

- `bcd` is packed BCD, two digits per byte, most significant byte first. `le` and `be` are
  unsigned. `sle` is signed (two's complement) little-endian, the sign being the top bit of
  the `size` bytes: the ALE core's score, an i32 that goes negative in Pong, Skiing or Boxing
  (docs/cores.md, "Forks"). RAM search has no signed view; its `le` views find a signed
  variable's non-negative values. `digits` is one decimal digit (0 to 9) per byte, most significant first: a score
  a game keeps as the digits it draws (Zanac's, six bytes). Like `bcd`, a byte above 9 makes
  a read fail. RAM search has no view for it (below), so its bytes are found by looking at
  the RAM: dump the work RAM at known scores and look for the digits.
- `swap16` swaps the two bytes of each 16-bit word before decoding: FBNeo keeps 68k RAM as
  host-endian 16-bit words, so a value's bytes come out swapped in pairs.
- The value is multiplied by `scale` (a score stored in tens has `scale = 10`). A variable
  whose largest value times `scale` doesn't fit an `i64` (8 `le` bytes, say) is rejected
  when the config is parsed; for `sle` that is its most negative value (8 `sle` bytes fit
  with `scale = 1` only).
- `mask` keeps only the bits it has (`le` and `be` only), before `scale` and `equals`: one
  flag of a byte that holds several. Without `equals` the variable reads the bits where they
  are, so test it against 0: `mask = 0x10` reads 16 or 0.
- `equals` makes the variable a flag: it reads 1 when its value (after `scale`) equals
  `equals`, and 0 otherwise, wherever variables are read (`info["ram"]`, episode
  conditions, the players' rewinds). Use it for a flag the game keeps as one value of a mode
  byte, when no byte is exactly 1 at those times. A byte that doesn't decode (bad BCD)
  still fails the read.
- Names are identifiers. Use `score`, `lives`, `bombs`, `stage` and `credits` for those
  meanings, so rewards and tools work across games; add others as needed. `gth-play` and the
  phone app rewind when `lives` goes down by one, or `game_over` goes from 0 to 1, but not
  in an ending (docs/human-play.md, "Rewind"), so `lives` must fall by one on every lost life that
  doesn't end the game. A game with both whose `lives` counts the ship in play (not only the
  spares) must set `game_over` to 1 on the step `lives` reaches 0, or the reward's
  `life_loss` counts the last life twice ("Reward" below). `playing`, a flag that is 1
  whenever the ship can die (under a stage banner too) and 0 outside a game (power-on, the
  first title, the attract demo), limits that to play; every game added now has it ("Adding
  a game", step 6), and a game without it counts every drop of one, a demo's deaths
  included.
  `cleared` is a flag that is 1 once the game is cleared (its last boss beaten, at the
  ending), for the 1CC rate; a stage's clear is `stage` going up.

#### Sums

When no single place in memory holds a value, `sum` computes it from other variables. It is a
list of terms that are added up, and the entry's only key:

```toml
[ram.lives]               # spare ships, plus the one in play until it is hit
sum = [{ var = "spares" }, { when = "launch != 0 && exploding == 0" }]

[ram.stage]               # 5 stages a round
sum = [
  { var = "round", times = 5 },
  { var = "round_stage", when = "section != 0 && round < 5" },
]
```

| Key | Default | Meaning |
|---|---|---|
| `var` | 1 | The variable the term adds. Without it the term counts 1. |
| `times` | 1 | Multiplies the term. It may be negative, so `[{ times = 7 }, { var = "left", times = -1 }]` is 7 - `left`. 0 is rejected. |
| `when` | always | A condition in `terminate`'s language ("Episode" below). While it doesn't hold, the term counts 0. |

- A sum reads only plain variables (those with bytes), never another sum, so the order of the
  table doesn't matter. A name that isn't in `[ram]`, or is a sum, is rejected when the config
  is parsed, and so is a sum whose largest possible value doesn't fit an `i64`.
- A flag is a sum of one term: `sum = [{ when = "launch != 0 && flags < 16" }]`.
- A sum reads like any other variable everywhere: `info["ram"]`, `terminate`, the reward, the
  players' rewinds, recordings' checks and shards. If a variable it reads doesn't decode,
  reading the sum fails with an error that names that variable.
- The variables a sum reads are in the table too, so they appear in `info["ram"]` beside it.
- Use one only where a plain variable can't say it: first look for a byte that holds the value.
  `games/truxton-md` is the worked example: its README.md says why its counter of spare ships
  can't be `lives`.

RAM variables are for rewards, episode ends and logging, never for the policy: game RAM is
never part of an observation (architecture.md, "Observations and RAM"). `RetroEnv` passes
them, by name, to its reward function and in `info["ram"]`. A player's position (`x`, `y`,
as the Psikyo games have) is for evaluation readouts and upper-bound arms of experiments
only: no policy or input-model observation may ever include it, or any other RAM. Say so in
the config's comment beside such a variable.

When `RetroEnv` is made, it checks every variable against the core's memory: the memory
exists, the bytes are inside it, an address lies in one memory map region. A config that
fails is rejected then (`HarnessError` naming the variable), not mid-episode. After that a
read can fail only on a `bcd` variable holding a byte that isn't valid BCD (or, for `digits`,
a byte above 9), and then `step()` or `reset()` raises `HarnessError` naming the variable and
the byte. That ends a training run, so pick BCD variables (and reset script end points)
where the game always keeps them valid: some games write garbage to the score during boot or attract screens.

A game under discovery ("RAM search", below) can use a stub config: no `[ram]`, `terminate = "0"`
and a reward function that doesn't read RAM.

### Episode

```toml
[episode]
terminate = "lives == 0 && game_over != 0"
```

A boolean expression over RAM variables, checked after every step: integers, variable
names, `== != < <= > >=`, `&& || !`, unary `-` and parentheses; a value is true when it
isn't 0. `||` binds loosest, then `&&`, then the comparisons, as in C, but a comparison
can't take another as an operand (`a < b == c` is an error: parenthesize). Every name must
be a `[ram]` variable. A condition has at most 256 tokens and nests unary operators and
parentheses at most 32 deep.

`terminate` marks where a credit's play ends: the continue screen, or GAME OVER for a game
that has none. The optional `continue` is a script in the reset script's form (`press`,
`frames`, at least 1 frame a step) that spends one more credit from there: coin, start, and
the frames until play resumes.

```toml
[episode]
terminate = "lives == 0"
continue = [
  { press = [], frames = 60 },          # until the continue screen takes a coin
  { press = ["select"], frames = 8 },   # coin
  { press = [], frames = 30 },
  { press = ["start"], frames = 8 },    # continue
  { press = [], frames = 90 },          # until the ship answers the d-pad
]
```

Check where the screen starts taking a coin: Gunbird's ignores one in the first frames after
`lives` reaches 0 and takes it a second later (the script above, which `tests/test_psikyo.py`
replays through a continue). When `terminate` holds after the script, the config is wrong
(the script didn't reach play).
Omitted: the game can only run on one credit. Coin and start stay out of the action space:
only reset and continue scripts press them (docs/actions.md).

### Credits

`RetroEnv(credits=...)` (required, like the other protocol knobs) decides what happens where
`terminate` holds:

| `credits` | At `terminate` |
|---|---|
| `1` | The episode ends (`terminated`): one credit, the game over. Evaluations run this. |
| `n > 1` | While the episode is on credit `< n`, the env runs `continue` after the step's own frames and the episode goes on, on the next credit; on credit `n` it ends. |
| `None` | Every `terminate` is continued: no limit. |

A credit above 1 needs the game's `continue` script (`ConfigError` otherwise). The step that
continues returns the script's last frame, its frames count in `info["episode_frame"]` and
the episode cap, and its reward covers the step's own frames only: the life lost, not the
refill. Under the episode cap (`max_episode_frames`) a credit is spent only when the whole
script ends before the cap with play left after it; otherwise the episode ends there, on its
credit, as `truncated`, not `terminated`. With credits left the game over isn't terminal (a
continue follows it everywhere else), so a learner that bootstraps on truncation values that
state by the continue, not as 0. The cap never cuts a continue, and a truncated episode
spends no credit. `info["credit"]` (and
`env.credit`) is the credit the observation was taken on, 1 for the first. Recordings mark
each continue (docs/recording-format.md, "Credits") and training shards keep each sample's
credit (docs/recording-format.md, "Per sample").

Saved-state starts (episodes from states along a run, a curriculum's backward start as in
Salimans & Chen 2018) pass the state and the credit it was saved on:
`env.reset(options={"state": env.save_state(), "credit": env.credit})`. The credit is
required with a state unless `credits=1` (whose only credit is 1): the credits left depend on
it. A credit with no state is refused, as is one past `credits`.

Policies are compared on one credit, in this order: the rate of runs that clear the game on
one credit (the 1CC rate), then the stage reached, then the score. The reward below is for
training only. `gth evaluate` (docs/evaluation.md) runs with `credits=1` and records the
score; it doesn't record the stage or a clear yet.

### Reward

```toml
[reward]
stage_clear = 1.0     # per stage cleared: `stage` going up
life_loss = -1.0      # per life lost: the life-loss rule (above, "RAM variables")
score = 0.0001        # per point of `score` gained
```

The reward of a step is `stage_clear * stages + life_loss * losses + score * points`, where
each term is a non-negative count over the step and each weight is signed: a penalty is a
negative weight. Every weight is required once the table is there, so no term gets a hidden
default; a weight of 0 turns its term off. A term with a non-zero weight needs its variables:
`stage` for `stage_clear`, `lives` or `game_over` for `life_loss` (with `playing` when the
game has it), `score` for `score`, and the config is rejected without them.

- **stage_clear** counts how far `stage` went up (a count of stages cleared or a stage
  number; never down).
- **life_loss** is 1 on a step where `lives` drops by exactly one or `game_over` goes from 0
  to 1, while `playing`, when the game has it, was 1 before: the rule gth-play rewinds on,
  plus one guard gth-play doesn't need (it rewinds at the first trigger): a `lives` drop
  once `game_over` is already 1 isn't a loss. gth-play's exception for endings isn't here: an
  episode stops at `cleared`, before them. Nor is a continue refilling `lives`. A
  `game_over` after `lives` reached 0 on an earlier step counts: where `lives` counts the
  spare ships (Gunhed's) that is the last ship. So in a game whose `lives` counts the ship
  in play, `game_over` must go to 1 on the step `lives` reaches 0 (all the ALE games do:
  `tests/test_ale.py` checks it), or the config must not have `game_over`; else the last
  life counts twice.
- **score** counts the points gained. A drop in `score` is a reset (a new game, or a continue
  that clears the score), not a loss: the step then counts the new score from 0. A game whose
  score can legitimately fall (some Atari games) needs a weight of 0 here.
- `score_can_dip = true`, optional, is for a score that a step may end in the middle of adding to
  (ESP Ra.De.: 237,900, then 237,010, then 238,010), where a drop would pay the whole score again.
  The step that drops then pays no points, and the next tells: at or above the last score, it pays
  the difference to it; below, it was a new game. `gtharness.rewards.SteadyScore` does it, one for
  each environment and shard, for `RetroEnv` and the training windows. Three limits: `GameReward`
  called on the game's own readings doesn't know of it and pays a dip wrong; a dip on an
  episode's last step pays nothing for that step's points, since no step follows to tell; and two
  steps in a row that dip are taken for a new game, whose whole score is paid (none seen in the
  whole games of ESP Ra.De. played for it).

`gtharness.rewards.GameReward(config)` is this reward, for `RetroEnv` and the training
windows (docs/training.md). The env reports each term's unweighted count over the step in
`info["reward_terms"]`, so each is logged on its own; a term is counted whenever the game has
its variables, even at weight 0. The terms are counted per step, not per frame: two lives lost
within one step's frames (a drop of two) count none.

Pick the score weight so a step's score term stays small next to a stage clear or a lost
life: score is the densest term, and a large weight lets it drown the other two.

The weights in use are 1 for a stage, -1 for a ship, and a score weight that makes a typical
stage's points come to about 1. `scripts/pce_ram.py points GAME` measures them for a game in
`tests/pce_ram.toml`: what each stage pays in whole games of random play with the ship kept alive,
into the entry's `points`. The last stage is among them and often pays far more: without it the
median is 0.84 to 1.04 in MUSHA, Soldier Blade, Final Soldier and Super Star Soldier. The test holds
the weight to the median of all (0.75 to 1.33 a stage) and plays the first of the games again. Such a ship doesn't chain or graze on purpose, so a good player
earns more: name what multiplies a game's points in its README.

## RAM search

RAM search finds a game's RAM variables and checks them, the way an emulator's cheat search
does: snapshot a memory, play a little, keep only the candidates whose value changed as
expected, repeat until few are left. It is a developer tool for writing `[ram]` tables;
game RAM is never a policy's input (architecture.md, "Observations and RAM").

A search covers one **space**: a core memory (`system_ram`, `save_ram`, `video_ram`, `rtc`),
by offset, or `memory_map`, every memory map region that isn't constant (ROM), by emulated
address; a mirror (the same memory mapped at several addresses) is searched once, at its
lowest address. Addresses read as `[ram]` variables do, through the first region registered
that holds them, so if a core registered other memory over that lowest address first, the
search reads that memory there and can miss a variable held only in the mirror (no known core
does this). It reads each candidate through one or more **views**, all searched at once:

| View | Reads |
|---|---|
| `le1`, `bcd1` | one byte, unsigned or packed BCD |
| `le2`, `be2`, `bcd2`, `bcd2-swap16` | two bytes |
| `le4`, `be4`, `bcd4`, `le4-swap16`, `be4-swap16`, `bcd4-swap16` | four bytes |

The encodings are those of RAM variables (above, "RAM variables"); `-swap16` swaps the bytes
of each 16-bit word first (FBNeo's 68k RAM) and is searched only at even offsets (even
addresses in `memory_map`). `be1` and `le2-swap16` are accepted but repeat `le1` and `be2`;
`all` names the twelve above. A BCD candidate is dropped whenever its bytes aren't BCD.

A **relation** compares each candidate's value with its value at the previous snapshot:
`equal`, `changed`, `increased`, `decreased`, or `equals` a given value (the number on
screen). Every filter takes a new snapshot, so the next one compares with it.

### Scripts

A search script (`gth_config::SearchScript`) plays a game from its reset and narrows the
candidates step by step, so a search can be rerun after a core update or kept beside the
game as the evidence for its `[ram]` table:

```toml
space = "system_ram"
views = ["all"]           # or a list: ["bcd4", "le2"]

[[step]]                  # hold shot for 300 frames: the score went up
press = ["a"]
frames = 300
expect = "increased"

[[step]]                  # wait without shooting: it stayed
frames = 120
expect = "equal"

[[step]]                  # the score on screen now
expect = "equals"
value = 1500
```

Each step, in order: loads `state`, a savestate file relative to the script's directory, if
given; holds `press` (RetroPad buttons, as in a reset script) for `frames` frames; then
filters by `expect` (and `value`, for `equals` only). A step without `expect` takes a new
snapshot without comparing (it drops only BCD candidates that stopped being BCD). For
lives, use pairs of savestates made just before and just after a death: a `state` step with
the first, then one with the second and `expect = "decreased"`, once per pair.

What narrows a search fastest (from the Gunhed, Psikyo and Zanac searches):

- Put `expect` on the step that presses: a step without one rebases, so a change it causes
  (a bomb spent as the button goes down) is lost from the next comparison.
- `equals` with the value on screen beats `changed`: sprite and timer bytes also change at
  the moment a flag does, but rarely hold the same value at two such moments
  (Gunhed's `mode.toml` reaches its byte only at the second GAME OVER).
- A value with more digits than a smaller view can hold rules that view out: the score
  past 9999 drops the 2-byte BCD view of its low bytes.
- A game that plays on without input (enemies kill the ship) gives lives and game-over
  scripts from the reset with no savestates.
- A copy of the variable that the HUD draws from lags it after some changes (Strikers 1945's
  score): filter `equals` at a step where the two differ, or both stay.
- For a value that changes faster than a step (a timer, a frame counter, a scrolling
  position), use 1-frame steps or `--watch`: sampled once a second it aliases, so its
  `changed` or `increased` pattern is unrelated to what it does between samples. Slow values
  like the score are fine with long steps, since a step compares only its two ends.
- Find flags (`playing`, `game_over`, a mode byte) and check deaths by sampling the RAM
  every frame, not every `env.step`: run the core one frame at a time
  (`env._core.run_inputs([(buttons, 1)])`, then `env._core.read_ram(config)` or a dump of
  `env._core.memory(2)`), as `test_the_attract_demo_is_not_play` in `tests/test_gunhed.py`
  does. `env._core` is internal: use it in tests and one-off discovery scripts, never in
  library code. The players and the ROM sweep apply the drop-of-one rule per frame, so a
  flag that is right only at step boundaries can still let a death through (Zanac's first
  play flag read 0 under the "AREA n" banner, where the ship already dies), and a step of
  several frames can hide a short-lived value or two drops at once. Zanac's `playing` (games/zanac/
  README.md) was found by dumping the work RAM every frame from power-on, through the
  attract demo and a game.
- HUD digits drawn as sprites put the score's digits in OAM or sprite RAM, so an `equals`
  search can hit those copies as well as the variable. Check a hit's neighbours and that it
  survives a screen change (a pause or a game over) before pinning it.
- A savestate holds the core's work RAM verbatim (poked this way on FBNeo, `mednafen_pce_fast`
  and `fceumm`: the Psikyo games, Gunhed and Zanac), so a search can find a value, and a
  test can poke it, by editing the bytes in `core.serialize()` and loading the result.
  `poke_work_ram(env, offset, value)` in `tests/ram_support.py` does that for `system_ram`
  (`memory(2)`): it finds the dumped work RAM inside the state, writes the byte at that
  offset and unserializes. It only asserts that the RAM is found, not that it appears once
  or that the poke took (a core keeping a second copy would restore the old byte from it),
  so check a new core first: `state.count(env._core.memory(2)) == 1`, and the byte reads
  back changed after the poke. The tests use it to keep a ship
  alive (setting `lives` back to 3) until a stage clear, and to turn Gunhed's invincibility
  byte on; it also holds a boss on screen for a search that needs a state play can't reach.
- Only one core can be loaded per process (docs/architecture.md): close an environment
  before making another, and run parallel ones in separate processes.
- Power-on RAM isn't the game's yet: fceumm's work RAM is all 0xFF and FBNeo's Psikyo boards
  hold other values until the game clears them in its first frames (Zanac's `lives` byte
  goes 255 to 0 on frame 5, Gunbird's 202 to 0 on frame 12; docs/human-play.md, "Rewind").
  In a dump from power-on that reads as a huge `lives` drop, and Zanac's `game_over`
  (`lives` byte `equals = 0`) going 0 to 1 on frame 5: ignore everything before `playing`
  first turns 1. That is also why the rule needs `playing` exactly 1 on the frame before
  (0xFF is nonzero) and why a game whose `lives` byte holds junk at power-on needs `playing`.
- A position (the player's `x` and `y`) answers the d-pad a few frames late and keeps
  moving 2-3 frames after release: put a settle step (no `expect`, so it rebases) after
  each move before an `equal` step, move along one axis and then across, and keep the
  moves short enough that the ship never stops at a screen edge (Psikyo's
  `searches/x.toml`). Start from a reset that ends
  where the ship first answers the d-pad, or the first moves are lost. Several words
  follow a ship (its object, sprite copies, lagging copies): keep the one that follows it
  through a death.
- Look for the bomb stock and the boss-present flag with the score and lives; they are
  the usual extra `[ram]` variables a shooter config needs.

### Running a search

`gth ram-search <game> <data_dir> <script.toml>` loads the game as `RetroEnv.from_game` does
(`--rom-dir`, `--core-path` and `--games-dir` as there), resets it, runs the script and prints
the candidate counts (at the start, then after each step) and the first `--limit` (20)
candidates, each as a `[ram]` table to paste and rename. `--watch FRAMES` then runs that many
frames (at most 108000, and 10 million values in all) with no button held and prints the
candidates' values after each, which tells a score apart from a timer; `--json` prints it
all as JSON. Exit status: 0 when candidates are left, 1 when none are, 2 on an error (a bad
script, a missing savestate, a watch over its caps).

From Python, `gtharness.ramsearch.run_script(env, path)` runs a script on an environment and
returns the `_native.RamSearch` (docs/native.md), which can keep filtering by hand (`filter`,
`rebase`), list `candidates(limit)` and `watch` them over given inputs. The search runs in
Rust; over a large memory map, build the extension with `maturin develop --release`.

### Checking variables in tests

`gtharness.ramsearch.assert_ram(info["ram"], name, expected)` asserts that a RAM variable
equals a value, or satisfies a predicate, after known play: a game test plays a script from
the reset (or a savestate) and checks the score or lives it should leave. Tests that need the
game's ROM skip without it (docs/testing.md).

## `cores.lock`

The pinned build of each core, parsed by `gth_config::CoresLock`. The cores workflow builds
and releases it, and `gth cores fetch` checks this platform's build against it (docs/cores.md):

```toml
build = "ubuntu-24.04/glibc-2.39"   # required: the Linux build environment (docs/cores.md)
android_build = "ndk-27.3.13750724/api-26"   # required: the NDK and minimum API level

[cores.fbneo]
repo = "https://github.com/libretro/FBNeo"
commit = "<40 hex digits>"
library_version = "<what retro_get_system_info reports>"

[cores.fbneo.artifacts]   # SHA-256 of the built library per target triple
aarch64-apple-darwin = "<64 hex digits>"
```
