# The `.art` format - Skullgirls character sprite pixels

Complete description of the `.art` / `.art-pt` sprite-pixel format, reverse-
engineered from the Skullgirls 2nd Encore executable's decompiled decoder
chain (dispatcher, per-plane RLE decoder, atlas tile-copy) and validated by a
Python decoder (`art_sprite.py` in this directory) whose output matches a live-
captured GPU tile atlas byte-for-byte (Cerebella idle pose: 259/259 + 106/106
tiles exact).

Where `.foit` is a character's animation brain (see `FOIT_FORMAT.md`), `.art`
is the **pixels**. It holds no names, no timing, no directory of its own - it is
a bag of compressed sprite blobs addressed by byte offset. The addresses come
from the `.foit` pose records. Read the two together: `.foit` says "pose 225,
layer 0, is at art offset 0x... with plane lengths (l0,l1,l2)"; `.art` is where
those bytes live.

## 1. The two files, and how they're addressed

A character has **two** art archives, both from the game's `.gfs` packages:

| file | package | size (Cerebella) |
|---|---|---|
| `<char>.art`    | `characters-art.gfs`    | ~24 MB |
| `<char>.art-pt` | `characters-art-pt.gfs` | ~42 MB |

There is **no index or header** at the front of either file that a tool can use
on its own - the files are just concatenated compressed blobs. The only way in
is the `.foit` **shape descriptor** (`FOIT_FORMAT.md` §5), which gives, per
sprite layer:

```
u32 art_off      byte offset of this sprite's pixel data
u32 len0         compressed length of plane 0  (lineart / luminance)
u32 len1         compressed length of plane 1  (palU + coverage)
u32 len2         compressed length of plane 2  (palV / material)
```

The three planes are stored back-to-back: plane 0 at `art_off`, plane 1 at
`art_off + len0`, plane 2 at `art_off + len0 + len1`. Consecutive sprites chain
(`art_off + len0 + len1 + len2 == next art_off`).

### Which file? (the `.art` / `.art-pt` split)

**The same `art_off` value is valid in *both* files**, but a given sprite's real
bytes are only in one of them. The split is **not semantic** - it is a packing
decision, not "movement vs attacks." (Measured on Cerebella: `Stand` is in
`.art`, but `Crouch` and `WalkFwd_Loop` are in `.art-pt`, and `Jump` poses are
split across both.) Pick the right file by **decode-alignment**: decode plane 0
from each; the correct file is the one whose RLE stream self-terminates exactly
at `len0` after emitting `occupied*256` pixels (`art_sprite.pick_art` /
`_plane_consumed`). Never classify by file of origin.

## 2. The RLE codec

Each plane is a run-length-encoded byte stream. Decoding is a simple loop over
control bytes (validated exact - `art_sprite.rle_decode`):

```
read control byte C
    fill = C & 0x80           ; high bit: fill-run vs literal-run
    v    = C & 0x7f
    length =  v + 1                         if v < 0x7d
              next u8                        if v == 0x7d
              next u16 (big-endian)         if v == 0x7e
              next u24 (big-endian)         if v == 0x7f
    length = max(length, 1)
    if fill:    emit one following byte, `length` times
    else:       copy the next `length` bytes verbatim
repeat until `occupied*256` pixels emitted
```

Note the extended-length fields are **big-endian**, unusual in an otherwise
little-endian engine. A plane always decodes to exactly `occupied*256` bytes,
where `occupied` = the popcount of the shape's occupancy bitmap = the number of
drawn 16x16 tiles.

## 3. The decoded strip

The `occupied*256` decoded bytes of a plane are a **strip 16 rows tall by
`occupied*16` pixels wide** - all the sprite's occupied tiles laid side by side.
Tile `t`'s pixel `(x, y)` is `plane[y * (occupied*16) + t*16 + x]`. The `.foit`
occupancy bitmap maps each strip-tile back to its grid cell (which 16x16 cell of
the `cols x rows` bounding box it belongs to), so the strip re-assembles into the
upright sprite.

**The three planes are not raw pixels - they are an encoding.** Decoding the
strip and displaying it directly produces horizontal banding, because the stored
form is compressed *within* each channel:

| plane | atlas channel | what it encodes | how it expands |
|---|---|---|---|
| 0 | R | lineart + shading luminance (bg 136) | **vertical DPCM at half resolution**: tile row 0 is an absolute seed; even row `2k` = `row[2k-2] + int8(strip row 2k)`; odd rows are the floor-average of their even neighbours |
| 1 | G | palU (low 5 bits) + an anti-alias / coverage code (high 3 bits) | even rows verbatim; odd rows = `(stored_odd & 0xE0)` + average of the low-5 bits of the even neighbours |
| 2 | B | palV (material row) | verbatim, all 16 rows |

