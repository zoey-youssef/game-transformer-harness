# Uploading recordings to the Mac (`gth receive`)

Recordings made by the Android app (docs/android.md) are uploaded over the home LAN to a
receiver on the Mac, `gth receive`, which replays each one on the pinned desktop core before
it counts. A recording that replays with no desync is `verified` and may feed
`gth export-shards`; only then does the phone delete its copy.

**State of this document.** The protocol below is the contract between the upload
clients, the app's (`android/.../upload/`) and the TV player's (`crates/gth-tv`, docs/tv.md,
"Upload"), and the receiver (`python/gtharness/receive/`). "The phone" below is either, unless
it says otherwise; the TV player never deletes its copy. Its names,
sizes, patterns and wire types exist as code on both sides, with shared test vectors; the
recording's names and directory-name rule come from Rust (`gth_record`). Both
are implemented and tested on the host and in CI; an upload from a phone has not yet run
(docs/android.md, "Device checklist").

## Security model

The receiver takes files from the network and then runs an emulator on them, so:

- **Who may connect.** It binds the LAN interface's address only, never `0.0.0.0`, and
  refuses any peer that isn't private (RFC 1918), link-local, unique-local or loopback
  (`is_lan_peer`), before looking at anything else.
- **Who is trusted.** Every request carries `Authorization: Bearer <token>`, 32 random
  bytes shared once over USB (below), compared in constant time.
- **Confidentiality.** HTTPS with a self-signed certificate. The phone pins the
  certificate's SHA-256 and trusts nothing else: not the system's authorities, not the host
  name, not what mDNS answers. Recordings hold start states derived from ROMs, which must
  not be shared (docs/roms.md), even on the home LAN.
- **Nothing from the client names a path or a core.** The key, the file names and the
  directory name are checked against fixed patterns, and the game must be one the repo has.
  The uploaded `game.toml` is client data like the rest, and it names files (content,
  parents, BIOS) and a core. It is parsed (under the file's size cap, as the commit's checks
  already do; any error is a mismatch) and compared, field by field, with the checkout's
  `games/<id>/game.toml` (`game_config_matches`, under Statuses): a recording that doesn't
  match is stored but never replayed (`unverifiable`). A replay takes the content and BIOS
  from this machine as the checkout's file names them, and the core from `cores.lock`. What
  the replay reads of the recording's own `game.toml` (settle frames, core options, the
  content's parents, RAM variables) is then the checkout's, except the RAM variables, which
  may differ and only read the core's memory, bounds-checked. Every destination is resolved
  and checked to lie under the inbox, and nothing is ever overwritten.
- **Sizes are capped** before a byte is read: a request with a body must give its
  `Content-Length` (chunked bodies are refused), which is checked against the file's cap
  (`MAX_FILE_BYTES`) or the commit's (`MAX_COMMIT_BYTES`), and no more than that is read.
  Decompression is capped when a recording is opened (docs/recording-format.md), and a
  recording of more than `MAX_FRAMES` frames is refused before any replay.

## Pairing

Once, with the phone on USB:

```sh
gth receive pair --adb
```

