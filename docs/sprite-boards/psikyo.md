# `psikyo`: Psikyo's 68EC020 boards

Status: decoder written (`crates/gth-sprites/src/psikyo.rs`). The format the records go into
is docs/recording-format.md, "Sprite labels".

- **Games**: `gunbird`, `s1945` (and the other sets of FBNeo's `psikyo.cpp`).
- **Core**: our FBNeo fork (docs/cores.md, "Forks"), which gives the driver's sprite-list
  buffers unique area names: `Psikyo sprite lists` (two buffers of 0x400 32-byte
  `PsikyoSprite` entries), `Psikyo sprite list index` (`nFrame`) and `Psikyo sprite list ends`
  (each buffer's last entry per priority level). Binding needs the named-area interface
  (docs/libretro.md, "Named areas") and all three areas.
- **Screen**: 320 x 224 (`DrvInit`). FBNeo's vertical mode would rotate the frame, so binding
  refuses a core that draws another size.

## Which list a read gives

Read timing: `BeforeFrame`.

At each vblank the driver draws buffer `nFrame ^ 1`, then `PsikyoSpriteBuffer` flips `nFrame`
and fills buffer `nFrame` from sprite RAM. So between frames, buffer `nFrame ^ 1` (filled the
frame before) is the list the next frame draws, which is what the decoder reads. The lists,
the index and the ends are in savestates (our fork), so the same holds right after a load.
Entries `0..=last` of the buffer are its sprites in list order, `last` being the highest
level's end.

## Fields

| Field | Psikyo |
|---|---|
| `code` | The 17-bit tile LUT index of the first tile. |
| `palette` | 0-31. |
| `cols`, `rows` | 1-8 tiles of 16 pixels. |
| `priority` | 0-3, FBNeo's layer order. |

A sprite of `cols` x `rows` 16-pixel tiles is `16 * cols` wide, or with zoom `z = xzoom` it
starts `(cols * z + 3) / 4` pixels right of `x` and is `cols * (32 - z) / 2` wide (likewise
down), as FBNeo's `PsikyoSpriteRender` draws it. Zoom on either axis sets `ZOOMED`.

## Owner plane

Our fork's `Psikyo owner plane` area (docs/cores.md, "Forks", `59f8620`) is the board's owner
plane for sprite masks (docs/recording-format.md, "Sprite masks"): `PLOTPIXEL` writes the
owner code beside each colour write. Codes: 0 where only the backdrop clear reached, 1 + the
entry's index for a sprite, `tilemap0` 0xFF00 and `tilemap1` 0xFF01 for the tilemap layers.
The renderers keep it only on request, since it costs each drawn frame about 15 us on an M4:
binding with masks turns on the core's `owner plane` control (docs/libretro.md, "Controls").
Builds from before that control keep it always, and both bind.

On two 7,200-frame random-play captures of Gunbird, 8.7% of the listed sprites with the
visible flag show no pixel (`visible_px` 0), and no sprite without it shows one. A one-off
measurement on the frames labelled by hand for the research repo's sprite-grouping experiment
(experiments/2026-11-27-sprite-grouping; each sprite's first label against `visible_px` of the
same list entry, its capture replayed and exported with masks; 2,516 sprites): 6.6% of
Gunbird's and 30.3% of Strikers 1945's sprites show no pixel, while the labels mark 44% and
39% as showing nothing. Of the marked sprites 45% have no pixel and 48% more than 16, such as
large boss and title-screen sprites and opaque black panels. A mark there means nothing the
eye takes for an object, not no pixel, so the two aren't interchangeable.

## Tests

`tests/test_psikyo.py` checks both games' lists against the drawn frames, frame-exactly, and
their owner planes against the frames' colours, the palette and the sprites' boxes. Its
coverage test runs the coverage check (docs/recording-format.md, "Sprite labels") on Gunbird's
owner planes: every sprite pixel of a 2,400-frame random-play capture lies in its own list's
boxes, while the list an after-frame read would give covers 98.4% (a frame earlier, 98.4%).
Psikyo's sprites move little in a frame, so the margin is small but exact.
