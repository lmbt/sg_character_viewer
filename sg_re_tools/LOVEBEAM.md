# LoveBeam — foolia's LoveDrill fires a full-screen laser beam

Foolia's `s.LoveDrill_Close/_Med/_Far` (LP/MP/HP Ringlet Spike) **no longer
spawn drills**. Each strength fires a **full-screen horizontal laser beam** that
uses **Peacock's laser sprite** but foolia's **own native drill entity**. Built,
deployed, and confirmed in-game 2026-07-23. Tool: `lovebeam.py`; supporting
library: `attrspawn.py`.

> **Read this first if you want to make your own custom move/projectile.**
> §3 answers *"do I need memory tools, or is this just static file editing?"*
> and §4 is the static-tools cookbook. §5 is the honest story of why the naive
> approach fails.

---

## 1. The result

- LP / MP / HP LoveDrill each spawn **one** entity: a **2240 px-wide** beam at
  gun height (`x≈173` in front, `y=-178`), with **one** hitbox spanning its full
  length (`[-22, 90, -3, 2239]`).
- It deals damage, expires cleanly, and — critically — the move is **reusable**
  (early builds locked LoveDrill to one use per round; see §5).
- No executable patch. Ships entirely through the unsigned
  `characters-win.gfs` / `characters-art.gfs` shadow route (`README.md §4`).

## 2. The working recipe (what `lovebeam.py` does)

Five pure static-tool edits, all on `foitc`/`artc`/`attrspawn` JSON:

1. **Widen the sprite.** Peacock's beam segment (`ArgusBigLaser` hit pose 1648,
   a 20×3-tile, 320 px strip) is decoded to its three RLE planes and **tiled
   `SEGMENTS`× left-to-right** into a 140×3-tile, 2240 px strip. The `.art`
   plane encoding is per-tile-column, so horizontal tiling is a clean byte
   operation; re-encoded, the whole 2240 px sprite is **1228 bytes** (RLE loves
   the repetition). Appended to the end of `foolia.art` — EOF-append preserves
   the gapless-chain law home-file resolution depends on (`ART_FORMAT.md §1`).
2. **One wide pose.** A new pose draws that sprite and carries **one** hitbox,
   `[-22, 90, -3, 2239]` (the segment box, lengthened by `6×320`). Hitboxes ride
   the pose, so the box is exactly as wide as the sprite.
3. **Reskin the native drill.** Foolia's drill spawnable is child record 0. Every
   *drawn* cel of its state is repointed to the wide pose — keeping the cel
   triplet's **slot structure** (the drill draws from slot 1 and leaves several
   cels deliberately empty). The drill entity keeps 100% of its own machinery.
4. **Kill per-hit hitstop.** The drill's on-hit program adds `var52 += 12`
   (12 freeze frames per connect). Harmless for a one-frame drill; on a wide
   persistent beam it made the beam linger. Those `12`s are zeroed; the
   final-hit launcher accent (55/28) is left intact.
5. **Spawn it once.** `LoveDrill` (state 146) cel 9 holds three strength-gated
   `48c3f0` spawn lists. Each is rewritten to a **single** node: spawn child 0
   at `(173, -178)`, carrying the drill's **own** spawn-node initializer chain
   (`var57 := 0`).

Verification: `foitc` round-trips to the intended structure (13 children,
1205 poses, one spawn node/strength); `artc verify` decodes **every** sprite
plane-exact against the new `.art` with the chain law intact.

---

## 3. Do you need memory modification / RE to do this?

**Two different questions, two different answers.**

### To *reproduce* this (or any mod in its class): **no.** Static tools only.

Everything `lovebeam.py` does is `foitc` + `artc` + `attrspawn` + `gfspack` —
decode files to JSON/PNG, edit numbers and bytes, repack. No debugger, no live
memory, no exe patch. If you want a custom projectile that **reuses an existing
projectile's behaviour** and only changes its *look, size, hitbox, position,
count, or tuning*, the cookbook in §4 is the whole story.

### To *discover* the recipe: **yes — and that is the real lesson.**

The `.foit` format is not self-describing. Three things about it are invisible
in the static data and cost this project **eleven builds** to pin down, each
needing a different RE tool:

