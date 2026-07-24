# Custom roster: data-only limits, and the one exe patch for scale

Reverse-engineered & verified in-game (Skullgirls 2nd Encore, build 34085, 32-bit).
A single net-new custom character (FOOLIA, a Filia clone) is confirmed selectable
and playable with **no executable patch**. This documents exactly how far the
data-only approach scales, and the single small exe patch that removes the ceiling.

---

## TL;DR

| goal | needs exe patch? |
|---|---|
| 1 custom character, minimal or full portrait | **No** |
| ~10 custom characters, *all* with tiny (≤128 KB) select sprites | No, but wall-to-wall |
| Several / many custom characters with proper portraits | **Yes** — one 3-byte-value patch |

The entire character pipeline is data-driven **except one thing**: the
character-select screen loads every roster character's select mini-sprite into a
**fixed 16 MiB buffer** that is really the in-match "point char sprite" arena.
That buffer is hardcoded and is the only hard ceiling.

---

## Part 1 — What's possible WITHOUT an exe patch

A character is a **name** + name-derived files + a few identity/layout entries.
All of the following are pure data edits (repack unsigned `.gfs`, or shadow the
signed ones — see `sg_re_tools/MODDING.md`):

1. **Roster entry** — append the name to `characters/_char_foits.txt`
   (shadowed via the unsigned `characters-win.gfs`, which is mounted after the
   signed `characters-foits.gfs`). **Insert at the END of the playable block**
   (before the trailing non-playables `marie`/`bossmarie`/`hitspark`), *not*
   after them: the CSS coin array is indexed by roster position and assumes
   playable characters occupy contiguous indices `0..N` (`FUN_005eca20`).

2. **Name-derived assets** — `newchar.py clone` duplicates them: `.foit`
   (+`--zero-hit/hurt/push`), `.snd-wav` (+JP voice), `.art`, `.art-pt`,
   palettes, select sprite, charselect textures, announcer sounds, HUD art,
   movelist.

3. **FOIT IDENTITY (critical, easy to miss)** — rename the foit **root name** to
   the new character (`foitc`: `doc["root"]["name"]`). The CSS builds the
   select-sprite name from `character_record[+0x38]` = the foit root name,
   lowercased (`FUN_005e3440`). If the clone's foit still says the donor's name,
   the new character loads the **donor's** select sprite — a full duplicate that
   wastes ~1 MB of the arena and never loads the clone's own sprite. (This was a
   real bug: foolia loaded `character_select_filia` twice until the foit root
   name was set to `Foolia`.)

4. **Charselect.gbs layout entry** — clone the donor's per-character GUI block
   with `gbsc.py clone` (the `CharSelectSnd_<name>` nodes + the char's texture /
   UISound strings), inject into `ui-win.gfs`. Without it the coin resolves to a
   null/garbage pointer and CSS crashes at `sg+0x5ED589`.

5. **Signature bypass** — foit/roster shadow the signed `characters-foits.gfs`
   via the unsigned `characters-win.gfs`. Art/sprites/ui are unsigned. **Note:
   `sprites` has no shadow slot** — a `sprites-win.gfs` is ignored (verified),
   and `sprites` is the last package mounted, so select-sprite/palette edits must
   modify `sprites.gfs` directly.

### The data-only ceiling: the 16 MiB select-sprite arena

At character select, **every** roster character's select mini-atlas
(`sprites/character_select_<name>.dds`, raw RGB16) is loaded at once into a
shared 16 MiB buffer (the "point char sprites / temp storage" arena — see Part 2).
Measured live:

- Arena capacity: **16.00 MiB** (`0x1001000`).
- Vanilla 20-character load: **~14.6 MiB used → ~1.4 MiB free.**
- Each *added* character costs exactly its select-atlas size (once the foit-
  identity duplicate is fixed).

So the data-only headroom for **all** custom characters combined is ~1.4 MiB:

| custom select-sprite size | how many fit |
|---|---|
| 128 KB (Annie-class) | ~10, zero margin |
| 512 KB | ~2–3 |
| 1 MB (full portrait) | ~1 |

