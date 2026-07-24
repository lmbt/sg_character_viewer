# sg_re_tools — Skullgirls `.foit` / `.art` modding toolchain

Decompile, edit, and recompile Skullgirls' character animation (`.foit`) and
sprite-pixel (`.art` / `.art-pt`) data, then repackage it into the game's
`.gfs` archives — including a route past the signed `characters-foits`
package with no executable patch. Companion to the format docs one directory
up (`FOIT_FORMAT.md`, `ART_FORMAT.md`, `ART_ENCODING.md`).

The core format tools, all pure Python (stdlib + numpy + Pillow for the art
side); the roster/packaging tools (`newchar.py`, `gbsc.py`, `arenapatch.py`,
`salpatch.py`) are covered in `MODDING.md` / `ROSTER_SCALING.md`:

| script | does |
|---|---|
| `foitc.py`  | `.foit` ⇄ editable JSON (byte-exact) — frame data, hitboxes, timing, transitions; property tags & refs by **name** |
| `foithash.py` | the `.foit` name-hash vocabulary — djb2-xor `name ⇄ hash` (`extra` tags, `next` IDs, code-36 refs) |
| `foitfx.py` | read the per-cel behaviour bytecode — spawns / named refs / slot-code histogram |
| `artc.py`   | `.art`/`.art-pt` ⇄ editable PNGs (lossless) — sprite pixels |
| `attrspawn.py` | parse/edit the `48c3f0` spawn lists inside a cel `attr` blob (library) |
| `lovebeam.py` | cross-character entity transplant, worked example (see `LOVEBEAM.md`) |
| `gfs.py`    | `.gfs` archive **reader** — list / extract (used to unpack the game, §0) |
| `gfspack.py`| repack / inject into a `.gfs` archive |

> **Names, not numbers.** Skullgirls stores property/state/entity names as
> djb2-xor hashes (`h=5381; h=h*33^c` over the UPPERCASED name). `foithash.py`
> reverses ~72% (forward hashing is exact), and `foitc` decompiles `extra`/`next`/
> `ee` with `_names` annotations and accepts names on compile (e.g.
> `extra: ["Super", "HasProjectileArmor"]`). See `../EFFECTS_MECHANICS_SUPERS.md`
> for effects/spawns/supers and the code-36 spawn opcode.

Everything below assumes you run from this directory (`sg_re_tools/`) with the
game at `"$SG"`:

```
SG="/path/to/Skullgirls"        # your Skullgirls install directory
```

---

## 0. Unpack the game archives

Use the bundled reader, `gfs.py` (in this directory):

```
python3 gfs.py extract "$SG/data01/characters-foits.gfs"  work 'characters/*.foit'
python3 gfs.py extract "$SG/data01/characters-art.gfs"    work 'characters/cerebella.art'
python3 gfs.py extract "$SG/data01/characters-art-pt.gfs" work 'characters/cerebella.art-pt'
```

`gfs.py list <archive>` shows internal paths. Character palettes live in
`sprites.gfs` as `sprites/<char>_<N>p.dds` (needed only for shaded previews).

---

## 1. `foitc.py` — frame data, hitboxes, timing

```
foitc.py decompile <char.foit> <out.json>     # binary -> editable JSON
foitc.py compile   <in.json>   <out.foit>     # JSON -> binary
foitc.py verify    <char.foit ...>            # decompile->recompile byte-diff
foitc.py verify --all <dir>                   # ... for every .foit in a dir
```

Decompiles to JSON with every understood field **named** and every opaque
region preserved as a **hex blob**, so recompilation is byte-exact (validated:
all 20 shipped `.foit` round-trip bit-identically).

Safe to edit with confidence:

- **state names** — `root.labels[]` (and child `labels[]`): `"Stand"`, `"s.MP"`, …
- **timing** — `frames[i].dur` (base per-cel duration, 60ths of a second) and
  per-cel duration overrides
- **transitions** — `frames[i].link` (index of the state entered when this one
  ends)
- **cel order** — `frames[i].poses` (1-based pose-pool index triplets per cel)
- **collision** — `poses[p].hit` / `.hurt` / `.push`, each a list of
  `[x1, x2, y1, y2]` **min/max corner** boxes in engine units, y-down
- **sprite directory** — `poses[p].shapes[].art` = `[art_off, len0, len1, len2]`
- **movement/gravity/cancel flags** — `config[177]` (mostly opaque ints)

Opaque blobs (event/sound component, spawn sub-entries, attribute nodes)
round-trip untouched — copyable, not yet authorable from scratch.

**Example — enlarge Cerebella's s.MP hitboxes 3× in place:**

