# Skullgirls Sprite Rendering Pipeline — historical RE notes (corrected)

> **Status: historical.** These are the reverse-engineering notes from the
> live-capture phase (Skullgirls 2nd Encore, build 34085, 32-bit, D3D9),
> kept because they document the *runtime* side of the pipeline — the render
> architecture, mesh/vertex format, and shader roles — that the format specs
> don't cover. Everything here has been corrected to match the final,
> validated understanding. The authoritative format specs are
> **`ART_FORMAT.md`** (container + codec), **`ART_ENCODING.md`** (plane
> encoding), and **`FOIT_FORMAT.md`** (animation + sprite directory); the
> working implementation is `art_sprite.py` + `art_shade.py` + `sm3.py` in
> this directory. References to the one-off live-capture tooling used during
> this phase have been removed.

---

## 1. What a character sprite is at runtime

A character frame is **not** a stored image. The game assembles it at render
time from four things:

1. **A tile-packed pixel atlas** — 1024×2048, fmt21 (D3DFMT_A8R8G8B8). This
   is what the `.art` planes decode into: palette indices, not colors, packed
   as 16×16 tiles at arbitrary slots (~11% coverage). It is a **cross-frame
   tile cache**: tiles persist between animation frames and only the current
   pose's tiles are freshly written.
2. **A per-pose mesh** — quads mapping atlas tiles to sprite positions.
   *Correction:* during this phase the mesh's on-disk source was unknown
   ("suspected `.foit`, unverified"). It is now confirmed: the mesh **is**
   the occupancy bitmap in the `.foit` shape descriptor (`FOIT_FORMAT.md`
   §5) — each set bit is one drawn 16×16 tile.
3. **A palette texture** — `<char>_<N>p.dds` from the game's `sprites.gfs`,
   a 16×N table (shade across, material down), one per player-color variant.
4. **Shaders** — a small VS 3.0 vertex shader (unpack + transform) and the
   large (~530-instruction) PS 3.0 character pixel shader
   (`core/shaders/TiledSprite_fp.fx`): two-level palette lookup, lighting,
   line color, hue shift, coverage/alpha.

### Atlas channel semantics (corrected)

The original capture notes labeled the palette channels arbitrarily and got
the final naming swapped. The validated assignment (`ART_ENCODING.md`):

| channel | content | observed range |
|---|---|---|
| **R** | lineart + shading luminance (background ≈ 136) | 0–255 |
| **G** | palU (shade column, low 5 bits) + 3-bit AA/coverage code (high bits) | 0–254 |
| **B** | palV (material row) | small ints (≈ 0–28) |

The per-channel *observations* in the original notes (one channel small ints,
one wide-range) were correct; only the U/V names were attached the wrong way
round.

---

## 2. Render architecture (from live hooking)

- The game talks to a **d3d9 wrapper device** (its vtable lives on the heap,
  not in `d3d9.dll`), which is why naive API hooking finds nothing.
- **Characters** are drawn with non-indexed `D3DPT_TRIANGLELIST` draws,
  several **sub-meshes** per character: a flat ground **shadow** plus the
  body layers. They sample the fmt21 palette-index atlas.
- **Stage, background NPCs, and UI/HUD** are drawn indexed from **DXT5**
  pages (2048×2048 class) that decode with a plain BC3 decode. Playable
  characters never use DXT5 — they need runtime palette swaps, so they stay
  paletted fmt21.
- Draw calls are issued through a deferred queue; the mesh is built in the
  update phase, not the draw path.

---

## 3. Vertex format and vertex shader

- Vertex declaration: `POSITION` = `UBYTE4` at offset 0, `TEXCOORD0` =
  `UBYTE4` at offset 4 — **stride 8**. Each `UBYTE4` encodes two packed
  `u16` values (`lo + hi*256`); the vertex shader does the unpack, sign and
  scale.
- Per quad, two byte-pairs vary (the tile extent) and two are constant (the
  tile origin).
- The VS (VS 3.0, ~70 instructions) does: unpack → model matrix (X-flip +
  translate) → view → perspective projection. Outputs clip position and the
  atlas UV.
- **Meshes, constants, and shaders must be matched per draw.** Character
  sub-meshes are upright in world Y; shadow sub-meshes lie flat in world Z.
  Emulating one with the other's model-to-world matrix collapses the render —
  this mismatch was the cause of the early "everything renders flat" bug.
- An offline SM3 interpreter written against the captured VS reproduced the
  game's on-screen geometry exactly (verified by overlaying emulated mesh
  positions on a captured frame). That interpreter grew into `sm3.py`, which
  the viewer now uses to run the *pixel* shader.

Because atlas slots are arbitrary, the vertex data also carries **explicit
neighbour-slot pointers** so the pixel shader's manual 2×2 bilinear taps can
cross tile boundaries — see `ART_ENCODING.md` ("Character PS sampling
model").

---

## 4. Color (corrected — now fully solved)

The character pixel shader samples the atlas, then does a **two-level palette
indirection** (atlas value → remap texture → palette LUT) plus multi-light
shading, line color, hue shift, and coverage-driven alpha. Two consequences,
both still true:

- A naive `color = palette[index]` shortcut comes out dark and flat — the
  shader math cannot be skipped.
- The palette LUT is the 16×N fmt21 texture bound at stage 1 (the
  `<char>_<N>p.dds` files).

*Correction:* these notes originally concluded that emulating the PS was
"impractical" and solved color **data-driven** instead — recovering a
`(palU, palV) → RGBA` table empirically by aligning decoded poses against the
authored PNGs the game ships in `Digital Art Compendium/Frame Dump/<char>/`
(pixel-perfect ground truth, still useful as a reference). That approach
worked (a LUT built from one move colored held-out moves correctly — the
palette is global per character) but left muted highlights and faint banding.
It is **superseded**: the viewer now runs the game's actual pixel shader on
the CPU (`sm3.py` + `art_shade.py`), which is exact — background alpha
resolves to 0.000 and edges get the shader's real anti-aliasing.

---

## 5. Corrections ledger (what these notes originally got wrong)

| original claim | corrected by |
|---|---|
| "The atlas is a swizzled whole image you can de-tile" | It's a packed tile cache referenced by mesh UVs; the `.foit` occupancy bitmap is the layout (`FOIT_FORMAT.md` §5) |
| "The decoded planes are the atlas R,G,B verbatim" | They are an encoding (DPCM / mux) expanded at atlas-fill time (`ART_ENCODING.md`) |
| "Row 0 of each tile is a guard row — drop it" | It's the DPCM seed row; nothing is dropped (`ART_ENCODING.md`) |
| "B = palette-U, G = palette-V" | G = palU + coverage code, B = palV (§1 above) |
| "The sprite directory points into `.art-pt`, not `.art`" | The same offset is valid in both; pick by decode-alignment; the split is packing, not semantic (`ART_FORMAT.md` §1) |
| "Mesh/frame directory on disk: unknown" | It's the `.foit` shape descriptor (`FOIT_FORMAT.md` §5) |
| "Exact color needs the impractical PS emulation; use data-driven palette recovery" | The PS is ported and exact (`sm3.py` + `art_shade.py`) |