makes (or reuses) the receiver's certificate and token in its credentials directory
(`--credentials-dir`, default `<config dir>/receiver/`) and writes `pairing.json` into the
app's files (`adb shell run-as io.github.zoeyyoussef.gth`, which needs a debug build), then
reads it back to check it. `<config dir>` is the user
config file's directory (`GTH_CONFIG`'s, else `~/.config/gtharness`; docs/roms.md). The
certificate is an EC P-256 key self-signed for 100 years, since the phone pins it rather
than trusting its dates. The key, certificate and token are files with `0600` permissions
in a `0700` directory, made once and reused, so pairing again (a new phone, a reinstalled
app) keeps an already paired phone working; delete the directory to revoke them. They, not the
address, are what the phone knows the receiver by. `--host`
sets the fallback address (default: the LAN interface's, the one `serve` binds) and
`--port` the port. Without `--adb` or `--file` nothing is sent; the certificate's
fingerprint is always printed. The pairing:

```json
{
  "version": 1,
  "host": "192.168.1.20",
  "port": 47873,
  "token": "<64 hex digits: 32 random bytes>",
  "cert_sha256": "<64 hex digits: SHA-256 of the certificate in DER>",
  "name": "<the Mac's name, shown in the app's Settings>"
}
```

**The TV player** (docs/tv.md, "Upload") takes the same pairing as a file:
`gth receive pair --file ~/pairing.json`. Only its owner can read the file, and it holds the
token: keep it out of a checkout, copy it over ssh, never through the repo or a chat, and delete
the Mac's copy. Deleting the receiver's directory
revokes the phone and the TV player alike, since they share the token.

The token is never printed or logged on either side. After pairing, the phone finds the Mac
by mDNS (`_gthrec._tcp`, advertised with `dns-sd -R` on macOS, TXT `v=1`), falling back to
`host` and `port`. A discovered address is only a hint: a host that can't present the
pinned certificate is not the Mac.

## Requests

Base `https://<host>:<port>/v1`. Bodies and responses are JSON (`application/json`) except
a file's bytes. Every request is safe to repeat.

A recording's **key** is the SHA-256 of its manifest's lines, 64 lowercase hex digits: the
ASCII bytes `<name> <sha256>\n` for each of the five files in upload order (below), each
`<sha256>` the file's SHA-256 in lowercase hex, and nothing else. It covers every file's
bytes (`meta.toml` alone wouldn't: it holds no hash of `inputs.bin` or `checks.bin`), so a
key names exactly one complete recording. The phone computes it before uploading anything.

| Request | Body | Success |
|---|---|---|
| `GET /recordings/{key}` | none | `200` and a status (below). A key never seen is `uploading` with all five files missing |
| `PUT /recordings/{key}/files/{name}` | the file's bytes, with `Content-Length` and `X-Sha256: <hex of the body>` | `200 {"stored": true}`. The same content again changes nothing, also once the key is committed |
| `POST /recordings/{key}/commit` | `{"dir_name": "<name>.gthrec", "files": {"<name>": "<sha256>", ...all five}}`, with `Content-Length` | `200` and a status. Committing again with the same `dir_name` returns the current status, also after the receiver restarted |

`{name}` is one of `game.toml`, `start.state`, `inputs.bin`, `checks.bin`, `meta.toml`,
uploaded in that order. A commit with files still missing answers `uploading` with
`missing_files`, as a `GET` would.

A commit checks, in order: that the key is the manifest's (`key-mismatch`); that every file
is staged (else `uploading`) with the manifest's hash (`bad-recording`); that `meta.toml`
parses, claims at most 1,000,000 frames, names a game the checkout has
(`bad-recording`) and names parents and clips that pass the `dir_name` pattern
(`bad-dir-name`); that the
recording opens with every check of docs/recording-format.md and its decompression caps
(`bad-recording`); and that no recording has the `dir_name` yet (`name-taken`).

### Statuses

```json
{"status": "uploading", "missing_files": ["inputs.bin", "meta.toml"]}
{"status": "stored", "game_config_matches": true}
{"status": "verifying", "game_config_matches": true}
{"status": "verified", "game_config_matches": true}
{"status": "desynced", "frame": 1234, "detail": "frame hash differs", "game_config_matches": true}
{"status": "unverifiable", "reason": "no ROM for gunhed in ~/roms", "game_config_matches": true}
```

| Status | Means | The phone |
|---|---|---|
| `uploading` | Not all files are there | PUTs `missing_files`, then commits |
| `stored` | Committed, waiting for its verify | asks again later |
| `verifying` | Being replayed | asks again later |
| `verified` | Replayed with no desync | **deletes its copy** |
| `desynced` | The replay differed at `frame` | keeps its copy; shows the detail |
| `unverifiable` | Couldn't be replayed here (`reason`) | keeps its copy; shows the reason |

`game_config_matches` (from commit on) says whether the uploaded `game.toml` matches the
repo's `games/<id>/game.toml`, compared again at each verify: both parse, and every
top-level field is equal except `ram`, `reward` and `episode`. Those are rules computed from
RAM after the fact, tuned as a game is worked on; the replay drives the core with the
recorded inputs alone (a continue script's frames are in `inputs.bin`) and checks the RAM
variables the recording was made with, so they can't change its outcome. Every other field
must be equal: the core, `settle_frames`, `core_options`, content and BIOS, which the replay
loads the core with, and the buttons, reset, orientation, crop, `sprite_hw` and Atari
action set, which the replay doesn't read but which define the game a recording is of. The
two lists are `GAME_CONFIG_COMPARED` and `GAME_CONFIG_IGNORED` in
`python/gtharness/receive/inbox.py`; a test fails when a `GameConfig` field is in neither.
`false` means the app's bundled game list and the Mac's checkout differ in one of the
compared fields: the recording is stored and reported `unverifiable` until they agree
(security model above). The key's record and each receipt also keep
`game_config_identical`, whether the file is byte for byte the canonical form
(`GameConfig.to_toml()`, what a recorder writes) of the checkout's, so drift in the ignored
fields stays visible; the phone isn't sent it. Matching is about replay only: a verified
recording keeps its own `game.toml`, and `gth export-shards` labels it from that (its RAM
variables, continue-script frames), not from the checkout's. A recording made before a game
had today's RAM rules gives shards without the newer RAM columns, so reward and score code
that needs them skips or refuses it; `game_config_identical: false` flags such recordings. Recordings are
replayed one at a time, oldest commit first, each in a process of its own that is stopped
(`unverifiable`) if it runs past a minute plus ten seconds per minute of game time. That
allows replay at 6x realtime; the slowest game measured, `ddp3` on the pinned FBNeo,
replays at about 21x on an M4 Mac under load.
`unverifiable` recordings are tried again each time the receiver starts, so a status can
still change from it. A status the client doesn't know is not
final: it asks again later.

**Requests for one recording may overlap** (the phone repeats a request whose answer it
lost while the first is still being handled). The receiver handles commits one at a time
and replaces a key's record whole, so a repeated commit answers the status of the first
and never a refusal, and of two recordings claiming one `dir_name` exactly one is stored.

**A committed key stays known.** The receiver writes the key's record to disk before it
moves the files, so after a restart (the Mac slept, the process was killed) a `GET` for a
committed key still answers `stored` or later, never `uploading`, and recordings that were
waiting for their verify are queued again. `verified` is answered only once the recording
is in `verified/` (or `practice/`): a move that a crash interrupted is finished first.

### Refusals

A refused request answers `{"error": "<for a person>", "code": "<slug>"}`. The refusals
about a recording (400, 409, 411, 413, 422) are final for it: a retry would be refused again,
and the app shows it. 401, 403 and 404 say nothing about the recording (a wrong token, the
wrong network, a receiver of another version): they block every upload until the pairing,
network or receiver changes, and the app retries later. `5xx` and a failed connection are
retried.

The receiver reads a refused request's body to its end before answering (up to the file's
cap for one of the five files, the commit's otherwise), so a client that sends the whole
body first still gets the answer, except where reading it is the problem: a peer off the LAN
(403), no usable `Content-Length` (411), or one over the cap (413). Those bodies are never
read as a request, and the connection closes after the answer (`Connection: close`). Every
connection closes lingering: the receiver ends its sending side, then discards what the
client still sends (at most 1 MiB, for at most 2 s) until the client closes, since a close
with unread bytes would make TCP send a reset that can destroy the answer before the client
reads it.

| Status | `code` | When |
|---|---|---|
| 400 | `bad-key` | the key isn't 64 lowercase hex digits |
| 400 | `bad-file-name` | not one of the five names |
| 400 | `bad-hash` | the body's SHA-256 isn't `X-Sha256` |
| 400 | `bad-manifest` | the commit body isn't `{dir_name, files}` with exactly the five files and hex hashes |
| 401 | `unauthorized` | a missing or wrong token |
| 403 | `forbidden-peer` | the peer isn't on the LAN |
| 404 | `not-found` | no such request (method and path) |
| 409 | `conflict` | different content for a file already uploaded or committed under this key, or a commit of a committed key under another `dir_name` |
| 409 | `name-taken` | a recording with another key already has this `dir_name` |
| 411 | `length-required` | a PUT or commit without `Content-Length` (chunked bodies included) |
| 413 | `too-large` | `Content-Length` over the file's cap, or over the commit's |
| 422 | `bad-dir-name` | `dir_name` (or a parent or clip name inside `meta.toml`) fails the pattern |
| 422 | `key-mismatch` | the key isn't the SHA-256 of the manifest's lines |
| 422 | `bad-recording` | a file's hash differs from the manifest, the recording doesn't open, has too many frames or names an unknown game |
| 500 | `internal` | the receiver failed (logged on the Mac); retried |

**`dir_name`** is kept as the phone names it, because rewind clips name their parent by
directory name (`[branch] parent`, `[[rewind]] clip`). It must be one plain path component
ending in the recording suffix, by the rule of `gth_record::is_recording_dir_name`
(`crates/gth-record/src/files.rs` states it, with `RECORDING_SUFFIX` and
`MAX_DIR_NAME_BYTES`), which the receiver calls through `_native`; the five file names are
`gth_record::RECORDING_FILES`, in upload order.

### Caps

| File | Largest PUT |
|---|---|
| `meta.toml` | 64 KiB |
| `game.toml` | 256 KiB |
| `inputs.bin` | 16 MiB |
| `start.state`, `checks.bin` | 64 MiB |
| the commit body | 16 KiB |

A recording of more than 1,000,000 frames is refused (a phone recording is split every 5
minutes, about 18,000 frames).

### Test vectors

The file list, the directory-name rule (suffix, byte limit, valid and invalid names) and the
protocol version and service type are in one file,
`android/app/src/test/resources/upload/protocol-vectors.json`, which three tests read: Rust's
(`crates/gth-record/tests/vectors.rs`, against `gth_record`, the one source of the names), the
app's (`ProtocolVectorsTest.kt`, against `Protocol.kt`'s copies) and the receiver's
(`tests/receive/test_protocol.py`). Change a name in Rust and the vectors, and the app's test fails
until `Protocol.kt` follows.

Both sides also test these (`tests/receive/test_protocol.py`, `ProtocolTest.kt`):

- a recording whose five files all have the SHA-256 of no bytes
  (`e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`) has the key
  `5ac6fd4c0fefbf2e55f03e007355e4f25ba09bcfeaa5956d46d817c01d7552ed`;
- the app's test recording (`android/app/src/test/resources/upload/`, file hashes
  `0fc0cd6d…`, `826d5882…`, `8a3865ec…`, `25581aaf…`, `e9a8a018…` in upload order) has the key
  `900989b535d7b6759dfcdfe3edf614c5461f54050bcd4b0bb5104ae697e77476`;
- `ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad` (the SHA-256 of `abc`)
  is a key; its uppercase form is not.

### Testing the join

The vectors above keep the two sides' constants equal; the join test checks that they
actually talk. `scripts/upload-join.sh` (CI's `upload-join` job, on every push) starts the
real receiver on loopback (`tests/upload_join.py`: a fresh test-core recording, the pairing
from `receive.pair`, `receive.serve` with a cores lock pinning the test core) and runs
`UploadJoinTest.kt` on the JVM: `UploadWorker.step` over `HttpsUploadClient`, with the
`pairing.json` the receiver wrote, pass after pass until the receiver answers `verified`, then
the phone's deletion. Only WorkManager and mDNS discovery are left out (the address is the
pairing's). Outside the script the Kotlin test skips; the script fails unless the test's JUnit
report shows it ran and passed, so a skip can't pass for a join. Locally, with the Python env
and JDK 21:

```sh
JAVA_HOME=$(/usr/libexec/java_home -v 21) scripts/upload-join.sh -Pgth.native=skip
```

`scripts/upload-join.sh --tv` does the same with the TV player's client (docs/tv.md, "Upload";
`crates/gth-tv/tests/upload.rs`), in tv.yml's `upload-join` job: a run and a practice try are
sent until both are verified and filed, and a receiver with another certificate gets nothing. It
needs the Python env only.

A field renamed on one side only (say the commit's `dir_name`, with the Kotlin tests updated
to match) passes every Kotlin unit test and fails this one (`bad-manifest`).

## Files on the Mac

Under `--inbox`:

| Path | Holds |
|---|---|
| `.staging/<key>/<name>` | an upload in progress |
| `.staging/.partial/` | PUT bodies being received, renamed into place once whole and checked |
| `keys/<key>.json` | the key's record, written at commit before the files move: `dir_name`, `game_id`, `practice`, `game_config_matches`, `game_config_identical`, the manifest's `files`, the commit time, then the outcome |
| `received/<dir_name>/` | committed, waiting for or in its verify, and `unverifiable` ones |
| `verified/<game_id>/<dir_name>/` | replayed with no desync: what `gth export-shards` reads |
| `practice/<game_id>/<dir_name>/` | the same for practice tries (`[practice]`, docs/recording-format.md, "Practice"): apart, since `verified/` holds whole runs for training |
| `desynced/<dir_name>/` | kept for the investigation; the frame and detail are in its record and receipt |
| `receipts.jsonl` | one JSON line per outcome (a log; `keys/` is what the receiver reads) |

A record is only ever replaced whole (a temporary file, fsync, rename, directory fsync), and
every rename of a staged file or recording directory is followed by syncing both directories. A
commit writes the record, then renames `.staging/<key>` to `received/<dir_name>`; a verify
writes the outcome, then moves the directory. A crash between the two is finished by the
next request for the key or the next start, so the record is the truth.

A verify replays the recording in a spawned process (one core per process), with:

- the core `cores.lock` pins, loaded from `<data dir>/cores/` and checked against the
  pinned hash;
- the content, found as `gth` finds it (`--rom-dir`, `GTH_ROM_DIR` or the user config);
- the BIOS from `<data dir>/system/`.

Each comes from this machine, never from the upload. When one is missing, or the uploaded
`game.toml` doesn't match, the outcome is `unverifiable` with the reason, and the recording stays
in `received/` to be tried again at the next start.

## Running the receiver

```sh
gth receive serve --inbox ~/gth-inbox --data-dir data [--rom-dir ~/roms] [--port 47873] [--bind ADDR] \
    [--credentials-dir DIR] [--games-dir DIR] [--lock FILE]
```

It serves HTTPS on the LAN interface's address (`--bind` picks another; `0.0.0.0` and `::`
are refused) and prints the address and the certificate's fingerprint. On macOS it
advertises itself over mDNS with `dns-sd -R`. It verifies what the last run left waiting
before new uploads. It needs `gth receive pair` first, and `gth cores fetch data` for the
cores (docs/cores.md). Exit status: 0 on Ctrl-C or SIGTERM, 2 on a usage or config error.

