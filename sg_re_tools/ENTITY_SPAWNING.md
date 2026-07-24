# Custom entity spawning & positioning in `.foit`

How Skullgirls spawns and positions projectiles/effects/summoned objects, and how
to author your own — **entirely from character data, no executable patch.**
Reverse-engineered and confirmed in-game (2nd Encore, build 34085).

Companion to `FOIT_FORMAT.md` / `EFFECTS_MECHANICS_SUPERS.md`. This document is the
verified mechanism only.

---

## 1. The model

A character's spawnable objects (projectiles, summons, FX) are **child records** in
its `.foit` (the entity tree hanging off the root — see `FOIT_FORMAT.md §3`). Each
child is a self-contained mini-actor with its own states, poses, boxes, and art,
indexing the root's shared pose pool.

At runtime a move **spawns** one or more of these children by a **spawn command**
embedded in an animation cel. The command names the child by **index**, gives an
**(X, Y) offset**, and is optionally **gated by a condition** (e.g. attack strength).

Two distinct mechanisms exist — don't confuse them:

| | mechanism | authorable |
|---|---|---|
| **Fresh spawn** (projectiles, most FX) | the **`48c3f0` spawn list** (this doc) | **yes** |
| Activate a *persistent* attached entity (Ms. Fortune's head, Beowulf's chair) | a `code-36` name-hash reference | copyable, not the general path |

Standard projectiles (Filia's drill, Valentine's Dead Cross scalpels, Peacock's
Argus lasers) are all **fresh spawns via the `48c3f0` list**.

---

## 2. The spawn command: the `48c3f0` list

A cel's attribute data (`walk_44d1b0`) contains, in the `ff & 2` branch, a
**`48c3f0` block**. **That block is the spawn list.** Each node is one spawn:

```
node = [u16 index][u32 X][u32 Y][u8 fl] (if fl&2: <c5a0 condition>) [u8 cont]
                                                    cont: 0x00 = end of list
                                                          else  = another node follows
```

- **`index`** — the child-template index to spawn. Bounds-checked against the
  template count; an out-of-range index spawns garbage → crash.
- **`X`, `Y`** — integer offsets (pixels) from the parent, added to its position
  and flipped for facing. Negative `Y` is up.
- **`c5a0` chain** (optional, when `fl & 2`) — **an INITIALIZER program run on
  the freshly spawned entity**, not a condition (corrected 2026-07-23 via
  Ghidra: `FUN_0049af60` applies it to the new actor through `FUN_00492250` →
  `FUN_0048cb80`). Each chain node is one statement `slotC ← OP(slotA, slotB)`
  of a small expression VM over the entity's 177-float variable block —
  e.g. Peacock's beam hitbox spawns with `var164:=1; var57:=1` (var164/165 =
  X/Y scale, var57 = anchor mode). Opcode/slot tables: `attrspawn.py`;
  worked example: `LOVEBEAM.md §2a`. The **attack-strength gating** of a list
  (proven empirically: L-gated lists fire only for LP) lives in the
  *surrounding attribute node*, whose header carries its own `c5a0` chain —
  comparison opcodes (`A==B` etc.) there produce the gate.

**The runtime spawns _every_ node whose condition passes** — so multiple nodes =
multiple entities. That is the whole multi-spawn primitive.

### Worked example — Filia "Ringlet Spike" (`LoveDrill`)

State `LoveDrill` (146, shared by L/M/H) cel[9] holds three gated nodes:

```
if strength == 0.0 (L):  spawn drill(index 0) at X=170
if strength == 1.0 (M):  spawn drill(index 0) at X=470
if strength == 2.0 (H):  spawn drill(index 0) at X=770
```

The dispatch state (`s.LoveDrill_Close/_Med/_Far`) sets the strength var; the shared
state then fires the one matching node → one drill at the L/M/H distance.

**To make the L version fire three drills while M/H stay single:** add two more
`{index 0, X, Y}` nodes to the **L-gated list** (they only fire at `strength==0.0`).
Verified in-game: L → drills at X=170/370/570; M/H → single drill, byte-identical
to stock. Editing another strength's list, or adding an ungated node, changes that
strength only / all strengths respectively.

---

## 3. Runtime call chain (for reference)