```
foitc.py decompile work/characters/cerebella.foit cere.json
python3 - <<'PY'
import json
d = json.load(open("cere.json"))
def grow(b, k=3):                      # scale ABOUT THE BOX CENTRE
    x1,x2,y1,y2 = b; cx,cy=(x1+x2)/2,(y1+y2)/2
    return [round(cx+(x1-cx)*k), round(cx+(x2-cx)*k),
            round(cy+(y1-cy)*k), round(cy+(y2-cy)*k)]
d["root"]["poses"][209]["hit"] = [grow(b) for b in d["root"]["poses"][209]["hit"]]
json.dump(d, open("cere.json","w"))
PY
foitc.py compile cere.json out/cerebella.foit
```

> Boxes are min/max corners. To **resize in place**, scale each box about its
> own centre (as above). Scaling all four numbers uniformly *moves* the box —
> a 4× scale shoved an s.MP box off-screen during testing.

To find which pose a move uses: a state's `frames[i].poses` cel triplets give
1-based pool indices; the first nonzero of a triplet minus 1 is the drawn pose.

---

## 2. `artc.py` — sprite pixels

```
artc.py export <char.foit> <char.art> <char.art-pt> <outdir>
               [--limit=N] [--shade=<palette.dds> --shader-dir=<dir>]
artc.py verify <char.foit> <char.art> <char.art-pt> [--limit=N]
artc.py build  <char.foit> <char.art> <char.art-pt> <editdir> <outdir> [--keep-foit]
```

- **`export`** — one full-resolution **index-channel** PNG per sprite, named
  `<off>-<l0>-<l1>-<l2>.png`, plus `manifest.json`. Channels are palette
  indices, not colours: `R` = lineart/shading luminance, `G` = palU (low 5
  bits) + AA/coverage code (high 3 bits), `B` = palV (material row). Add
  `--shade=<char_Np.dds> --shader-dir=<dir-with-char_ps.bin>` for game-exact
  RGBA `*_preview.png` files (the previews are for looking at; edit the index
  PNGs). `--limit=N` exports only the first N sprites. (Flags take `=`; a
  space-separated `--limit N` is parsed as a positional and rejected.)
- **`build`** — re-encodes edited PNGs and repacks. Copy only the PNGs you
  changed into `<editdir>` (an empty editdir reproduces the inputs exactly).
  - default: rewrites the sprite offsets and therefore the **`.foit`** too
    (outputs `.foit`, `.art`, `.art-pt`).
  - **`--keep-foit`**: pads each edited sprite's compressed planes to their
    exact original lengths so the `.foit` is **untouched** (outputs only
    `.art`, `.art-pt`). Use this — the `.foit` lives in a signed package (§4).
    An edit that re-encodes larger than the original is rejected here.
- **`verify`** — proves losslessness (decode → re-derive → re-encode) per
  character.

Validated on Cerebella (2255 sprites) and Filia (1205): 100% plane
invertibility; the RLE encoder is a byte-exact clone of the game's.

**Format is lossy where the game is:** luminance and odd-row palU are stored
at half vertical resolution and interpolated at draw time. Edit even rows;
odd rows follow. Preview with `--shade` before shipping.

**Example — export, edit one sprite, rebuild without touching the .foit:**

```
artc.py export work/characters/cerebella.foit work/characters/cerebella.art \
        work/characters/cerebella.art-pt sprites/ \
        --shade=sprites/cerebella_1p.dds --shader-dir=../shader
#   ... edit sprites/<name>.png ; put just the changed ones in edits/ ...
mkdir edits && cp sprites/000000a7-2168-65c4-1979.png edits/
artc.py build work/characters/cerebella.foit work/characters/cerebella.art \
        work/characters/cerebella.art-pt edits/ out/ --keep-foit
```

---

## 3. `gfspack.py` — repack / inject into a `.gfs`

```
gfspack.py <original.gfs> <replace_dir> <out.gfs>
```

Uses the original archive as a **template** (entry order, internal paths and
per-entry alignment preserved exactly). For each internal path, if a file of
the same relative path exists under `<replace_dir>` it's swapped in; otherwise
the original bytes are copied. **Files under `<replace_dir>` whose internal
path is *not* already in the archive are appended as new entries** (alignment
1) — this is what enables the shadow-injection route in §4.

- An identity repack (empty `<replace_dir>`) is **byte-exact**, including the
  signed packages.
- Provenance: this is original code for this project. It implements the
  Reverge Package File format (see the bundled reader `gfs.py`); no code was
  taken from SkullMod or SGTools. (SkullMod's packer also works for plain
  repacks but skips `characters-art-pt` without a flag and cannot add new
  entries.)

---

## 4. GFS package signing & the shadow-override route — READ THIS

The engine mounts each `.gfs` with a per-package verify flag (`FUN_0051bfd0`
→ `FUN_0051bd40`). **Three packages are signed**: `core`, `ui`, and
**`characters-foits`**. They carry a SHA-256 + public-key signature
(`FUN_0045b4e0`: `HashFile` → `VerifyHash` against an embedded key); a modified
signed package aborts at mount with `Package <name>.gfs not verified.` — the
signature cannot be forged. Everything else mounts **unsigned**:
`characters-art`, `characters-art-pt`, `characters` (= `characters-win.gfs`
on disk), `sprites`, `stages`, `music`, …