- **macOS firewall.** The first time it listens, macOS asks whether Python may accept
  incoming connections: allow it, or the phone can't connect.
- **Running at login** (optional): a LaunchAgent in
  `~/Library/LaunchAgents/io.github.zoeyyoussef.gth.receive.plist`, loaded with
  `launchctl bootstrap gui/$(id -u) <plist>`. Replace the `/ABSOLUTE/PATH/TO` paths:

  ```xml
  <?xml version="1.0" encoding="UTF-8"?>
  <!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
  <plist version="1.0">
  <dict>
    <key>Label</key><string>io.github.zoeyyoussef.gth.receive</string>
    <key>ProgramArguments</key>
    <array>
      <string>/ABSOLUTE/PATH/TO/checkout/.venv/bin/gth</string>
      <string>receive</string><string>serve</string>
      <string>--inbox</string><string>/ABSOLUTE/PATH/TO/inbox</string>
      <string>--data-dir</string><string>/ABSOLUTE/PATH/TO/checkout/data</string>
    </array>
    <key>RunAtLoad</key><true/>
    <key>KeepAlive</key><true/>
    <key>StandardErrorPath</key><string>/ABSOLUTE/PATH/TO/inbox/receive.log</string>
  </dict>
  </plist>
  ```

- **Other OSes.** The receiver runs, but advertises nothing over mDNS: the phone uses the
  host and port it was paired with.
