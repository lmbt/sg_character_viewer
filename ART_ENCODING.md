# .art Plane Encoding — the full spec (2026-07-22)

Authoritative description of what the three RLE planes in `<char>.art` /
`<char>.art-pt` actually store, reverse-engineered from the game's decompiled
decoder chain (per-plane dispatcher, RLE decoder, atlas tile-copy),
the atlas-fill and character pixel shaders, and **byte-exact tile
correspondence against a live-captured tile atlas** (Cerebella idle pose 4:
259/259 L0 + 106/106 L1 tiles matched exactly via the B channel).

This supersedes the "planes are the atlas R,G,B channels verbatim" model in
`SPRITE_PIPELINE.md`/`ART_OFFLINE_DECODE.md` (kept in this directory as
corrected historical notes), and the "row 0 is a guard row —
drop it" workaround. Neither was right: the planes are an **encoding** the
game expands while building its tile atlas. Decoding them as raw bitmaps is
what produced the horizontal banding.

## Container layout (unchanged, validated)

Per shape (`.foit` pose record): 16×16-px tile grid `cols×rows`, LSB-first
row-major occupancy bitmap, directory `(art_off, len0, len1, len2)`. Three RLE
planes decode to exactly `occupied*256` bytes each; strip order = 16 rows tall
× `occupied*16` wide, tile `t` at columns `t*16..t*16+15`. RLE codec: control
byte `C`; `fill = C & 0x80`, `v = C & 0x7f`; `v<0x7d → len=v+1`; `0x7d`=u8,
`0x7e`=u16be, `0x7f`=u24be extended lengths; fill repeats one byte, literal
copies `len`.

## Plane semantics (the new part)

The runtime atlas is 1024px wide, ARGB8 (fmt 21), 64 tiles per 16-row band,
tiles packed at arbitrary slots (it is a cross-frame tile **cache** — stale
tiles from previous frames persist outside the current pose's slots).

| atlas channel | stored as | reconstruction |
|---|---|---|
| **B** = palV (material row, small ints) | plane2, verbatim | copy all 16 rows |
| **R** = lineart + shading luminance (bg 136) | plane0, **vertical DPCM at half res** | tile row 0 = absolute seed (the old "guard row"); even row `2k` = `row[2k-2] + int8(plane0 strip row 2k)`; odd rows = floor-average of the even neighbours |
| **G** = palU (low 5 bits) + AA/coverage code (high 3 bits) | plane1, **multiplexed** | even rows verbatim from plane1's even strip rows; odd rows = `(plane1_odd & 0xE0)` (the 3-bit code) `+ avg(low 5 bits of even neighbours)` |

Key facts:

- **plane0's odd strip rows are structurally zero** — lineart/luminance is
  stored at half vertical resolution. The runtime interpolates the odd rows.
- The old "guard row" (strip row 0, constant ~136 for plane0) is the **DPCM
  seed**, not padding. For plane1/plane2 row 0 is real content.
- The 3-bit code in G's high bits is **coverage/alpha**: the shadow pass
  (`ps1-3`, 64 instr, identical ×3) thresholds it; the character PS decodes it
  as `floor(G*8)/7` (`c37.z = 1/7`).
- Validation vs capture after reconstruction: B 100.0% exact, R 93% (mae
  1.04), G 86% (mae 5.1) — residual mismatches sit on tile borders and come
  from atlas cache staleness (neighbouring tiles written by the previous
  animation frame), not from these rules.

Implementation: `art_sprite.py::reconstruct_planes` (returns
full-res `[R,G,B]` sprite-space arrays). `art_shade.py::Shader.color`
feeds the reconstruction to the ported character PS and uses the
**shader's own output alpha** as coverage (background resolves to exactly 0.000,
edges get real AA) — no heuristic mask, no guard-row dropping.
(Structural overview: `ART_FORMAT.md`.)

## Character PS sampling model

The character pixel shader (~530 instr; the exact count differs by a few
instructions between the live-captured build and a local d3dcompiler build)
samples the atlas with a **manual
2×2-texel bilinear**: 4 `texld`s per fragment at `(+0.5, ×16, /1024, /2048)`
tile arithmetic. Because atlas slots are arbitrary, cross-tile taps can't rely
on adjacency — the vertex data carries explicit neighbour pointers:
`v1.xy` = own tile's atlas slot, `v1.zw` = sprite-space x-neighbour's slot,
`v3.xy/.zw` = y/diagonal neighbour slots (verified empirically by running the
ported PS over a captured draw with a coordinate-logging sampler: taps at
`(x±.5, y±.5)`, wrapping into tile 49's slot at the band edge).

## Two art files

The `.foit` directory offset is the same numeric value in both `<char>.art`
and `<char>.art-pt`; only one decodes cleanly per shape (first plane
self-terminates at `len0` — `art_sprite.pick_art`). **The split is not
semantic**: measured (Cerebella) Stand lives in `.art` but Crouch and
WalkFwd_Loop live in `.art-pt`, and Jump poses span both. Treat it purely as
packing; never classify moves by file of origin.

## Decoder chain (from the decompiled binary, for reference)

- A per-plane **dispatcher** selects one of 3 codec variants by a flag in the
  decode descriptor; only the variant used by every character sprite tested
  has been decoded (the two alternates are *undecoded* — if a blob refuses to
  self-terminate, suspect them).
- The **RLE decoder** writes one channel at stride 4 into a tiled scratch with
  `width*15` row-jumps (geometry from a small header routine).
- A **tile-copy pass** moves the scratch into the atlas (a pure memcpy walk).
  The half-vertical-resolution → full-resolution expansion of plane 0's rows
  (and the de-mux of plane 1's odd rows) happens in the *atlas-fill* pass,
  not in this tile copy.
