# `testcore`: the test core's marker list

Status: decoder written (`crates/gth-sprites/src/testcore.rs`). It runs the whole sprite path
(binding, reads, owner planes, shards) in CI.

- **Games**: `gth_testcore` with the core option `gth_testcore_sprites = "on"` (or `"after"`);
  the core and its marker list are in docs/libretro.md, "Test core".
- **Core**: `gth_testcore`, whose named-area interface offers `gth_testcore sprites` (a count
  byte, then 9 entries of x, y (i16) and width, height (u8), little-endian) and `gth_testcore
  owner plane`. Binding needs the interface and one of the list's areas.
- **Screen**: 320 x 240.

## Which list a read gives

Read timing: `BeforeFrame` with `gth_testcore_sprites = "on"`, `AfterFrame` with `"after"`.
The decoder picks it at binding from the area the core offers.

The core buffers the list after each frame (and on load, reset and `unserialize`) and draws it
in the next, as Psikyo does, so with `on` a read between frames of `gth_testcore sprites` gives
the list the next frame draws. With `after` the core draws the same, but offers instead
`gth_testcore drawn sprites` (same layout), the list the last drawn frame drew, so the
after-frame path (`SpriteStream::after_frame`, the exporter's alignment) runs in CI too.

## Fields

`code` is the marker's index, `cols` and `rows` are 1, and the other fields are 0.

## Owner plane

`gth_testcore owner plane`: 0 for the background, 1 + its index for a marker, `square` 0xFF00
and `buttons` 0xFF01 (a held button's cell) standing in for tilemap layers. Like Psikyo's, the
core offers it only once its `owner plane` control is on.

## Tests

`crates/gth-record/tests/testcore.rs` checks that a shard of the same play holds the same
lists and owner planes with `on` and `after`, and that a direct after-frame read is the
frame's own list. `tests/test_shards.py` runs the coverage check (docs/recording-format.md,
"Sprite labels") in both modes, with the sprite pixels from the owner plane and from the
frames with and without the markers (the same play with the option `off`): the sample's own
list covers them all, a neighbour's 13%.
