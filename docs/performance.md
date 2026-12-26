# Performance

How fast the harness runs real cores, how big and fast their savestates are, and whether
their recordings replay: `gth bench` (`python/gtharness/bench.py`) measures all of it, and
this page keeps each machine's results and the decisions taken from them.

## Running the benchmark

Build the extension in release first (`maturin develop` builds debug, and the benchmark
warns about a debug build), fetch the pinned cores, and keep other heavy work (builds, other
benchmarks) off the machine while it runs:

```sh
uv run maturin develop --uv --release
uv run gth cores fetch data
GTH_ROM_DIR=~/roms uv run gth bench data --game gunhed --game zanac --game lightening-force \
    --game bgaregga --out runs/bench --json runs/bench.json
```

`--game ID` takes a game in `games/` (its content is found by SHA-1 in the ROM directory,
docs/roms.md); `--content CORE=PATH` takes content that has no game config yet, such as an
arcade set, with the core's default options and no settle frames (docs/games.md), so a core
that needs them (FBNeo) desyncs at frame 1 that way. It prints the tables below in
Markdown, progress on stderr, and with `--json` the raw results. The exit status is 1 when a
target desyncs or a reloaded savestate diverges, and 2 on a usage or config error.
Recordings go under `--out`: they are made from the user's ROMs, so keep them out of git
(`runs/` is ignored).

On TheaterPC (Windows, PowerShell), the same command from a checkout, with its ROM
directory:

```powershell
uv run maturin develop --uv --release
uv run gth cores fetch data
$env:GTH_ROM_DIR = "D:\research\roms"
uv run gth bench data --game gunhed --game zanac --game lightening-force `
    --game bgaregga --out runs\bench --json runs\bench.json
```

Then add its tables to "Results" below, under the machine.

### What it measures

The benchmark runs each target with its own game config (`bench.target_config`): the game's
core, content, core options, settle frames, turn and crop, no RAM variables, the four action slots on B, A,
Y and X, and a reset script that coins and presses start a few times (about 13 seconds), so
play leaves the title screen in most games. It measures the same thing before and after a
game's own `game.toml` is written. A game's target keeps the game's `[content]` table
(`GameConfig.content_toml`), so its recordings identify the content as the game's own do,
and a clone inside its parent's archive (`in_parent`, `ddpdojblk`), whose path doesn't exist,
is identified by that archive (docs/recording-format.md); `--content` targets are named by
the file's size and hashes. Actions are uniformly random flat actions
(docs/actions.md). Every measurement runs in spawned processes, one core per process.

- **Single process**: one `RetroEnv` with 256x256 observations, at frameskip 1, 2 and 4, in
  five timed batches of 1000 steps (medians). Per step: the whole `env.step`; the native step
  (`_native.Core.step` alone, which emulates `frameskip` frames and renders the observation);
  of that, emulating (`Core.run_inputs`, no render) and rendering (the difference); and the
  Python overhead. Every batch of every frameskip starts from the state right after the
  reset, and the three loops run the same frames from it, so neither the rows nor the loops
  differ by game scene. The Python overhead is timed inside
  `env.step`: a wrapper around the core times its `step` call, and the rest of `env.step`
  (action checks and lookup, the `read_ram` call, the reward, the info dict) is the overhead.
  "Max-pool" is what max-pooling the step's last two frames (`maxpool`, docs/evaluation.md)
  adds to the native step: the same loop again with `_native.Core.maxpool` on.
  The wrapper's own cost counts as overhead, so the figure errs high. A native call's
  boundary (a `Core.frames_run` read) costs about 0.02 µs, so timing native calls from Python
  is accurate to well under a microsecond.
- **Processes at once**: N environments, each in its own process, stepping for 5 seconds
  after all are ready (a barrier); total frames/s and per process. N is 1, 2, 4 and the CPU
  count minus one, from `os.cpu_count()`.
- **Vector env**: the same N environments through `ProcessVecEnv` (docs/architecture.md,
  "Vector env"), next-step autoreset and copied observations, stepped from the benchmark's
  process with random actions for 5 seconds after a 60-step warm-up, once per `--spin-wait`
  (0, sleeping at once, and 0.01 s by default): total frames/s and agent steps/s, so the
  difference from "Processes at once" is what batching costs (the lockstep wait for the
  slowest environment, the pipes, the copies, and with no busy-wait the wake-ups). Also
  each environment process's peak resident memory (`peak_rss`: `getrusage` on macOS and Linux, the peak working set on
  Windows) and the benchmark process's.
- **Savestates**: size, and the median time of 100 saves (`Core.serialize`) and loads
  (`Core.unserialize`, which includes the game's settle frames). "Reload matches": 600 steps after loading the state give the same
  observations as the run that played on from it before any load, so a savestate that
  misses some of the core's state shows up here.
- **Determinism**: 36000 frames (10 minutes) of random actions at frameskip 4, recorded
  with a desync check on every frame (`checks_every = 1`, docs/recording-format.md), then
  replayed in a fresh process, as shard export replays (so state a core keeps between loads
  in one process can't hide a difference). The recorded frames include the reset's first
  observation (4 frames). The action space has no start or coin, so after a game over the
  rest of the run may be continue or attract screens that ignore the input: the replay
  still checks the emulation frame by frame, but less of the input path than ten minutes of
  play would.

### Cost split

`gth bench --split` measures only where one agent step's time goes, for any game and core, with
the settings a training run uses:

```sh
uv run gth bench data --game gunbird --split --frameskip 4 --obs-size 160 112 \
    --maxpool --grayscale --json runs/split.json