This is why the 2021–23 DLC (annie 128 KB, umbrella 256 KB, blackdahlia 512 KB)
have progressively smaller select sprites than the 2012–16 cast (mostly 512 KB–
1 MB): the artists were absorbing the shrinking CSS headroom as the roster grew.

**In-match is NOT constrained by roster size** — the arena's real job is holding
the point characters + assists of a match, bounded by team size (≤3v3). A
50-character roster plays fine; only character *select* hits the wall.

---

## Part 2 — The exe patch (removes the ceiling)

The limit is a single hardcoded constant **`0x1001000`** (16 MiB + one 4 KB page),
the size of the point-char sprite arena, `VirtualAlloc`'d once in
**`FUN_005a5360`** (log string: *"Allocating art memory for point char
sprites/temp storage: %d MB (%d bytes)"*).

Three instructions reference it and **all must be changed to the same new value**
(offsets are into `SkullGirls.exe`, build 34085, 4,821,504 bytes; each pattern is
unique in the file):

| purpose | Ghidra VA | file offset of the 4-byte immediate | current bytes (LE) |
|---|---|---|---|
| `VirtualAlloc` dwSize | `0x5A560B` | **`0x1A4A0C`** | `00 10 00 01` |
| capacity store `[arena+0x628]` | `0x5A56C8` | **`0x1A4ACE`** | `00 10 00 01` |
| end ptr `= base + size` (LEA ECX) | `0x5A574A` | **`0x1A4B4C`** | `00 10 00 01` |

Cosmetic only (fixes the debug log; not required to function):

| purpose | file offset | current |
|---|---|---|
| log `%d bytes` arg | `0x1A4998` | `00 10 00 01` |
| log `%d MB` arg (`0x10`=16) | `0x1A499D` | `10` |

**New value** = `(MiB << 20) | 0x1000`, written little-endian:

| target | value | 4 bytes |
|---|---|---|
| 64 MiB | `0x04001000` | `00 10 00 04` |
| 128 MiB | `0x08001000` | `00 10 00 08` |
| 256 MiB | `0x10001000` | `00 10 00 10` |

64 MiB frees ~50 MiB of CSS headroom — dozens of full-portrait custom characters.

### Tool: `arenapatch.py`

`sg_re_tools/arenapatch.py` automates this — it locates the sites by unique byte
pattern (not fixed offsets, so it survives minor build shifts and works on an
already-patched exe), validates all sites agree, and backs up to `.bak`:

```
arenapatch.py status <SkullGirls.exe>          # show current arena size
arenapatch.py apply  <SkullGirls.exe> [MiB]    # backup + enlarge (default 64)
arenapatch.py revert <SkullGirls.exe>          # restore .bak, else reset to 16
```

`apply 64` changes exactly 5 bytes (the MiB byte of each of the 3 critical
immediates + 2 cosmetic log bytes). `revert` restores byte-identical to stock.
Re-run `apply` after any Steam update (updates overwrite the exe).

### Caveats / risks

- **Not encrypted on disk**: all four patterns are present in plaintext, so the
  `.text` is not SteamStub-encrypted here — direct file patching works. (If a
  future build wraps the exe, these file offsets would target encrypted bytes;
  re-locate by the unique byte patterns instead.)
- **The exe is not a signed `.gfs`.** The signature system verifies
  `core`/`ui`/`characters-foits` packages, not the executable, so this patch does
  not trip those checks. Confirm no separate exe self-integrity/anti-tamper
  before relying on it.
- **Steam updates overwrite the exe** — re-apply after each update.
- **Online/anti-cheat**: a modified exe may be flagged for ranked/lobby play.
  Safe for local / training / offline.
- **Other structural limits are far higher and not binding** for realistic
  rosters: the CSS grid has 67 layout cells (`Charselect.gbs`, extendable as
  data), and the roster array capacity check is against 501, not 20.

---

## Recommendation

- **Proof-of-concept / a couple of characters** → data-only. No exe patch;
  keep custom select sprites small (≤128–256 KB).
- **A genuine custom roster (many characters, proper portraits)** → apply the
  64 MiB arena patch above. It is small, well-localized (3 values), and fixes the
  *only* real scaling ceiling. Everything else (roster, GBS layout, foit identity,
  art/palettes/hitboxes) is already data-driven and scales on its own.