- **In a Linux container.** Give every path as an option (`--credentials-dir`, `--games-dir`
  and `--lock` too), and nothing is read from a home directory. The container must see the
  peers' own addresses: use the host's network or give it an address on the LAN, never
  Docker's default bridge with a published port. Behind that, a connection can appear to come
  from the bridge's own private address wherever it started, and the check for LAN peers
  ("Security model") would let every one through, leaving the token as the only lock.
- **A `desynced` recording** is in `desynced/<dir_name>/`, with its first bad frame and the
  detail in `keys/<key>.json` and `receipts.jsonl`. It is never exported, and the phone
  keeps its copy. It usually means the app's core build or core options differ from the
  Mac's in a way that changes emulation: compare `[core]` in its `meta.toml` with
  `cores.lock`, and step through the frames before the desync with
  `gtharness.record.Replayer` (`run_to`, `native_frame`, `memory`).
- **An `unverifiable` recording** says why in its status. Fetch the core, add the ROM or
  BIOS, or update the app or the checkout so their `game.toml` files agree, then restart the
  receiver, which tries it again.
- **`recorded with core ..., replayed with ...`**: the recording was made on another build of
  the core than this checkout's `cores.lock` pins, usually because the pin moved (docs/cores.md,
  "Bumping a pin"). If the app is the newer one, update the checkout. If the recording is the
  older one, updating anything only helps later recordings: this one needs the build it was made
  with. Stop the receiver, then run `gth receive serve` once with the same `--inbox` from a
  second checkout, at the last commit whose `cores.lock` pins that build (`[core]` in the
  recording's `meta.toml` names it; the last, so the `game.toml` files agree too), with a
  `--data-dir` of its own that has that checkout's cores (`gth cores fetch`) and the BIOS files.
  At its start it tries every `unverifiable` recording in the inbox again, and the phone can
  upload what it still holds. Then start the usual receiver again: what was verified stays
  verified.

## Client

The app's side, in `android/.../upload/` (docs/android.md, "Upload", for where it sits in
the app). `UploadWorker.kt`'s class comment lists one pass's steps.