- **Collision arming isn't in the boxes.** The intuitive approach — copy
  Peacock's beam entity into foolia and spawn it — *renders a beam but never
  hits*. Live memory (`sgmem`, §7.3) showed the cloned entity's hitboxes **load
  into its frame contents but never go "live."** A **cross-character entity
  clone draws but the engine won't arm its collision.** Nothing in the file
  says this. The fix — reuse a *native* entity and only reskin it — is the
  single most important finding here, and it is only visible in RAM.
- **The spawn-node "condition" is actually an initializer VM.** Ghidra (§7.2)
  decoded the `c5a0` chain on a spawn node as a tiny expression VM
  (`FUN_0048cb80`) run *on the freshly spawned entity*, over its 177-float
  variable block — e.g. `var57` = spawn anchor mode, `var164/165` = X/Y scale,
  `var52` = attacker hitstop. Getting the anchor mode wrong (Peacock's
  `var57:=1` vs the drill's `var57:=0`) is why an early beam spawned detached.
  You cannot read those variable meanings out of the file.
- **A wrong cel triplet crashes the match.** Writing a pose into a drill cel's
  *empty* display slot null-derefs at hit time. Diagnosed from a **crash dump**
  (`<game>/crash-dumps/*.dmp`) + disassembly at the faulting address.

So: **the format has opaque, cross-referential machinery** (collision arming,
the property VM, spawn anchoring) whose rules are recoverable only by watching
the running game and reading the disassembly. Once recovered and written down
(here and in `attrspawn.py`/`EFFECTS_MECHANICS_SUPERS.md`), the *editing* is
ordinary file work.

### Rule of thumb

| You want to… | Static tools enough? |
|---|---|
| Reskin / resize / recolor an existing projectile | **Yes** |
| Move it, change its hitbox, spawn N of them, per-strength | **Yes** |
| Retune damage / hitstop / timing using a **known** variable | **Yes** |
| Give a character a projectile it doesn't have, by copying another **character's** entity | **No** — won't arm collision (§5); reskin a native one instead |
| Author a brand-new entity or a property-VM variable nobody has mapped | **No** — needs live memory + Ghidra |

The practical takeaway: **build custom projectiles by reusing the target
character's own working entities.** Reach for RE only when you need behaviour
no existing entity already provides.

---

## 4. Cookbook — a custom projectile with static tools only

Assume `$SG` = the game dir, and you've extracted a character's files
(`gfs.py extract`, see §7.1). Work in the `foitc` JSON.

**a. Find a native projectile to reuse.** In the decompiled JSON, a projectile
is a **child record** (`root.children[i]`) with its own `frames`/`labels` and
hitboxes on the poses it draws. `foitfx.py spawns <char.foit>` and searching the
root states' `48c3f0` lists (via `attrspawn.parse_attr` on each cel's `attr`)
show which child index each move spawns. Pick one whose *behaviour* (arc,
lifetime, damage style) is close to what you want — you are keeping that
behaviour.

**b. Change its look.** Repoint the child's drawn cels (`cel["tri"]`) to
different poses. To use another sprite entirely, append that sprite's bytes to
the `.art` (EOF-append, keep the chain gapless) and append a pose whose
`shapes[].art` points at it. **Keep the triplet slot structure** — only replace
nonzero slots; never fill a deliberately-empty cel (§5, the crash).

**c. Change its size.** Sprite: tile or scale the RLE planes (see
`build_wide_pose` in `lovebeam.py` for horizontal tiling; `artc export/build`
for arbitrary pixel edits). Hitbox: edit the pose's `hit` list — boxes are
`[x1, x2, y1, y2]`-labelled but map **transposed** to screen (`ENTITY_SPAWNING.md
§4`); a box rides whatever pose draws it.

**d. Change where/how many spawn.** In the spawning move's cel `attr`, edit the
`48c3f0` nodes (`attrspawn`): `{child index, X, Y}` each, negative Y = up,
facing-adjusted. Add nodes for multi-spawn; gate per-strength with the
surrounding attribute-node condition (already present on most moves).

