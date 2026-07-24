# Skullgirls character modding — breakthroughs & method

Everything we've reverse-engineered about creating, modifying, and inserting
Skullgirls characters, plus the tools that act on it. This is the master
reference; per-format detail lives in `FOIT_FORMAT.md`, `ART_FORMAT.md`,
`ART_ENCODING.md` (one dir up) and per-tool usage in `README.md`.

Reverse-engineered from Skullgirls 2nd Encore (32-bit, build 34085) and
confirmed in-game where noted.

---

## The big picture: a character is a *name* + name-derived files

Skullgirls' roster is **data-driven**. A character isn't a hardcoded enum
entry — it's a name listed in `characters/_char_foits.txt` plus a set of files
whose paths embed that name. The engine:

- loops `_char_foits.txt` and loads `characters/<name>.foit` for each
  (`FUN_00575ee0` → `FUN_0044dac0`, a `do/while` with no fixed cap);
- stores characters in a **dynamically-sized array** (`DAT_00c52340`,
  0xA0-byte records) indexed by roster order — a capacity check compares
  against 501, not 20;
- loads character-select art by name via `%s` texture paths;
- filters playable vs. unplayable from a movelist list ("Removing unplayable
  character movelist %s" — this is why `hitspark`/`marie`/`bossmarie` sit in
  the roster file but aren't selectable).

So a *new* character is reachable by adding a name and its name-derived files —
no executable patch for roster existence.

### The name-derived asset set (playable-critical)

| package | internal path | role |
|---|---|---|
| characters-foits.gfs* | `characters/_char_foits.txt` | roster list |
| characters-foits.gfs* | `characters/<name>.foit` | animation + collision |
| characters-win.gfs | `characters/<name>.snd-wav` | voice |
| characters-art.gfs | `characters/<name>.art` | sprite pixels (resident pool) |
| characters-art-pt.gfs | `characters/<name>.art-pt` | sprite pixels (point pool) |
| sprites.gfs | `sprites/<name>_<N>p.dds` | palettes (Filia has 30) |
| sprites.gfs | `sprites/character_select_<name>.dds` / `.spr.msb` | select sprite |
| ui-win.gfs | `ui/Win/Textures/charselect/*<name>*` | select-screen coin/portrait/name |

\* signed — see below; never modified directly, always shadowed.

Cosmetic / skippable for a functional character: story mode (`core/arcade/story/`
`.stm`+`.ini`, `core/AI/ArcadeMode/<Name>.lua`), art gallery (`ui-artgallery`),
attract mode, stage cameos (`stages-textures`), story VO, HUD portraits
(`ui.gfs` `character_<name>_*.pcx`), and the pause-menu movelist
(`ui/config/Options/movelist_<Name>.ini` + an entry in `movelists.ini`).

---

## Breakthrough 1 — the formats are fully decodable and re-encodable

- **`.foit`** (animation/collision "brain"): `foitc.py` decompiles to JSON and
  recompiles **byte-exact** (all 20 shipped files). Editable: state names,
  frame timing, `link` transitions, cel order, hit/hurt/push boxes, sprite
  directories, `config[177]`. Opaque regions (event/sound component, spawn
  sub-entries, attribute nodes) round-trip as hex blobs — copyable, not yet
  authorable.
- **`.art`/`.art-pt`** (sprite pixels): `artc.py` exports lossless
  index-channel PNGs and re-encodes them; the RLE codec is a byte-exact clone
  of the game's. `--keep-foit` re-encodes to the original plane lengths so the
  `.foit` directory (and thus the signed package) is untouched.
- **`.gfs`** (Reverge Package File archives): `gfspack.py` repacks and, new for
  character work, **appends** internal paths not already present.

## Breakthrough 2 — signed packages, and the shadow route around them

Three packages are cryptographically signed (SHA-256 + public-key,
`FUN_0045b4e0`): **`core`, `ui`, `characters-foits`**. A modified signed
package aborts at mount with `Package <name>.gfs not verified.` — the signature
can't be forged. Everything else is unsigned.

**But you never need to touch a signed package.** The asset resolver
(`FUN_004e5200`) searches mounted packages **last-mounted-first, first hit
wins** (confirmed in disassembly), and unsigned packages mount *after*
`characters-foits`:

```
… characters-art, characters-art-pt, characters-foits[SIGNED],
   characters(=characters-win.gfs), music, stages, …, sprites
```

So a `characters/<name>.foit` (or a modified `_char_foits.txt`) **added to the
unsigned `characters-win.gfs`** is found *before* the signed original. The
signed package stays byte-identical and passes its check. **Confirmed in-game**
(enlarged Cerebella s.MP hitboxes rendered, no checksum failure).

> `characters-win.gfs` is the on-disk name for the "characters" mount (the
> engine appends a `-win` platform suffix). It uses the `characters/`
> namespace and is unsigned — the shadow host for `.foit` and the roster file.

## Breakthrough 3 — the roster is data-driven (a new slot is reachable)

See "the big picture" above. Consequence: appending a name to
`_char_foits.txt` (via the shadow) + providing its name-derived assets makes
the engine load and index a new character with no exe patch for roster
existence. A character's identity is its **roster index**, so all players must
share the same roster and you must **append, never insert** (inserting shifts
later characters' indices — corrupts saves/matchups). And genuinely *new move
logic* still lives in the opaque `.foit` event/config regions (not yet
authorable).

## Breakthrough 4 — a net-new (append) character, NO exe patch (CONFIRMED in-game)

A genuine 21st character (FOOLIA, a Filia clone) is selectable & playable with
**no executable patch** (2026-07-23). Earlier notes here claimed a "fixed 20-slot
icon table" and that a 21st slot "needs an exe patch" — **both wrong.** The append
crashes were all data-fixable; full detail in `ROSTER_SCALING.md`. The four things
that were actually going on:

1. **Roster order (crash sg+0x5ED589).** Not a fixed table — the CSS draw loop
   (`FUN_005eca20`) indexes `coin_array[roster_index]` but coins are built only
   for *playable* chars, so it assumes playable chars occupy contiguous indices
   `0..N`. **Fix: insert the new name at the END of the playable block** (before
   `marie`/`bossmarie`/`hitspark`), not appended after them.
2. **Charselect.gbs layout entry (also sg+0x5ED589, garbage coin).** Each char
   needs its GUI block. **Fix: `gbsc.py clone`** the donor's block into ui-win.gfs.
3. **Foit identity (silent ~1 MB waste + wrong sprite).** The select loader
   (`FUN_005e3440`) builds `character_select_<name>` from `character_record[+0x38]`
   = the foit ROOT NAME, lowercased. A clone whose foit still says the donor name
   loads the **donor's** select sprite (a full duplicate). **Fix: `foitc` → set
   `doc["root"]["name"]` to the new character** (verified live: killed the dup,
   freed ~880 KB).
4. **Select-sprite arena (crash sg+0x6CAD2E).** `sg::read_sprites`(`FUN_0055a700`)
   → `FUN_00556ac0` → `FUN_004f3a20` loads every char's `character_select_*.dds`
   into a **fixed 16 MiB `VirtualAlloc`** (`FUN_005a5360`, the in-match "point
   char sprites / temp storage" pool that CSS reuses). Returns NULL when full,
   unchecked → memcpy-to-0. Vanilla 20 uses ~14.6 MiB → **~1.4 MiB headroom**. So
   the data-only ceiling is ~1 full-portrait custom char or ~10 tiny (128 KB)
   ones. This is the ONLY hard limit, and it's the ONLY thing an exe patch helps —
   **`arenapatch.py`** rewrites that 16 MiB constant. Not needed for one character.

Note: `.spr.msb` embeds its own sprite name (2nd pascal string); `newchar.py`
rewrites it — kept for correctness, though it was never the crash cause.

---

## Tooling

| script | role |
|---|---|
| `foitc.py`  | `.foit` ⇄ JSON (frame data, hitboxes, timing) |
| `artc.py`   | `.art`/`.art-pt` ⇄ PNG (sprite pixels) |
| `gfspack.py`| repack / inject into a `.gfs` |
| `newchar.py`| clone a character into a new named roster slot |
| `gbsc.py`   | `.gbs` (Guilded GUI) decode/encode + clone a char's Charselect layout |
| `arenapatch.py`| resize the 16 MiB CSS sprite arena (exe patch) for large custom rosters |

### `newchar.py` — cloning a character

```
newchar.py clone <data01_dir> <src> <dst> <out_dir>
                 [--zero-hit] [--zero-hurt] [--zero-push] [--replace NAME]
```

Duplicates every name-derived asset of `<src>` under `<dst>` — roster entry,
`.foit`, voice (+JP voice pack), `.art`/`.art-pt`, palettes, select sprite
(with the `.spr.msb` embedded-name rewrite), charselect textures, announcer
`charconfirm.*` sounds, HUD art, and the pause-menu movelist — optionally
zeroes collision boxes, and stages files per target archive. `--replace NAME`
swaps `NAME` out of the roster in place of appending (see Breakthrough 4:
pick a donor slot with assets ≥ the source's). The `charconfirm.*.txt`
`SoundSlot:` values are sound-bank keys, not file names — they stay pointing
at the source's announcer lines. Prints the `gfspack.py` command for each
staged archive. Then copy the resulting `.gfs` files into `data01/` (backing
up first), leaving `characters-foits.gfs` untouched.

---

## Worked example — FOOLIA (proof of concept)

A Filia clone named `foolia` with all **hit** boxes zeroed (keeps her
hurtboxes, so she's a hittable dummy that deals no damage — trivially
distinguishable from Filia with hitbox display on):

```
D="…/Skullgirls/data01"
python3 newchar.py clone "$D" filia foolia out/ --zero-hit --replace double
for p in characters-win characters_jp-win characters-art characters-art-pt \
         sprites ui-win; do
  python3 gfspack.py "$D/$p.gfs" out/$p out/$p.gfs
done
# copy out/*.gfs into data01/ (back up first); leave characters-foits.gfs alone
```

Result — **confirmed in the running game (2026-07-22)**: FOOLIA is selectable
from double's roster slot and plays as Filia with no hitboxes (560/560 zeroed;
hurtboxes and sprite directories identical to Filia). `--replace double` (not
fukua!) keeps the select-screen scratch arena within budget — see
Breakthrough 4 for why the first attempts crashed at character select. This
validates the whole pipeline: clone → rename → repack → shadow-mount, with no
executable patch.

---

## Custom entities & spawning — SOLVED

Spawning projectiles/effects/summoned objects (including brand-new cloned entities,
positioned, multiple, and condition-gated) is fully worked out and confirmed in-game.
The spawn command is the `48c3f0` `{index, X, Y}` list in a cel; entities are cloned
child records positioned via their poses. **See `ENTITY_SPAWNING.md`** and
`EFFECTS_MECHANICS_SUPERS.md`. Name↔hash vocabulary: `foithash.py`.
**Cross-character transplants also work** (entity + poses + art moved between
two characters' files): `LOVEBEAM.md` / `lovebeam.py` — foolia's LoveDrill
firing Peacock's laser beam.

## Roadmap (not yet done)

1. **Decode the rest of `config[177]` + hit-property/cancel/input encoding** — the
   remaining gate to authoring *novel move logic* (custom cancels, input windows, hit
   properties) beyond what spawning/positioning/boxes/timing already cover.
2. **Movelist/roster niceties** — `movelist_<Name>.ini`, HUD portraits, story
   stubs, so a new character is fully furnished, not just playable.