**The queue.** Every finished recording and every rewind clip is enqueued as WorkManager
work unique to its directory name (`upload:<name>`), so enqueuing twice is harmless. The
recordings directory is the queue's truth: a recording is queued while its complete
directory exists. When the app starts it finishes what a killed pass left and enqueues every
recording without a final status again, including `unverifiable` ones (the Mac retries those
whenever its receiver starts, after a ROM was added, say).

**When it runs.** Only on an unmetered network, with exponential backoff from 30 s. A
connection that fails, a 5xx, a response that isn't a status, or a status this build doesn't
know is a retry. `stored` and `verifying` are retries too: the worker asks again later. A
refusal of the phone rather than the recording (`401`, `403`, `404`: a token rotated by
pairing again, a phone off the LAN, a receiver without this API) is retried as well, and Home
and Settings say why while a recording waits, until the Mac accepts a request again. The
phone notes which pairing was refused: when Home shows after `gth receive pair` replaced it,
the waiting work restarts at once instead of after its backoff. Any other 4xx is final for that
recording (`refused`): the worker stops asking until the user presses "Retry uploads now" in
Settings. Passes that overlap (a retry, "Retry uploads now") need nothing special: the Mac
answers the same PUT again with `200`, also after commit, and a repeated commit with the
current status. A `409` means the Mac holds other content under the key: refused.