```
FUN_0049b500  per-frame event processor for an actor
              (animComp at +0x2ec, current-frame index at +0x3a4);
              pulls the current frame's 48c3f0 spawn list and calls →
FUN_0049b360(parent, spawnList)   walks the list, spawns EACH node →
FUN_0049af60(parent, index, _, X, Y, facing…)   the child-spawn primitive:
   • index bounds-checked < count  (templates: desc+0x330 → +0x340, count +0x348)
   • allocates a pooled actor, copies the template, positions at parent+(X,Y) → 
FUN_004977b0(actor, flag, X, Y)   actor init: sets position (+0x2fc/+0x300),
                                  template pointer (+0x330), animComp (+0x2ec).
```

Note: `+0x330` is a **template pointer in the actor struct** but a plain float in the
**fighter struct** — same offset, different types.

---

## 4. Positioning a spawned entity (its own art + boxes)

X/Y in the spawn command move the whole entity. To move the entity's **content**
relative to its own origin (e.g. lift a ground projectile into the air), edit the
**child's poses** — two independent knobs, both plain integer edits:

- **Collision (hit/hurt/push boxes).** Box ints are stored `[a, b, c, d]`; the
  screen mapping is **transposed** from the `[x1,x2,y1,y2]` label:
  **ints[0],[1] = screen vertical** (decrease = up); **ints[2],[3] = screen
  horizontal** (decrease = back).
- **Sprite draw position.** The pose `hdr` pair: **`hdr[0]` = horizontal**
  (decrease = forward), **`hdr[1]` = vertical** (increase = up).

Move both together across all poses the child uses to relocate the entity cleanly.
Confirmed: Filia's drill sprite + hitboxes lifted into the air, aligned.

---

## 5. Authoring a *new* entity

1. **Clone a child record** (`copy.deepcopy` a child, give it a unique label,
   append to `root["children"]`). This loads fine — the child tree is extensible.
2. **Position/retune it** via its poses (§4), boxes, timing, and art (`artc`).
3. **Spawn it** by adding a `{index = <new child's index>, X, Y}` node to a
   move's `48c3f0` list (§2), gated as desired.

All three steps are pure data. The only spawn that *doesn't* work this way is an
FX-style `code-36` reference to a fresh clone — that path skips actor init and
crashes on render; use the `48c3f0` index spawn instead.

### ⚠️ Same-character clones only — cross-character clones don't arm collision

Cloning within a character's own tree works. **Deep-copying a child from a
*different* character's `.foit`, however, RENDERS but never registers
collision** — the engine draws the foreign entity but its hitboxes never go
live, even with the boxes correctly loaded into its frame contents (verified in
live memory) and the right attack tags/property chains attached. The arm-switch
for a spawned entity's collision depends on machinery that a cross-character
clone doesn't satisfy, and it is **not** editable from the file (2026-07-23,
after an 11-build investigation — see `LOVEBEAM.md §3, §5`).

**To give a character a projectile it doesn't have, reskin one of its OWN
working projectiles** instead of transplanting a foreign entity: repoint the
native child's drawn cels to new poses/sprites, resize its hitbox, and retune
its spawn — all pure data, and the native entity keeps its (working) collision,
lifetime, and one-instance lock. `LOVEBEAM.md` is the worked example (foolia's
native drill reskinned into a full-screen beam). **Slot rule:** when repointing
a child's cel triplets, preserve the slot the entity draws from and leave its
deliberately-empty cels empty — writing a pose into an empty slot null-derefs at
hit time (crash-dump-confirmed).

---

## 6. Deployment (important)

Character `.foit` edits ship by shadowing `characters-win.gfs` (see
`MODDING.md §4`). **The game reads each archive's file directory at startup**, so:

- **New path added, or any edit that changes a foit's byte size** → not visible
  until a **full game restart** (character reselect reads the stale directory).
- **Same-size in-place edits** to an already-present path → load on **reselect**.

Base characters (only in the signed `characters-foits.gfs`) *can* be overridden by
adding their foit to `characters-win.gfs` — but that's a new path, so it needs the
full restart.

---

## 7. Names are hashes

Any name in a `.foit` (state/entity/property references, `extra` tags, `next` IDs,
`code-36` refs) is a **djb2-xor hash of the UPPERCASED name**: `h=5381; h=h*33^c`.
Reverse/forward with `foithash.py`. (The `48c3f0` spawn uses a raw *index*, not a
hash — but conditions and other references throughout the format are hashes.)