```

It plays each game under its own config, unlike the rest of the benchmark, since reading the
game's RAM is one of the parts (`--content` targets have none). It writes no recordings, so
`--out` isn't needed. Each part is the difference between two loops over the same `--steps`
random steps from the same state, the median of `--rounds` rounds, in the process's CPU time
(`python/gtharness/costsplit.py`):

| Column | What it is |
|---|---|
| Step | the whole `env.step` |
| Emulate | running the core, no observation |
| of it drawing, of it sound | what emulating saves when the core is told no frame will be seen, or no sound heard |
| Resize | making the observation: max-pool, crop, turn, gray, resize |
| Reads | RAM variables, the reward and Python |
| Hand-over | wall-clock time a `ProcessVecEnv` step of one environment spends outside the environment's own step |
| Hiding unseen frames saves | what the native step saves when the core is told its first frames won't be seen: all but the last, or the last two with `--maxpool` |
| Spread | the widest range of a loop's rounds, over its median: parts smaller than this share of the step are noise |

Drawing and sound use libretro's `GET_AUDIO_VIDEO_ENABLE` (docs/libretro.md, "Host"), which
`fbneo`, `genesis_plus_gx` and `snes9x` ask; for the others they are `n/a`, and a sampling
profiler has to tell. **The signal isn't free of consequences**: a core may keep other state when
it skips work. So the command also reports whether the observations, the system RAM and the
savestates after every step equal the normal run's, for:

- **hidden frames**: the frames no observation shows (n/a when a step has none to hide);
- **no sound**;
- **nothing**: the normal run again. If it differs, the core doesn't repeat itself after a state
  load (it may need settle frames, docs/games.md), and the other rows say nothing about skipping;
- **nothing, after those**: the normal run once more, after the others. If only this one differs,
  skipping left something behind that loading a state doesn't clear.

A normal run tells the core that everything is used, rather than declining its question as
training does. Once told there is no sound, `genesis_plus_gx` keeps the sound chip off when the
question is declined, so a later normal run would be timed partly silent. One such frame also
runs before each state load, because a load's settle frames always decline.

"Same" there is evidence for those steps of that game, not proof for the core. RAM is n/a for a
core that exposes none.

The CPU clock has to be fine enough for the loops. The command measures how often it moves, and
when a loop lasts under 100 of its ticks it prints n/a for every CPU time and how many `--steps`
to try. This matters on Windows, where the clock moves about every 15.6 ms (Python reports 100
ns), so each loop has to take about 1.6 s: the default 1000 steps are enough at 1.6 ms a step.

How far to trust the drawing and sound columns:

- A part marked `~` is approximate: skipping the work changed the game's RAM, so the two loops
  didn't play the same game.
- The columns show what the core saves, not what the work costs. `snes9x` still makes the sound
  when told nobody will hear it and only throws the finished samples away, so its sound cost is
  unmeasured: about 0 there doesn't mean sound is free.

## Results

### Apple M4 Mac, 2026-11-26

Machine: Apple M4, 10 CPUs (4 performance, 6 efficiency), macOS 26.6.2; harness 7f81c13
(release), with every core from the release `cores-afa730086cb24842` (`gth cores fetch`).

| Target | Core | Version | Pinned build |
|---|---|---|---|
| gunhed | `mednafen_pce_fast` | `v1.31.0.0 2de1ce1` | yes |
| zanac | `fceumm` | `(SVN) e0f3086` | yes |
| lightening-force | `genesis_plus_gx` | `v1.7.4 b9c2316` | yes |
| bgaregga | `fbneo` | `v1.0.0.03 261110 GIT0630faa` | yes |

Single process, 256x256 observations: frames/s and the time of one step in µs.

| Target | Frameskip | Frames/s | Env step | Native step | Emulate | Render | Python | Python share |
|---|---|---|---|---|---|---|---|---|
| gunhed | 1 | 4060 | 246 | 245 | 146 | 99 | 0.9 | 0.4% |
| gunhed | 2 | 4944 | 405 | 404 | 307 | 97 | 1.0 | 0.3% |
| gunhed | 4 | 5685 | 704 | 703 | 607 | 96 | 1.2 | 0.2% |
| zanac | 1 | 5957 | 168 | 168 | 127 | 41 | 0.9 | 0.5% |
| zanac | 2 | 6756 | 296 | 295 | 254 | 42 | 0.9 | 0.3% |
| zanac | 4 | 7377 | 542 | 545 | 505 | 40 | 0.9 | 0.2% |
| lightening-force | 1 | 1551 | 645 | 645 | 237 | 408 | 1.3 | 0.2% |
| lightening-force | 2 | 2287 | 874 | 870 | 467 | 402 | 1.4 | 0.2% |
| lightening-force | 4 | 2953 | 1355 | 1354 | 950 | 403 | 1.5 | 0.1% |
| bgaregga | 1 | 1725 | 580 | 576 | 247 | 329 | 0.9 | 0.2% |
| bgaregga | 2 | 2450 | 816 | 820 | 483 | 337 | 0.9 | 0.1% |
| bgaregga | 4 | 2839 | 1409 | 1413 | 1084 | 329 | 1.1 | 0.1% |

Processes at once, 256x256 observations: total frames/s (and per process).

| Target | Frameskip | N = 1 | N = 2 | N = 4 | N = 9 |
|---|---|---|---|---|---|
| gunhed | 1 | 3842 (3842) | 7948 (3974) | 14510 (3628) | 22367 (2485) |
| gunhed | 2 | 5384 (5384) | 10280 (5140) | 19617 (4904) | 29177 (3242) |
| gunhed | 4 | 6427 (6427) | 12598 (6299) | 23408 (5852) | 34709 (3857) |
| zanac | 1 | 5981 (5981) | 11679 (5840) | 21371 (5343) | 31988 (3554) |
| zanac | 2 | 6737 (6737) | 13147 (6573) | 24839 (6210) | 36971 (4108) |
| zanac | 4 | 7170 (7170) | 14360 (7180) | 27112 (6778) | 40012 (4446) |
| lightening-force | 1 | 1643 (1643) | 3245 (1623) | 6016 (1504) | 9845 (1094) |
| lightening-force | 2 | 2345 (2345) | 4606 (2303) | 8925 (2231) | 13962 (1551) |
| lightening-force | 4 | 2944 (2944) | 5799 (2899) | 11384 (2846) | 17945 (1994) |
| bgaregga | 1 | 1594 (1594) | 3127 (1564) | 5644 (1411) | 9016 (1002) |
| bgaregga | 2 | 2128 (2128) | 4179 (2090) | 7699 (1925) | 12403 (1378) |
| bgaregga | 4 | 2537 (2537) | 4993 (2496) | 9414 (2354) | 14955 (1662) |

| Target | Savestate bytes | Save µs | Load µs | Reload matches |
|---|---|---|---|---|
| gunhed | 80586 | 10 | 73 | yes, 600 frames |
| zanac | 21976 | 2 | 9 | yes, 600 frames |
| lightening-force | 1036288 | 35 | 14 | yes, 600 frames |
| bgaregga | 158836 | 16 | 244 | yes, 600 frames |

| Target | Frames recorded | Replayed | Desync | Record s | Replay s |
|---|---|---|---|---|---|
| gunhed | 36004 | 36004 | none | 7.5 | 6.3 |
| zanac | 36004 | 36004 | none | 7.9 | 7.3 |
| lightening-force | 36004 | 36004 | none | 12.6 | 11.3 |
| bgaregga | 36004 | 36004 | none | 17.0 | 16.2 |

The numbers are from one run with no builds running (`pgrep -f '[c]argo|[r]ustc'` logged
every second). An earlier run the same day, with a local build of the same FBNeo source
before its release, agreed within about 2% for single-process frames/s (Battle Garegga
included), except Gunhed, about 6% slower then; its 9-process totals were 2-5% lower for
every target. Save and load times vary by a few µs between runs. What they show:

- Rendering the 256x256 observation costs a fixed amount per step (40-410 µs, depending on
  the core's frame size and pixel format), while emulating scales with the frames run, so
  frameskip raises frames/s most where rendering is a large share of the step: from
  frameskip 1 to 4, Lightening Force gains 1.9x, Battle Garegga 1.6x, Gunhed 1.4x and Zanac
  1.2x.
- Processes scale nearly linearly up to the four performance cores (each process keeps
  88-97% of its single-process rate at N = 4). From 4 to 9 processes the total rises by
  48-64%: each of the five extra processes, on efficiency cores, adds 38-51% of a
  performance core's rate. The parallel runs play on from the reset without restoring a
  state, so their scenes differ from the single-process table's (Gunhed at frameskip 4 runs
  6427 frames/s there against 5685 here).
- Savestates are small (22 KB to 1 MB) and take 2-73 µs to save or load, so per-step
  checkpoints for resets or branching are cheap. Battle Garegga's load takes 244 µs because
  it includes its settle frame, one emulated frame (247 µs at frameskip 1 above); see
  "FBNeo and savestates" below.

### Max-pool cost, Apple M4 Mac, 2026-11-27

Max-pooling keeps the frame before the last one (a buffer swap per emulated frame, a copy
on a dupe) and converts both frames before taking their maximum, so it costs about one
more crop and conversion per step, not per frame. Measured with the max-pool column (added
after the run above) on Battle Garegga only, with a local FBNeo build
(`v1.0.0.03 261127 GIT9f550318a`, not the pinned one) and other work on the machine (load
average about 4), a release build of the harness with this column:

| Target | Frameskip | Frames/s | Env step | Native step | Emulate | Render | Python | Python share | Max-pool |
|---|---|---|---|---|---|---|---|---|---|
| bgaregga | 1 | 1719 | 582 | 579 | 246 | 333 | 1.0 | 0.2% | +25 |
| bgaregga | 2 | 2457 | 814 | 814 | 480 | 334 | 1.0 | 0.1% | +24 |
| bgaregga | 4 | 2822 | 1417 | 1437 | 1097 | 340 | 1.2 | 0.1% | +26 |

So max-pooling adds about 25 µs (2-4%) to a 256x256 step, the same at every frameskip;
the other columns agree with the full run above within 1%. The other targets' figures wait
for the next full run.

### Sprite masks cost, Apple M4 Mac, 2026-11-28

The Psikyo owner plane (docs/recording-format.md, "Sprite masks") costs twice: the core
writes it on every drawn frame, masks or not (our FBNeo fork's `59f8620`; from `432bf59` on
only when masks are exported, docs/cores.md, "Forks"), and an export with `--sprite-masks yes` reads, compresses and stores it per sample.
Measured on Gunbird with a release build of the harness and two local FBNeo builds, the
plane's commit and the one before it (`9ee23cb`, then pinned), alternating, two runs each,
with other work on the machine (load average about 3). Single process, 256x256
observations, the median of both runs:

| Build | Frameskip | Frames/s | Env step | Emulate | Render | Savestate bytes | Load µs |
|---|---|---|---|---|---|---|---|
| `9ee23cb` | 1 | 1250 | 800 | 462 | 337 | 298894 | 457 |
| `59f8620` | 1 | 1221 | 820 | 481 | 339 | 298894 | 474 |
| `9ee23cb` | 4 | 1875 | 2134 | 1812 | 333 | 298894 | |
| `59f8620` | 4 | 1806 | 2215 | 1894 | 337 | 298894 | |

So the plane adds about 20 µs (4%) to each emulated frame, the same at every frameskip, and
nothing to the savestate (it isn't saved). The runs agreed within 1%. The load includes the
settle frame, hence the same +20 µs.

The export side, on two 7,200-frame `gth capture` random-play recordings of Gunbird exported
at the native 320x224 with `--sprites yes` (14,398 samples, one job): 9.6 s and 247 MB with
`--sprite-masks no`, 11.8 s and 293 MB with `yes`, so about 150 µs and 3.2 KB per sample for
the masks (a raw plane is 140 KB).

### Vector env, Apple M4 Mac, 2026-12-09

Machine as above; harness 079d678 (release; measured before its rebase onto the Gunbird merge, which changed only Gunbird's files and an error message), with the cores of that commit's `cores.lock`
(`mednafen_pce_fast` `2696b35`, `fceumm` `e0f3086`, `genesis_plus_gx` `b2b490f`, `fbneo`
`GIT59f8620`), observations 256x256, no other process above 5% CPU at the start. Command:
`gth bench data --game gunhed zanac lightening-force bgaregga --frameskip 1 4 --processes
1 4 9`. The benchmark's whole process tree peaked at 0.93 GB (summed every second).

Processes at once, the same run, for comparison: total frames/s (and per process).

| Target | Frameskip | N = 1 | N = 4 | N = 9 |
|---|---|---|---|---|
| gunhed | 1 | 3709 (3709) | 14340 (3585) | 22398 (2489) |
| gunhed | 4 | 6357 (6357) | 22931 (5733) | 33772 (3752) |
| zanac | 1 | 5835 (5835) | 20522 (5131) | 30808 (3423) |
| zanac | 4 | 7157 (7157) | 25792 (6448) | 38912 (4324) |
| lightening-force | 1 | 1607 (1607) | 5867 (1467) | 9737 (1082) |
| lightening-force | 4 | 2937 (2937) | 11303 (2826) | 17927 (1992) |
| bgaregga | 1 | 1634 (1634) | 5474 (1369) | 8996 (1000) |
| bgaregga | 4 | 2573 (2573) | 9239 (2310) | 14116 (1568) |

`ProcessVecEnv` by `spin_wait` (s): total frames/s (and per process), and the peak resident
memory of one environment process in MB.

| Target | Frameskip | Spin wait | N = 1 | N = 4 | N = 9 | Peak RSS |
|---|---|---|---|---|---|---|
| gunhed | 1 | 0 | 3307 (3307) | 10830 (2708) | 14118 (1569) | 62 |
| gunhed | 1 | 0.01 | 3292 (3292) | 7162 (1790) | 10114 (1124) | 62 |
| gunhed | 4 | 0 | 6065 (6065) | 19923 (4981) | 24265 (2696) | 62 |
| gunhed | 4 | 0.01 | 6047 (6047) | 11682 (2920) | 9183 (1020) | 62 |
| zanac | 1 | 0 | 4783 (4783) | 15214 (3804) | 17445 (1938) | 62 |
| zanac | 1 | 0.01 | 5180 (5180) | 9535 (2384) | 4633 (515) | 61 |
| zanac | 4 | 0 | 6698 (6698) | 23186 (5797) | 27344 (3038) | 62 |
| zanac | 4 | 0.01 | 6862 (6862) | 13277 (3319) | 20409 (2268) | 62 |
| lightening-force | 1 | 0 | 1552 (1552) | 4859 (1215) | 6673 (741) | 68 |
| lightening-force | 1 | 0.01 | 1542 (1542) | 3406 (852) | 5081 (565) | 68 |
| lightening-force | 4 | 0 | 2818 (2818) | 9748 (2437) | 13603 (1511) | 68 |
| lightening-force | 4 | 0.01 | 2853 (2853) | 6517 (1629) | 10135 (1126) | 68 |
| bgaregga | 1 | 0 | 1539 (1539) | 4775 (1194) | 6713 (746) | 91 |
| bgaregga | 1 | 0.01 | 1565 (1565) | 3411 (853) | 5457 (606) | 91 |
| bgaregga | 4 | 0 | 2484 (2484) | 8549 (2137) | 10755 (1195) | 91 |
| bgaregga | 4 | 0.01 | 2509 (2509) | 5577 (1394) | 3920 (436) | 92 |

What they show:

- **Memory:** an environment process peaks at 61-62 MB (Gunhed, Zanac), 68 MB (Lightening
  Force) or 91-92 MB (Battle Garegga), the same at 1, 4 and 9 processes; the parent (the
  benchmark process, whose peak only grows over the run) at 62-90 MB. Nine Battle Garegga
  environments take under 1 GB.
- **One environment:** the vector env runs at 82-97% of the plain process, stepping back to
  back, and busy-waiting changes that by 8% at most.
- **Sleeping between steps costs speed once the sleep is long:** stepping Gunhed at
  frameskip 1 in a loop takes 250-275 µs a step, and the same after a `time.sleep` of
  50-100 µs; after 1 or 5 ms, 616-634 µs (2.3x). Likely the woken thread lands on an
  efficiency core or a core that clocked down. The benchmark steps back to back, so it
  barely shows this; a learner whose forward pass takes a millisecond or more between steps
  will. Under load it reaches short sleeps too: with nine other processes busy on the CPUs,
  a 20 µs sleep already slowed the next step 2.2x, and raising the thread's QoS class to
  user-interactive didn't help.
- **Busy-waiting needs spare performance cores:** at N = 4 (five busy processes on four
  performance cores) it costs 29-43% of the frames/s, and at N = 9 (ten on ten CPUs) 19-73%.
  So `spin_wait` is worth it only while the processes and the parent fit on the performance
  cores (on an M4, one environment), and then only above the time between steps; 0
  otherwise.
- **Lockstep costs the rest:** with no busy-wait, 4 processes reach 74-93% of the same
  processes run freely, and 9 reach 57-76%. Every step waits for the slowest environment,
  and with more processes than performance cores the slowest is on an efficiency core;
  free-running processes don't wait for each other.

### Cost split, Apple M4 Mac, 2026-12-16

`gth bench --split --frameskip 4 --obs-size 160 112 --maxpool --grayscale`, 1000 steps, 5
rounds, spread at most 2%, with another job on the machine (load 2.5 to 3); `snes9x` built locally
from its pinned commit. CPU µs per step of 4 frames; the hand-over is wall-clock µs.

| Game | Core | Step | Emulate | of it drawing | of it sound | Resize | Reads | Hand-over | Hiding unseen frames saves |
|---|---|---|---|---|---|---|---|---|---|
| `gunbird` | `fbneo` | 1931 | 1830 | 394 | 105 | 98 | 3 | 52 | 205 |
| `gunhed` | `mednafen_pce_fast` | 799 | 600 | n/a | n/a | 190 | 9 | 48 | n/a |
| `zanac` | `fceumm` | 729 | 663 | n/a | n/a | 66 | -0 | 45 | n/a |
| `lightening-force` | `genesis_plus_gx` | 1175 | 951 | 197 | ~251 | 222 | 2 | 37 | 94 |
| F-Zero (no game config) | `snes9x` | 1549 | 1368 | 469 | not measured | 181 | -1 | 40 | 229 |
| Donkey Kong Country (no game config) | `snes9x` | 1542 | 1363 | 623 | not measured | 180 | -1 | 39 | 310 |

`~`: approximate, since without sound the game's RAM changed. `snes9x`'s sound isn't measured: the
command printed 1 and 2 µs, what throwing its finished samples away saves (above).

What skipping changed, against the normal run, for the cores that ask. The normal run repeated,
at once and after the others, was the same for all four:

| Game | Frames nobody sees | No sound |
|---|---|---|
| `gunbird` | nothing | savestate |
| `lightening-force` | savestate (the VDP's sprite-collision flag, which a game can read) | observations, RAM, savestate |
| F-Zero | nothing | nothing (the sound was still made) |
| Donkey Kong Country | one observation of 1000 | nothing (the sound was still made) |

So neither can be turned on for every core as it is: hiding frames is exact on these runs of
`gunbird` and F-Zero, and not on Genesis. Resizing is a larger share on the consoles, whose
frames are cheaper to emulate.

### FBNeo speed-ups, Apple M4 Mac, 2026-12-16

What our fork's four speed commits (docs/cores.md, "Forks") and `hide_unseen_frames`
(docs/libretro.md, "Hidden frames") save: CPU µs per training step (frame skip 4, max-pool,
160x112 gray, RAM variables and reward) on recorded play, each step holding one action. Every
build ran in turn in fresh processes, with other jobs on the machine (load 4 to 7); the fastest
of 3 passes, then the median over the rounds. The rows add up: each includes the ones above it.

| Gunbird, 1500 steps, 7 rounds | µs per step | against `59f8620` |
|---|---|---|
| the build pinned before, `59f8620` | 1958 | |
| + wait loops skipped | 1324 | -32% |
| + less work per instruction | 1246 | -36% |
| + faster screen clear | 1122 | -43% |
| + owner plane only on request | 1069 | -45% |
| + frames nobody sees hidden | 957 | -51% |

On a recording of a trained agent (2,138 steps, 5 rounds) it goes from 1945 to 974 µs (-50%).

The other games, 1000 steps, 3 rounds. They have no wait loops in the table, so only the other
changes help:

| Game | Pinned build | Four commits | and hidden frames |
|---|---|---|---|
| `s1945` | 1850 | 1542 (-17%) | 1421 (-23%) |
| `ket` | 2490 | 2196 (-12%) | 1745 (-30%) |
| `ddp3` | 2440 | 2156 (-12%) | 1714 (-30%) |
| `ddpdojblk` | 2425 | 2113 (-13%) | 1699 (-30%) |
| `bgaregga` | 1150 | 1058 (-8%) | not allowed |

The screen clear alone, 320x224: 30 µs before, 3 µs after with clang at `-O2` and `-O3` and GCC 16 at
`-O2` and `-O3` on arm64. A simple loop over the whole screen is as fast only where the compiler
vectorises it: clang does at both levels, GCC at `-O3` (the Makefile's level) but takes 19 µs at
`-O2` (its level for MSVC). For x86-64 only the code clang generates was inspected, where the old
loop has no vector stores and the new one has, plus calls to `memcpy` and `bzero`; its speed, GCC's x86-64 code and
MSVC weren't checked.

### FBNeo speed-ups, round two, 2026-12-22

What the fork's next commits (docs/cores.md, "Forks": `2de71e8`, `4556781`, `9f89893`) save on
Gunbird, with the training settings of the table above and unseen frames hidden. The Mac was
busy with other jobs, so the builds are compared by the host instructions a step retires
(`proc_pid_rusage`), which the load doesn't change: the released build of `432bf59` (CI's
compiler) and builds of the later commits by the release recipe on this Mac (its own clang;
on Gunbird the two compilers' builds of one source are within 0.1%). TheaterPC was idle, so
there it is CPU time, the median of 9 rounds a build, the builds in turn: the released Windows
build of `432bf59` and the Windows build of `9f89893` from the Cores run of its branch (the
released one has other bytes and was replayed there, not timed).

| Gunbird | `432bf59` | + the sprite-list copy as one copy (`2de71e8`) | + the Z80's idle loop skipped (`4556781`, and `9f89893`) |
|---|---|---|---|
| A trained agent's game, 1,534 steps: million instructions per step (Mac) | 21.91 | 20.40 (-6.9%) | 17.67 (-19.3%) |
| A person's game, 4,672 steps (Mac) | 23.00 | 21.50 (-6.5%) | 18.82 (-18.2%) |
| The agent's game: µs per step (TheaterPC, the Windows builds) | 2309 | | 1862 (-19.4%) |
| The person's game's inputs (TheaterPC) | 2331 | | 1890 (-18.9%) |

Where a Gunbird step's time went before these commits (the build at `432bf59`, by samples):
the 68000 41 to 44%, the Z80 15 to 19%, the sound chip 13 to 15%, drawing 13 to 15%, the
harness 8 to 9%. The copy loop was 22% of the 68000's instructions and the idle loop 71% of
the Z80's. What is left is the game's own work: the next largest single find was 2 to 4% (a
shorter path for the 68000's extension words), which touches every 68000 game and wasn't done.

The other games, random play from the reset, 1,500 steps, million instructions per step, the
same two kinds of build. No table has entries for them, so the commits change nothing for
them. The PGM games' 4% is the compiler's, not the commits': the two compilers' builds of one
source (`9f89893`) differ as much on `ket`, 36.59 and 35.20.

| Game | `432bf59`, CI's build | `4556781`, built here |
|---|---|---|
| `s1945` | 45.31 | 45.14 |
| `bgaregga` | 25.83 | 25.80 |
| `ket` | 37.33 | 35.70 |
| `ddp3` | 37.32 | 35.70 |
| `ddpdojblk` | 36.24 | 34.70 |

Strikers 1945 got its own entries next (`ec95617`): its 68000 spent 65% of its instructions
in the loop that waits for vblank and its Z80 72% in its idle loop (a step's time was 62% the
68000, 11% the Z80, 8% the sound chip, 11% drawing, 5% the harness). Random play from the
reset, 1,000 steps (so not comparable with the 1,500 of the table above), 3 rounds, both
commits built here by the release recipe:

| Game | `9f89893` | `ec95617` |
|---|---|---|
| `s1945` | 42.24 | 20.10 (-52%) |
| `gunbird` | 20.66 | 20.66 |
| `bgaregga` | 25.17 | 25.17 |
| `ket` | 35.20 | 35.21 |

The same on the idle TheaterPC, CPU µs per step, 1,500 steps, the median of 9 rounds a build,
the builds in turn: the released Windows build of `432bf59` and the Windows build of `ec95617`
from the Cores run of its branch.

| Game | `432bf59` | `ec95617` |
|---|---|---|
| `s1945` | 3281 | 1990 (-39%) |
| `gunbird` | 2240 | 1771 (-21%) |

A training run gains much less than a step. The estimate before the measurement was 4 to 5%
more steps a second for Gunbird: a rollout takes 0.89 s of an iteration of 2.14 s and waits
about 0.49 s of it for the games, and 19% off that wait would be 0.09 s. Measured in the
training loop on TheaterPC (two runs at once), `9f89893` gave about 1%: 944 to about 950
steps a second. So little of that wait is the emulation's CPU time. What the rest is wasn't
measured; the vector env section above has candidates (every step waits for the slowest
environment, and a process woken after a pause runs slower at first).

### Color pictures every 2 frames: Gunhed and Gunbird, Apple M4 Mac, 2026-12-26

`gth bench --split --frameskip 2 --obs-size 160 112` (RGB, no max-pool), 1000 steps, 5 rounds, the
second of two runs, spread 5 to 7%, on a busy machine (load 8). CPU µs per step of 2 frames.

| Game | Core | Step | Emulate | Resize | Reads | Hiding unseen frames saves |
|---|---|---|---|---|---|---|
| `gunhed` | `mednafen_pce_fast` | 682 | 432 | 252 | -2 | n/a |
| `gunbird` | `fbneo` | 769 | 576 | 160 | 33 | 73 |

Whole games of random play through `RetroEnv.step`, two steps a decision, frames hidden for
`gunbird` only: 659 decisions per second of processor time for `gunhed` and 678 for `gunbird`
(medians of three runs each, by turns), so a run on `gunhed` steps its games 3% slower. The core wasn't profiled or changed for that.

### TheaterPC

Pending: TheaterPC wasn't reachable when this was written. Run the benchmark there as
described above and add its section.


## Decisions

### P5: batching stays in Python

The trigger: if the Python overhead per step is more than 10% of the step's time at
frameskip 1, P5 moves batching into Rust (a shared-memory ring); otherwise P5 stays a
multiprocessing vector env with shared-memory observations.

**Outcome: below the trigger, so P5 stays a multiprocessing vector env with
shared-memory observations.** On the Mac the overhead is 0.9-1.5 µs per step, 0.2-0.5% of the
step at frameskip 1 (and less at higher frameskip); even Zanac, the cheapest step at 168 µs,
would need 17 µs of overhead to reach 10%. Recheck when TheaterPC's numbers are in, or when
`env.step` gains per-step Python work (RAM variables and a reward, which the benchmark config
leaves out, add `read_ram` work proportional to the variables read).

The vector env built on this (`ProcessVecEnv`, 2026-12-09) keeps the Python per step at a
one-byte command and an empty reply per process, and its measured cost is elsewhere: the
lockstep wait for the slowest process, and the slower step after a long sleep ("Vector env,
Apple M4 Mac" above). Neither would shrink by moving the batching into Rust; stepping a
subset of the environments as they finish (an asynchronous vector env) would address the
first.

## Findings

### FBNeo and savestates

Battle Garegga (`fbneo`) replays in a fresh process on the pinned build: FBNeo's savestates
left out four pieces of state, so a loaded state went on differently depending on what the
process had run before the load. Settling after a load and three commits on our FBNeo fork
deal with them. Each was found by running the same inputs live and from a loaded state in a
fresh process, comparing the frame, the RAM and the whole savestate after every frame, and
naming the first differing savestate bytes by the scan area that wrote them (a diagnostic
build logging each `BurnArea`):

| What the state left out | Symptom without it | Fix |
|---|---|---|
| The palette the Toaplan GP9001 drivers draw with, computed after each frame | The first frame after a load uses the palette the process last drew: desync at frame 1 | `settle_frames = 1` (docs/games.md, "Settle frames") |
| The YM2151's render position and carried samples (`burn_ym2151.cpp`); the game's YM2151 IRQ is timed by rendered samples | The Z80 takes its IRQ at other points: attract mode desyncs in the Z80 RAM at about frame 810 | fork commit `ddb1e8c` (`burn_ym2151`) |
| The scanline the Toaplan scanline register last returned (`toaplan.h`), which sets its new-line bit | The 68000 polls for a different number of cycles: play desyncs at frame 870, one row of the raster split off, with RAM identical | fork commit `904777f` (`toaplan`) |
| The MSM6295's render position and interpolated samples (`msm6295.cpp`) | Samples end at other points, changing the status the Z80 reads: play desyncs in the Z80 RAM at about frame 3340 | fork commit `9fbf243` (`msm6295`) |

The pinned FBNeo build is our fork's `gth` branch with these commits (docs/cores.md,
"Forks"). They were first released as patches applied to upstream's `a836e52` at build time
(release `cores-afa730086cb24842`, the same source). On that build, with settling, the
36004-frame recording above replays fully (as did two more input seeds checked by hand on a
local build of the same changes), and `tests/test_bgaregga.py` checks that attract mode and
play replay and that loaded states match on the user's ROM. The costs: the state grows from
126 KB to 159 KB (almost all of it the YM2151's carried samples), and a load takes about
244 µs instead of 6, since it runs the settle frame.

Psikyo games (`gunbird`, `s1945`) left out four more, found the same way and fixed by four
more fork commits:

| What the state left out | Symptom without it | Fix |
|---|---|---|
| The sprite lists the Psikyo driver copies out of sprite RAM at each vblank and draws two frames later (`psikyo_sprite.cpp`, double-buffered sprites) | The first two frames after a load draw the sprites of whatever the process last ran (none in a fresh process); settling can't fix it, since the settle frames buffer later sprite RAM than the saved run drew, so 1 to 4 settle frames still gave different first frames; RAM identical | fork commit `b061823` (`psikyo`) |
| The YM2610's resampling position and carried samples (`burn_ym2610.cpp`; the render positions were saved, the fraction and the samples weren't) | The frame after a load ends at another sample count, and the chip's slot phases drift from the saved run's from the first frame on (Gunbird: `YM2610.CH*.SLOT*:phasecount` differs in the state one frame after a load); audio differs, and the sound CPU could see it through the ADPCM flags | fork commit `ad94ca3` (`burn_ym2610`) |
| The YMF278B's render position and carried samples (`burn_ymf278b.cpp`), which its scan zeroed on every load | The chip renders a full frame again from position 0, so its slots run ahead of the saved run's for good (Strikers 1945: `m_slots` differs one frame after a load); audio only, since its sound CPU state is fully scanned | fork commit `e85680d` (`burn_ymf278b`) |
| The YM2610 FM core's LFO and envelope counters (`fm.c`: `lfo_cnt`, `lfo_inc`, `eg_cnt`, `eg_timer`; the YM2203 and YM2612 lists have them) | With the render position saved, slot volumes and LFO phases still stepped from another counter after a load (Gunbird: `volume`, `vol_out`, `phasecount` differ one frame after it) | fork commit `f824e12` (`fm.c`) |

With them, a state loaded in a fresh process continues byte for byte as the run that saved it
(the whole savestate was compared frame by frame for 120 frames after loads of 12 checkpoints
per game, and frames and RAM for 2000 more), and both games' 36004-frame benchmark recordings
of play replay in a fresh process with `settle_frames = 1` (`tests/test_psikyo.py` checks
attract mode and play on the user's ROMs). The settle frame is still needed, for a reason
outside the driver: FBNeo's libretro port dupes the first frame a process runs
(`retro_get_system_av_info` flags its video buffer for reallocation, and the first
`retro_run` passes no frame to `video_cb`), so a fresh process that loads a state and draws
at once shows the host's cleared frame. The settle frame absorbs it, for every FBNeo game.
The costs: Gunbird's state grows from 184 KB to 299 KB (64 KB of sprite lists, 48 KB of
YM2610 carried samples), Strikers 1945's from 183 KB to 265 KB (the sprite lists and 16 KB of
YMF278B samples).

One more YM2610 gap affects only the audio, and was found by reading rather than in a replay:
the FM core left out channel 3's per-slot frequencies in 3-slot mode and the channels' pan
(`fm.c`: `SL3.block_fnum`, `pan`; the YM2612 list has them), and its postload doesn't rewrite
channels 3 and 6's pan register (its loops stop before 0xb6), so a game that pans FM channel 3
or 6 to one side would play it on both after a load. The fix also keeps the loaded pan across
the postload's 0xb4/0xb5 rewrites, which recompute it from registers that lack the reset's
writes. Gunbird's audio after a fresh-process load already
matched the live run's, and still does with the fix (fork commit `e803e5d`, `fm.c`; +60 bytes
of state, 298,894 bytes after 600 frames). Strikers 1945 has no YM2610, so its state is
unchanged.

The IGS PGM games (`ket`, `ddp3`, `ddpdojblk`) left out one more, of another kind than the
sound chips': the driver's own carry from one frame to the next.

| What the state left out | Symptom without it | Fix |
|---|---|---|
| The 68000's, Z80's and ARM7's cycle overshoot past each frame's budget in the PGM driver (`pgm_run.cpp`, `nCyclesDone[]`), which the next frame starts by idling off (`SekIdle`, `ZetIdle`) | The first frame after a load runs the CPUs a few cycles more or fewer than the saved run, so their sync points and the sound latch handshake move: the Z80 RAM, then the 68000 RAM, differ from the live run within 2 to 140 frames of a load (Ketsui and DoDonPachi III, 23 of 24 checkpoints), while the frames stay the same for thousands | fork commit `9f55031` (`pgm`) |

With it, a state loaded in a fresh process continues byte for byte as the run that saved it
(the whole savestate compared frame by frame for 120 frames after a load, and frames and RAM
for 3000 frames after loads of 12 checkpoints per game), and the three games' 36004-frame
benchmark recordings of play replay in a fresh process (`tests/test_pgm.py` checks attract
mode and play on the user's ROMs; Black Label loads from `ddp3.zip`, `in_parent`). The PGM
driver needs no settling of its own (it rebuilds its palette from the loaded palette RAM, and
a load in a process that has already drawn a frame continues exactly with no settle frame);
`settle_frames = 1` is for the fresh-process dupe above. The cost: 12 bytes of state.

A known risk the replays don't cover: the PGM boards' v3021 calendar chip reads the host's
clock in FBNeo's libretro build (`BurnGetLocalTime` in `burn.cpp` returns the wall-clock time
unless FBNeo's own movie or netplay is running), and Ketsui polls it. Nothing it read reached
the frames, RAM or state checked above (states saved minutes apart matched, and the 36004-frame
recordings replayed minutes after they were made), so it is left as it is; a game that keeps
the time in RAM or shows it would replay only within the same second, minute or hour, and
would need the clock made deterministic in our fork (a fixed date, or one derived from the
frame count).

The other sound chips' wrappers shared the pattern (a resampling position or carried samples
left out of the scan, and for the YM3812 and Y8950 every chip after the first), as did the
YM2608 FM core's counters and pan and the Y8950's ADPCM registers. Nine more fork commits
add them, and two more add two PGM protection devices' state (the 4-in-1 bootleg's ROM bank,
Puzzli 2's simulation); docs/cores.md, "Pins", lists them. None of our games uses them, so all
but `burn_md2612` (seen on FBNeo's Mega Drive driver, in Thunder Force III's audio after a
load) were found by reading and not reproduced. A new FBNeo game still needs its own replay
check before its recordings are trusted. The method that finds these is the whole-savestate
comparison one frame after a fresh-process load: both Psikyo sound bugs left the RAM
identical for 6000 frames. A replay alone isn't enough either: without the PGM fix, the
4004-frame play recordings of `tests/test_pgm.py` replayed for Ketsui and Black Label and
desynced only for DoDonPachi III (frame 253), since a different carry moves the CPUs' sync
points by a few cycles, which reaches the RAM only when it changes which side of a handshake
a CPU lands on. The savestate comparison shows it on the first frame after the load.
