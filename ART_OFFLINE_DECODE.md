# Cracking the `.art` compression — historical RE runbook (corrected)

> **Status: historical.** This was the working runbook while the `.art`
> codec was being reverse-engineered from the running game (Skullgirls
> 2nd Encore, build 34085). It is kept for the runtime findings and the
> record of wrong turns; every claim below has been corrected to the final,
> validated understanding. The authoritative spec is **`ART_FORMAT.md`**
> (container, RLE codec, strips) and **`ART_ENCODING.md`** (what the decoded
> bytes mean); the working implementation is `art_sprite.py` in this
> directory. References to the one-off live-capture tooling (memory readers,
> DLL injectors, breakpoint tracers) have been removed — none of it is
> needed for offline decoding, which is fully solved.

**Goal (achieved):** read `<char>.art` / `<char>.art-pt` on disk and produce
the character's sprites with no game running. SG's custom sprite compression
had never been publicly beaten; it is now decoded byte-exactly.

---

## 1. The final answers (validated)

- **The codec is a per-plane byte RLE** — control byte selects fill vs
  literal run, with `0x7d/0x7e/0x7f` extended lengths (big-endian). Full
  spec: `ART_FORMAT.md` §2; implementation `art_sprite.rle_decode`. All
  three per-plane decoder variants in the engine share this one loop (one
  variant per plane-count/flag combination; only the one used by every
  character sprite tested has been verified).
- **The decode walk is linear.** Each plane decodes front-to-back,
  `dst = pixel_index * stride-4` (one channel of an ARGB8 scratch). The
  early "over-engineered tiled walk" port was wrong; instruction-level
  tracing of the live decoder proved byte-consumption and literal values
  match a simple linear walk exactly.
- **The decoded stream is in tiled (strip) order, not raster order.** A
  plane is a strip 16 rows tall × `occupied*16` wide (all occupied 16×16
  tiles side by side); the engine's tile-copy pass rearranges it into the
  atlas. Reshaping the linear output at the sprite width gives a streaky
  image — that's the strip layout, not a codec bug.
- **The per-sprite directory is not in the `.art` file.** The `.art` is a
  flat concatenation of plane blobs with no in-file index (exhaustive
  offset-chain and record-pattern scans found none). The directory lives in
  the **`.foit` pose shape descriptors**: `(art_off, len0, len1, len2)` plus
  the tile-grid occupancy bitmap (`FOIT_FORMAT.md` §5). Offsets chain
  (`off + len0 + len1 + len2 == next off`) and each plane self-terminates
  after `occupied*256` bytes, so plane boundaries recover exactly.
- **Two art files, one address space.** The same `art_off` is a valid
  offset in both `<char>.art` and `<char>.art-pt`; only one contains the
  real bytes for a given shape. Pick by decode-alignment
  (`art_sprite.pick_art`). The split is packing, **not** semantic.
- **The decoded bytes are an encoding, not pixels.** Plane 0 is
  vertical-DPCM luminance at half vertical resolution (tile row 0 = seed),
  plane 1 muxes palU with a 3-bit coverage code, plane 2 (palV) is verbatim.
  Expansion rules and validation: `ART_ENCODING.md`
  (`art_sprite.reconstruct_planes`).

## 2. Runtime decode model (how the game does it)

Still-useful findings about the engine's own path:

- Sprites are decoded **on demand**, the first time a not-yet-cached pose is
  shown, on a worker-pool thread (sometimes the main thread). Cached sprites
  are never re-decoded — an idle character triggers zero decode calls. (This
  is why forcing *new* moves was required to catch the decoder live.)
- The worker decompresses into a double-buffered CPU staging buffer; the
  main thread waits on it, locks the 1024×2048 fmt21 atlas, and memcpys the
  staged tiles in. The decompressor itself never touches a D3D texture.
- The engine builds an in-memory per-sprite table at load (records of
  `{offset, length, w, h}` per blob, chained contiguously) from the `.foit`
  data — confirming that the on-disk directory is the `.foit`, not the
  `.art`.
- The compressed `.art` stays resident in RAM after load (an early note
  claiming it was freed was wrong).

## 3. Corrections ledger (wrong turns, so they aren't re-trodden)

| original claim | what's actually true |
|---|---|
| "The directory points into `.art-pt`, NOT `.art`" | Same offset valid in both; pick by decode-alignment (`ART_FORMAT.md` §1) |
| "Plane channels: B = palette-U, G = palette-V" | Final naming: G = palU + coverage code, B = palV (`ART_ENCODING.md`) |
| "The codec output is wrong / values differ from the game" | The codec was right; the comparison was against a mid-pipeline buffer with a wrong walk. Linear walk + strip layout reproduce the game exactly |
| "Plane output is tile-padded, more than w*h" | A plane is exactly `occupied*256` bytes; the padding confusion came from the runtime scratch geometry |
| "Row-interleave de-swizzle (16 bands) turns the strip upright" | Superseded by the strip/occupancy-bitmap model (`ART_FORMAT.md` §3) |
| "Compressed `.art` is freed after load — can't scan live" | It stays fully resident |
| "Decoded strip bytes are displayable pixels" | They're an encoding needing DPCM/mux expansion (`ART_ENCODING.md`) |

## 4. Where the pieces live now

Everything this runbook was working toward is shipped in this directory:
`art_sprite.py` (directory lookup, `.art`/`.art-pt` pick, RLE, strip
reassembly, plane reconstruction), `art_shade.py` + `sm3.py` (exact color via
the game's own pixel shader), `foit_anim.py` (the `.foit` side). The live
game and capture tooling are no longer needed for any part of the decode.