**You never need to modify a signed package.** The asset resolver
(`FUN_004e5200`) searches mounted packages **last-mounted-first, first hit
wins** (confirmed in disassembly), and the mount order places unsigned
packages *after* `characters-foits`:

```
… characters-art, characters-art-pt, characters-foits[SIGNED],
   characters(=characters-win), music, stages, …, sprites
```

So a modified `characters/<char>.foit` **added** to `characters-win.gfs`
(unsigned, `characters/` namespace, mounts after foits) is found *before* the
signed original — which stays byte-identical and passes its check. Foit
loading goes through this resolver, so **hitbox / frame-data mods work with no
exe patch and no signature forge. Confirmed in-game** (enlarged Cerebella s.MP
hitboxes rendered; game launched with no checksum failure).

### Ship a `.foit` (frame-data / hitbox) mod

```
mkdir -p shadow/characters
cp out/cerebella.foit shadow/characters/cerebella.foit
gfspack.py "$SG/data01/characters-win.gfs" shadow out/characters-win.gfs
cp out/characters-win.gfs "$SG/data01/"        # leave characters-foits.gfs alone
```

### Ship an art mod

Art is bulk-read from its own package handle (not the resolver), so it can't
be shadowed — but the art packages are unsigned, so edit them directly:

```
cp out/cerebella.art out/cerebella.art-pt artmod/characters/    # from artc build --keep-foit
gfspack.py "$SG/data01/characters-art.gfs"    artmod out/characters-art.gfs
gfspack.py "$SG/data01/characters-art-pt.gfs" artmod out/characters-art-pt.gfs
cp out/characters-art*.gfs "$SG/data01/"
```

### Restore

Keep a backup, or use **Steam → Skullgirls → Properties → Installed Files →
Verify integrity**, which regenerates any modified `data01` file.

---

## Format findings recorded here (beyond the docs one level up)

- **Every record is `[u32 off][VRSN preamble][body @ off]`** — the root's
  preamble also carries palette `.pal` names and a small name table (opaque,
  preserved verbatim); children carry a minimal 9-byte one. The offset word
  always points just past its own preamble, so the compiler recomputes offsets
  streamingly and record bodies may change size freely.
- **Frame `next` values are cross-character global IDs, not file offsets**
  (identical constants like `0x7c890204` across characters) — resize-safe.
- **`.art` = "always-loaded" resident pool** (offscreen/assist characters,
  bulk-read to RAM); **`.art-pt` = point-character streaming pool** (async IO,
  16 MB temp pool) — from the binary's own load logs. `-pt` = "point".
- **Archive layout law:** `.art` is sprites concatenated gaplessly, tiling the
  file exactly; `.art-pt` sprites are each followed by one `0xBB` separator,
  zero-padded to a 4 KB-aligned size. Home file is recovered exactly by walking
  the `.art` chain — no heuristics.
- **Plane 1 odd rows store real palU data in their low 5 bits** — the game's
  atlas interpolates over it, but export/rebuild preserves it losslessly. Plane
  0 odd rows are zero except stray authoring-tool bytes in a couple of sprites
  per character (stashed in `manifest.json` as `p0_odd` for byte-exact
  rebuilds).
- **Signed vs unsigned packages and last-mounted-wins resolution** — see §4.

## Caveats

- The root VRSN preamble is preserved but not decoded; nothing in the validated
  round-trips suggests it holds offsets into the record area, but truly
  structural edits (adding/removing states) should be tested in-game first.
- The event/sound component is opaque: it survives any edit byte-for-byte, but
  new events can't be authored from scratch yet.
- Two of the engine's three RLE codec variants are undecoded; every character
  sprite shipped uses the one implemented here (a wrong variant fails loudly,
  never silently).
- Online play with modified files desyncs against unmodified peers — this is
  local / training-mode territory, not netplay-safe.

---

## Credits

This toolchain is original code for this project, but it stands on prior
community reverse-engineering of Skullgirls' file formats. Credit where due:

- **SkullMod** — the canonical open-source Skullgirls `.gfs` pack/unpack tool,
  which first reverse-engineered and documented the **Reverge Package File
  (`.gfs`)** container format. `gfs.py` (reader) and `gfspack.py` (packer) are
  independent from-scratch implementations of that format — **no SkullMod code
  is used** — verified byte-exact against the shipped archives.
- **SGTools**  — an early Skullgirls sprite/`.spr.msb` decoder; prior
  art on the tile-based sprite + palette side that informed our understanding of
  the sprite pipeline. The `.art`/`.foit` decoders here (`artc.py`, `foitc.py`,
  `art_sprite.py`) are independent implementations derived from decompiling the
  game, not ported from SGTools.

The deeper `.foit`/`.art` format work (RLE codec, plane encoding, the animation
state machine, hitbox/spawn semantics, the signing/shadow route) was
reverse-engineered directly from the Skullgirls 2nd Encore executable for this
project; see the format docs one level up and `MODDING.md`.