**One pass.** Hash the five files (streamed), compute the key, `GET` the status. On
`uploading`, `PUT` each file in `missing_files` in upload order, then `POST` the commit.
Every step can be repeated after a kill, so a pass resumes where the Mac's `missing_files`
say. A `missing_files` entry that isn't one of the five names is a refusal: the phone never
sends anything else. On `verified` the phone deletes its copy; `desynced` and
`unverifiable` keep it, with the Mac's detail.

**Finding the Mac.** Each pass tries, in order, until one completes a TLS handshake with the
pinned certificate: the addresses advertising `_gthrec._tcp` with `v=1` (an NsdManager
browse of 2 s in all, then up to 2 s to resolve each of at most four services, IPv4 only),
the address that last accepted a request, and the pairing's own address.
A refused connection or another certificate moves on to the next address; the token is sent
only after the pinned handshake. The pin is the whole identity: the certificate's host name
and validity dates are not checked.

**What the player sees.** Home shows the counts (waiting, on the Mac being verified,
verified, desynced, unverifiable, and refused if any) and, when some recordings weren't
verified, a button listing each with its status and the Mac's detail, and why the Mac refuses
the phone if it does. Settings shows the same, when the Mac last accepted a request, "Retry
uploads now" (re-enqueues everything not running, refused ones too, restarting the backoff),
and one button per problem status to delete those recordings after a confirmation.

**State on the phone.** Beside the recordings, never in WorkManager's data:
`<name>.gthrec.upload` is the status the worker last saw for that recording (status,
detail, time), and `uploads.json` holds the number of recordings verified so far, the
address and time of the Mac's last accepted request, and why it refuses the phone, if it
does.