Key consequences:

- **Plane 0's odd strip rows are structurally zero** - luminance is stored at
  half vertical resolution and the runtime interpolates the missing rows.
  Treating those zeros as content is exactly the "banding" bug.
- **Row 0 of each tile is not padding** - for plane 0 it's the DPCM seed value
  (a near-constant ~136 background), for planes 1/2 it's real content.
- The 3-bit code packed into plane 1's high bits is **coverage/alpha**.

The full expansion rules, the byte-exact validation numbers, and the atlas-
channel correspondence are documented in **`ART_ENCODING.md`**; the reference
implementation is `art_sprite.py::reconstruct_planes`, which returns full-
resolution `[R, G, B]` sprite-space arrays.

## 4. What the pixels mean - the palette model

The `.art` stores **palette indices, not colors**. The three reconstructed
channels are coordinates into the game's palette system, not RGB:

- **R** = a shading/lineart luminance term,
- **G** = `palU` (the shade column) + coverage,
- **B** = `palV` (the material row).

`(palU, palV)` index a per-character palette texture (`<char>_<N>p.dds` in
`sprites.gfs`, a 16xN table - shade across, material down). The final on-screen
color is produced by the game's character **pixel shader**
(`core/shaders/TiledSprite_fp.fx`, compiled to `ps_3_0`), which does a two-level
palette lookup plus lighting, line-color, hue-shift and coverage. This is why a
naive "index the palette directly" shortcut comes out dark and flat - the shader
math can't be skipped. The viewer runs that shader on the CPU
(`sm3.py` + `art_shade.py`); swapping the one `.dds` switches between all ~30
palettes.

## 5. How the game reads it at runtime

The engine's decode path turns a sprite's three planes into RGBA pixels in its
GPU sprite atlas:

1. **Dispatch** - a per-plane dispatcher selects one of **three** codec
   variants (chosen by a flag in the decode descriptor). Only one variant - the
   one used by every character sprite tested - is decoded here (§2); the other
   two are unverified (if a blob ever fails to self-terminate, suspect them).

2. **Decode into a tiled scratch** - the RLE decoder writes each plane into
   **one channel** of a scratch buffer at **stride 4** (so the three planes
   interleave into R, G, B of an ARGB8 buffer), following a tiled walk with
   `width*15` row jumps set up by a small geometry-header routine.

3. **Copy tiles into the atlas** - a tile-copy pass moves the tiled scratch
   into the character **tile atlas** (1024 px wide, ARGB8 / format 21, 64 tiles
   per 16-row band). The half-vertical-resolution -> full-resolution expansion
   (interpolating plane 0's odd rows, de-muxing plane 1's coverage rows - §3)
   happens in this atlas-fill pass, not in the RLE decode.

4. **The atlas is a cross-frame cache.** Tiles are packed at arbitrary slots and
   persist between frames; only the current pose's tiles are freshly written.
   (This is why an offline decode matches the live atlas *except* on tile borders,
   where stale neighbours from the previous animation frame linger.)

5. **The shader samples it.** The character pixel shader reads the atlas with a
   **manual 2x2-texel bilinear** - four `texld`s per fragment. Because atlas
   slots are arbitrary and non-adjacent, the mesh's vertex data carries explicit
   **neighbour-slot pointers** (`v1.xy` = own tile slot, `v1.zw` = x-neighbour,
   `v3` = y/diagonal neighbours) so the four taps land on the spatially-correct
   texels even across the packed atlas. Then it does the palette lookup + lighting
   described in §4 and outputs the final color, with the coverage code driving
   alpha (background resolves to 0, edges get real anti-aliasing).

## 6. Offline decode summary

To turn `.art` bytes into an exact sprite, with no running game:

1. From the `.foit` pose shape (`FOIT_FORMAT.md` §5): get `cols`, `rows`, the
   occupancy `bitmap`, and `(art_off, len0, len1, len2)`.
2. Pick `.art` vs `.art-pt` by decode-alignment (`pick_art`).
3. RLE-decode the three planes (§2) -> three `occupied*256`-byte strips.
4. Reconstruct full-resolution R/G/B (§3, `reconstruct_planes`): DPCM-expand
   plane 0, de-mux plane 1, copy plane 2, interpolate the odd rows.
5. Scatter the strip tiles back to their grid cells via the bitmap.
6. Run the ported character pixel shader (§4, `art_shade.py`) against a
   `<char>_<N>p.dds` palette to get final RGBA; the shader's own output alpha is
   the coverage mask.

Reference implementation: `art_sprite.py` (container, RLE,
strip, `reconstruct_planes`) and `art_shade.py` (palette + shader color).
Companion docs: `ART_ENCODING.md` (the plane-encoding deep dive and validation),
`FOIT_FORMAT.md` (the directory + animation side).