**e. Retune (optional).** The spawn-node initializer chain and the child's own
cel chains are the property VM (`attrspawn.py` documents the opcodes and the
variables mapped so far: `var57` anchor, `var164/165` scale, `var52` hitstop,
plus `config[177]` movement floats). Editing a **documented** variable is safe;
an unknown one needs RE first.

**f. Repack & ship.** `.foit` → shadow into `characters-win.gfs`; `.art` →
repack `characters-art.gfs` (both unsigned). See §6. **Any byte-size change
needs a full game restart** to load.

---

## 5. Why it took eleven builds (the RE findings)

Kept as a record of what the format does *not* let you do, and how each wall was
found. Each row is a build that changed behaviour on screen.

| # | Attempt | Result | What it taught |
|---|---|---|---|
| 1–2 | Clone Peacock's beam **visuals + hitbox children** into foolia; spawn them; copy Peacock's spawn-node init chains | Beam renders; **no hitboxes**. (v2 also fixed the *size* via Ghidra — see below) | Copying entities across characters draws but doesn't hit |
| 3 | Bake the beam hitbox onto the drawn poses | Still no hitboxes | Boxes on the pose aren't enough on a foreign clone |
| 4 | Tag the clone's state `Attack/Projectile/large` + copy the drill's hit-property chain | Still no hitboxes | Attack tags aren't the arm-switch either |
| 5 | Inject `flag15:=1` (the one property the drill sets that the beam didn't) | Still no hitboxes; **and LoveDrill became one-use-per-round** | The foreign clone simply never arms; and an undying spawn holds the one-instance lock |
| 6 | Fix anchor: spawn with the drill's `var57:=0`; route Loop→End for finite life | No hitboxes | Confirmed the clone is the problem, not the tuning |
| 7–8 | **Stop cloning. Reskin the NATIVE drill child** to the beam poses; spawn 7 tiled segments | **Hitboxes work!** (v8). v7 crashed first — see below | A native entity arms; a cloned one never does |
| 9 | Zero per-tick hitstop | Connecting segment still lingered | 7 entities can't be perfectly synced |
| 10–11 | **One 2240 px sprite, one entity, one hitbox** | Clean full-screen beam | A single entity can't desync |

Two findings worth keeping in full:

- **The size program (Ghidra, build 2).** The `c5a0` chain on a spawn node is
  not a condition — `FUN_0049b360`→`FUN_0049af60` runs it *on the new entity*
  via the `FUN_0048cb80` expression VM over the 177-float variable block. That
  is where `var57`/`var164`/`var165`/`var52` came from. Peacock's beam gets its
  size from `var164:=1` then a Loop-cel `var164:=7` (322 px box ×7). The final
  build sidesteps runtime scaling entirely by baking a physically-wide sprite +
  box, but the VM map (now in `attrspawn.py`) is the reusable prize.
- **The crash (crash dump, build 7).** Reskinning by writing the wide pose into
  *slot 0 of every* drill cel null-derefed at hit time (`eip=sg+0x44BD61`,
  `ecx=0`). The drill draws from **slot 1** and keeps empty pre-eruption cels
  empty. Build 8 preserved the slot structure and worked.

The dead-end code (cloning children, copying Peacock's init chains) is **not**
in the shipped `lovebeam.py` — it was removed once the native-reskin path won.

---

## 6. Reproduce / deploy

```
python3 lovebeam.py <foolia.foit> <peacock.foit> <foolia.art> <peacock.art> out/
mkdir -p stage_win/characters stage_art/characters
cp out/foolia.foit stage_win/characters/ ; cp out/foolia.art stage_art/characters/
python3 gfspack.py "$SG/data01/characters-win.gfs" stage_win out/characters-win.gfs
python3 gfspack.py "$SG/data01/characters-art.gfs" stage_art out/characters-art.gfs
cp out/characters-*.gfs "$SG/data01/"
```

Backups of the pre-mod archives are in `data01/` as
`characters-win.gfs.prebeam-backup` and `characters-art.gfs.prebeam-backup`
(or Steam → Verify integrity). **Byte sizes change → full game restart.**

**Tuning knobs** (constants at the top of `lovebeam.py`): `SEGMENTS` (beam
width), `SPAWN_XY` (position; negative Y = up, facing-adjusted), `BEAM_HIT`
(the base segment box). Same-size in-place edits reload on character reselect;
anything size-changing needs the full restart.

**Cosmetic caveat:** the beam sprite's `palU/palV` indices were authored for
Peacock's palette; under foolia's (Filia's) palette it recolors to whatever
those material rows hold. To recolor properly, remap the plane-2 (B channel)
rows via `artc export → edit → build`.

---

## 7. Supporting infrastructure

### 7.1 File locations

- **Game** (persistent): your Skullgirls install directory — exe at root, packed
  data in `data01/*.gfs`. Foolia's foit → `characters-win.gfs` (unsigned shadow),
  art → `characters-art.gfs`/`-art-pt.gfs`, palettes + select sprites →
  `sprites.gfs`. `characters-foits.gfs`, `core.gfs`, `ui.gfs` are **signed —
  never modify, always shadow** (`README.md §4`).
- **Extracted working copies**: a scratch directory of unpacked assets
  (`characters/*.foit`, `characters/*.art[-pt]`) produced by the repo's `.gfs`
  extractor. Treat these as ephemeral — re-extract from the game archives as
  needed.
- **This toolchain** (persistent): `sg_character_viewer/sg_re_tools/` — `foitc`,
  `artc`, `gfspack`, `attrspawn`, `lovebeam`; format docs one level up
  (`FOIT_FORMAT.md`, `ART_FORMAT.md`, `ART_ENCODING.md`).

### 7.2 Ghidra decomp — where and how

Headless **Ghidra 12** over `Skullgirls.exe` (32-bit, build 34085), driven by a
small set of post-scripts against a Ghidra project holding the imported exe (the
analysis output is cached as a set of pre-decompiled functions). Setup is a local
Ghidra install + a JDK; the project + scripts are ephemeral — recreate after a
reboot (import + analysis takes minutes).

- A decompile post-script takes a **bare hex** address (no `FUN_` prefix) and
  emits that function's C; a companion disassembly script dumps bytes around a
  faulting address for crash triage.
- **Addressing**: image base `0x400000`, **ASLR ON** — read the live base `B`
  (live-memory reader's `modules` command) and use
  `runtime = ghidra_addr − 0x400000 + B` every launch.
- Anchors for this mod: spawn walker `FUN_0049b360` → spawn primitive
  `FUN_0049af60` → actor init `FUN_004977b0`; property VM `FUN_0048cb80` (+
  operand resolver `FUN_0048c850`); asset resolver `FUN_004e5200`
  (last-mounted-first = the shadow-override mechanism).

### 7.3 Live memory dumps — where and how

For what statics can't answer (did it spawn? did its collision arm? what's this
value *this frame*?), use a **custom live-memory reader** (`sgmem`, a small C#
single-file tool that attaches to the running game and reads its process memory):

- `modules` — live exe base (ASLR; do first every launch).
- `gs` — game state + the 7 fighter slots (`S+0x5E8+i*4`; point chars at 0/3/6).
- `desc <entityHex>` — descriptor dump: array A = spawnable templates
  (stride 0x47, what `48c3f0` indices select), array B = states.
- `scan <csv-ints> [lo hi]` / `findptr` / `findrange` / `readi` / `walk`
  — the primitives used here to **find a live entity by its box values and
  chain-walk to its actor** (box vector → frame content → descriptor → animComp
  → actor), then read its variable block. This is exactly how the
  "clone renders but doesn't arm" wall was found.
- `dumpboxes <pi>` — live collision boxes (verified byte-identical to `.foit`
  pose data).
- Heavier tools used alongside it: a VEH hardware-watchpoint helper (**never
  attach an external debugger; GGPO kills the game**), a GPU surface dumper, and
  crash-dump (`.dmp`) post-mortem scripts.

**In-game check for this mod:** pick foolia, hitbox display on, do LP/MP/HP
Ringlet Spike → expect a single full-width horizontal beam at gun height with
one long hitbox, no drill, and the move reusable immediately after.
